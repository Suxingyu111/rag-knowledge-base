from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.security import create_access_token, verify_password
from app.db.models import User, UserStatus, Role
from app.db.repositories.user_repo import UserRepository
from app.db.repositories.role_repo import RoleRepository
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError

# 内置角色：不允许删除，避免错把 admin 删除了登不进系统
PROTECTED_ROLE_NAMES = frozenset({"admin", "user"})


class RoleService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = RoleRepository(session)

    async def list_roles(self) -> list[Role]:
        return await self.repo.list_all()

    async def get_role(self, role_id: UUID) -> Role:
        role = await self.repo.get_by_id(role_id)
        if role is None:
            raise NotFoundError("角色不存在")
        return role

    async def create_role(
        self, *, name: str, description: str, permission_tags: list[str]
    ) -> Role:
        name = name.strip()
        if not name:
            raise BadRequestError("角色名不能为空")
        if await self.repo.get_by_name(name) is not None:
            raise ConflictError(f"角色 {name} 已存在")
        role = Role(
            name=name,
            description=description.strip(),
            permission_tags=_normalize_tags(permission_tags),
        )
        await self.repo.add(role)
        await self.session.commit()
        return role

    async def update_role(
        self, role_id: UUID, *,
        description: str | None = None,
        permission_tags: list[str] | None = None,
    ) -> Role:
        role = await self.get_role(role_id)
        # name 故意不允许改: 避免权限策略代码里写死的角色名 ("admin") 失效
        if description is not None:
            role.description = description.strip()
        if permission_tags is not None:
            role.permission_tags = _normalize_tags(permission_tags)
        await self.session.commit()
        return role


    async def delete_role(self, role_id: UUID) -> None:
        role = await self.get_role(role_id)
        if role.name in PROTECTED_ROLE_NAMES:
            raise BadRequestError(f"内置角色 {role.name} 不允许删除")
        await self.repo.delete(role)
        await self.session.commit()


def _normalize_tags(tags: list[str] | None) -> list[str]:
    """去空白、去空串、去重、保持稳定顺序。

    ``None`` 表示「未指定」，归一为空列表：文档的权限标签为空数组时
    视为公开（见 Document.permission_tags 注释），因此不能在这里报错。
    """
    if not tags:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for tag in tags:
        t = tag.strip()
        if not t or t in seen:
            continue
        seen.add(t)
        result.append(t)
    return result
