from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.security import hash_password
from app.db.models import Role, User, UserStatus
from app.db.repositories.role_repo import RoleRepository
from app.db.repositories.user_repo import UserRepository


class UserService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.user_repo = UserRepository(session)
        self.role_repo = RoleRepository(session)

    async def list_users(self, page: int, page_size: int) -> tuple[list[User], int]:
        return await self.user_repo.list_paginated(page, page_size)

    async def get_user(self, user_id: UUID) -> User:
        user = await self.user_repo.get_by_id(user_id)
        if user is None:
            raise NotFoundError("用户不存在")
        return user

    async def create_user(
        self, *, username: str, password: str, display_name: str,
        role_ids: Sequence[UUID] | None = None,
    ) -> User:
        username = username.strip()
        display_name = display_name.strip() or username
        if not username:
            raise ValidationError("用户名不能为空")
        self._validate_password(password)
        existing = await self.user_repo.get_by_username(username)
        if existing is not None:
            raise ConflictError(f"用户名 {username} 已存在")

        user = User(
            username=username,
            password_hash=hash_password(password),
            display_name=display_name,
            status=UserStatus.ACTIVE,
        )
        if role_ids:
            roles = await self.role_repo.get_many(list(role_ids))
            self._ensure_roles_exist(role_ids, roles)
            user.roles = roles
        await self.user_repo.add(user)
        await self.session.commit()
        await self.session.refresh(user, attribute_names=["roles"])
        return user

    async def update_user(
        self, user_id: UUID, *,
        display_name: str | None = None,
        status: UserStatus | None = None,
        password: str | None = None,
    ) -> User:
        user = await self.get_user(user_id)
        if display_name is not None:
            display_name = display_name.strip()
            if not display_name:
                raise ValidationError("昵称不能为空")
            user.display_name = display_name
        if status is not None:
            user.status = status
        if password is not None:
            self._validate_password(password)
            user.password_hash = hash_password(password)
        await self.session.commit()
        # updated_at 由数据库在 UPDATE 时生成，响应序列化前显式加载。
        await self.session.refresh(user, attribute_names=["updated_at", "roles"])
        return user

    @staticmethod
    def _validate_password(password: str) -> None:
        if len(password) < 4:
            raise ValidationError("密码长度至少 4 位")
        if len(password.encode("utf-8")) > 72:
            raise ValidationError("密码的 UTF-8 编码不能超过 72 字节")

    async def set_roles(self, user_id: UUID, role_ids: Sequence[UUID]) -> User:
        user = await self.get_user(user_id)
        roles = await self.role_repo.get_many(list(role_ids))
        self._ensure_roles_exist(role_ids, roles)
        await self.user_repo.set_roles(user, roles)
        await self.session.commit()
        await self.session.refresh(user, attribute_names=["roles"])
        return user


    @staticmethod
    def _ensure_roles_exist(role_ids: Sequence[UUID], roles: Sequence[Role]) -> None:
        if set(role_ids) - {role.id for role in roles}:
            raise ValidationError("部分所选角色已不存在，请刷新角色列表后重新选择。")

    async def delete_user(self, user_id: UUID) -> None:
        user = await self.get_user(user_id)
        await self.user_repo.delete(user)
        await self.session.commit()

