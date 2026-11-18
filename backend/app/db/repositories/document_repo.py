"""文档的数据访问；事务由调用方 Service 管理。"""

from uuid import UUID
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.db.models import Document, DocumentStatus
from app.db.repositories.chunk_repo import _permission_where

class DocumentRepository:
    """复用 Service 注入的会话，不提交、回滚或关闭会话。

    写操作显式 flush，便于取得默认字段并及时暴露数据库约束错误。
    数据库异常原样交给 Service，由其决定整个事务的回滚与错误转换。
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, document: Document) -> Document:
        """写入 Service 构造的文档，返回带数据库默认值的实例。"""
        self._session.add(document)
        await self._session.flush()
        return document

    async def get_by_id(
        self,
        document_id: UUID,
        *,
        permission_tags: list[str] | None = None
    ) -> Document | None:
        """
        按主键查询，不隐式加载 chunks。
        按 id 查文档；非 None permission_tags 时叠加可见性过滤。
        """
        if permission_tags is None:
            return await self._session.get(Document, document_id)
        perm_where = _permission_where(permission_tags)
        stmt = select(Document).where(Document.id == document_id)
        if perm_where is not None:
            stmt = stmt.where(perm_where)
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get_by_hash(self, file_hash: str) -> Document | None:
        """按文件哈希查询；并发去重仍由数据库唯一约束保证。"""
        return await self._session.scalar(
            select(Document).where(Document.file_hash == file_hash)
        )

    async def list_documents(
        self,
        *,
        status: DocumentStatus | None = None,
        permission_tags: list[str] | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[Document], int]:
        """按创建时间倒序分页，可按状态过滤。"""
        if offset < 0 or limit <= 0:
            raise ValueError("offset 必须非负，limit 必须为正整数")
        items_stmt = select(Document)
        count_stmt = select(func.count(Document.id))
        if status is not None:
            items_stmt = items_stmt.where(Document.status == status)
            count_stmt = count_stmt.where(Document.status == status)
        perm_where: ColumnElement[bool] | None = _permission_where(permission_tags)
        if perm_where is not None:
            items_stmt = items_stmt.where(perm_where)
            count_stmt = count_stmt.where(perm_where)
        items_stmt = items_stmt.order_by(
            Document.created_at.desc(), Document.id.desc()
        ).offset(offset).limit(limit)
        total = int(
            (await self._session.execute(count_stmt)).scalar_one()
        )
        return list((await self._session.scalars(items_stmt)).all()), total

    async def update_status(
        self,
        document_id: UUID,
        status: DocumentStatus,
        *,
        error_message: str | None = None,
    ) -> Document | None:
        """更新状态和错误信息；省略错误信息时清空旧值，不校验业务状态流转。"""
        document = await self.get_by_id(document_id)
        if document is None:
            return None
        document.status = status
        document.error_message = error_message
        await self._session.flush()
        return document

    async def delete(self, document_id: UUID) -> bool:
        """物理删除文档，关联分块按模型级联删除；不操作 COS。"""
        document = await self.get_by_id(document_id)
        if document is None:
            return False
        await self._session.delete(document)
        await self._session.flush()
        return True

    async def count(
        self,
        *,
        permission_tags: list[str] | None = None
    ) -> int:
        """统计可见文档总数。MCP get_knowledge_base_status 用。"""
        stmt = select(func.count()).select_from(Document)
        perm_where = _permission_where(permission_tags)
        if perm_where is not None:
            stmt = stmt.where(perm_where)
        return int((await self._session.execute(stmt)).scalar_one())

    async def get_last_indexed_at(
        self,
        *,
        permission_tags: list[str] | None = None
    ) -> datetime | None:
        """
        最近一次进入 ready 状态的文档时间。

        用 updated_at 而非 created_at：reindex 成功后 updated_at 会刷新，
        外部 Agent 看到的"最近一次入库"含义里包含增重重建。
        """
        stmt = select(func.max(Document.updated_at)).where(
            Document.status == DocumentStatus.READY
        )
        perm_where = _permission_where(permission_tags)
        if perm_where is not None:
            stmt = stmt.where(perm_where)
        return (await self._session.execute(stmt)).scalar_one_or_none()

