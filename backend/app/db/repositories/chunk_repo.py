"""文档分块的数据访问；事务由调用方 Service 管理。"""

from collections.abc import Sequence
from typing import TypedDict
from uuid import UUID

from sqlalchemy import delete, func, literal_column, select, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.sql.elements import ColumnElement

from app.core.config import settings
from app.db.models import DocumentChunk, Document


# 通配权限标签：admin 角色持有，含义"无视权限过滤"
WILDCARD_PERMISSION_TAG = "*"

def _permission_where(permission_tags: list[str] | None) -> ColumnElement[bool] | None:
    """
    构造文档可见性 WHERE 条件。

    - None：调用方(评测 / 启动期种子)显示不限制
    - 含 "*"：admin 通配，不加条件
    - 其他：'空权限标签视为公开' OR '数组重叠'

    返回 None 表示不附加任何额外 WHERE；非 None 时由调用方 .where() 拼上。
    """
    if permission_tags is None:
        return None
    if WILDCARD_PERMISSION_TAG in permission_tags:
        return None
    return or_(
        func.cardinality(Document.permission_tags) == 0,
        Document.permission_tags.op("&&")(permission_tags),
    )


class ChunkStats(TypedDict):
    """文档分块总数及正文字符长度统计，空集合的长度统计为 None。"""

    count: int
    avg: float | None
    min: int | None
    max: int | None


class ChunkRepository:
    """复用外部会话，仅执行查询和 flush，不提交、回滚或关闭会话。

    数据库异常原样交给 Service；文档归属、内容与向量校验由 Service 负责。
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, chunk: DocumentChunk) -> DocumentChunk:
        """新增单个分块并 flush，返回原实例。"""
        self._session.add(chunk)
        await self._session.flush()
        return chunk

    async def get_by_id(self, chunk_id: UUID) -> DocumentChunk | None:
        """按主键返回分块，不存在返回 None，不隐式加载 document。"""
        return await self._session.get(DocumentChunk, chunk_id)

    async def get_by_document_and_chunk_id(
        self, document_id: UUID, chunk_id: UUID
    ) -> DocumentChunk | None:
        """同时匹配文档和分块 ID；不存在或分块不属于该文档时返回 None。"""
        return await self._session.scalar(
            select(DocumentChunk).where(
                DocumentChunk.document_id == document_id,
                DocumentChunk.id == chunk_id,
            )
        )

    async def get_by_ids(self, chunk_ids: Sequence[UUID]) -> list[DocumentChunk]:
        """批量查询已有分块，按 ID 升序返回；忽略缺失和重复 ID。

        不保证输入顺序，Service 如需按检索结果排序，应按 ID 重新映射。
        """
        if not chunk_ids:
            return []
        statement = (
            select(DocumentChunk)
            .where(DocumentChunk.id.in_(chunk_ids))
            .order_by(DocumentChunk.id.asc())
        )
        return list((await self._session.scalars(statement)).all())

    async def add_chunks(self, chunks: Sequence[DocumentChunk]) -> list[DocumentChunk]:
        """批量写入分块；字段沿用模型定义，包括 embedding、extra_metadata。"""
        items = list(chunks)
        if items:
            self._session.add_all(items)
            await self._session.flush()
        return items

    async def get_chunks(self, document_id: UUID) -> list[DocumentChunk]:
        """按文档查询分块，以 chunk_index、id 升序稳定排列。"""
        statement = (
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index.asc(), DocumentChunk.id.asc())
        )
        return list((await self._session.scalars(statement)).all())

    async def list_chunks(
        self,
        document_id: UUID,
        *,
        offset: int = 0,
        limit: int = 20,
    ) -> list[DocumentChunk]:
        """按文档分页查询，以 chunk_index、id 升序稳定排列。"""
        if offset < 0 or limit <= 0:
            raise ValueError("offset 必须非负，limit 必须为正整数")
        statement = (
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index.asc(), DocumentChunk.id.asc())
            .offset(offset)
            .limit(limit)
        )
        return list((await self._session.scalars(statement)).all())

    async def count_chunks(self, document_id: UUID) -> int:
        """统计指定文档的分块数，无分块或文档不存在时返回 0。"""
        statement = (
            select(func.count())
            .select_from(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
        )
        return await self._session.scalar(statement)

    async def get_chunk_stats(self, document_id: UUID) -> ChunkStats:
        """一条 SQL 返回分块总数及 content 字符长度的 avg/min/max。

        空正文长度为 0；无分块时 count 为 0，其余为 None。
        不读取正文到 Python，不主动 flush，不区分文档不存在与无分块。
        """
        length = func.length(DocumentChunk.content)
        statement = select(
            func.count().label("count"),
            func.avg(length).label("avg"),
            func.min(length).label("min"),
            func.max(length).label("max"),
        ).where(DocumentChunk.document_id == document_id)
        count, avg, minimum, maximum = (await self._session.execute(statement)).one()
        return {
            "count": count,
            "avg": float(avg) if avg is not None else None,
            "min": minimum,
            "max": maximum,
        }

    async def delete(self, chunk_id: UUID) -> bool:
        """按主键物理删除单个分块，不存在返回 False。"""
        chunk = await self.get_by_id(chunk_id)
        if chunk is None:
            return False
        await self._session.delete(chunk)
        await self._session.flush()
        return True

    async def delete_chunks(self, document_id: UUID) -> int:
        """删除指定文档的全部分块，返回删除数，供 Service 组合重建事务。"""
        # 会话关闭了 autoflush，先写出待新增分块，使后续 DELETE 能覆盖它们。
        await self._session.flush()
        result = await self._session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
        )
        return result.rowcount

    async def delete_by_ids(self, chunk_ids: Sequence[UUID]) -> None:
        """按 id 批量删除：增量索引「删除失效 chunks」用。"""
        if not chunk_ids:
            return
        stmt = delete(DocumentChunk).where(DocumentChunk.id.in_(list(chunk_ids)))
        await self._session.execute(stmt)

    async def list_all_by_document(
        self, document_id: UUID
    ) -> list[DocumentChunk]:
        """拉取一篇文档的全部 chunks。
        
        增量索引比对旧 chunk_hash 用；文档 chunks 数量上限受 splitter 控制
        （单文档 50MB -> 数百条 chunk 量级），一次性加载内存可承受。
        """
        stmt = (
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.chunk_index.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def vector_search(
            self,
            query_embedding: list[float],
            top_k: int,
            *,
            permission_tags: list[str] | None = None
    ) -> list[tuple[DocumentChunk, float]]:
        if settings.retrieval_hnsw_ef_search is not None:
            await self._session.execute(
                select(func.set_config("hnsw.ef_search", str(settings.retrieval_hnsw_ef_search), True))
            )
        if settings.retrieval_hnsw_iterative_scan:
            await self._session.execute(
                select(func.set_config("hnsw.iterative_scan", "strict_order", True))
            )
        distance = DocumentChunk.embedding.cosine_distance(query_embedding)
        conditions: list[ColumnElement[bool]] = [
            Document.status == "ready",
        ]
        perm_where = _permission_where(permission_tags)
        if perm_where is not None:
            conditions.append(perm_where)

        stmt = (
            select(DocumentChunk, distance.label("distance"))
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(*conditions)
            .order_by(distance.asc())
            .limit(top_k)
            .options(selectinload(DocumentChunk.document))
        )
        result = await self._session.execute(stmt)
        rows = result.all()
        return [(chunk, float(dist)) for chunk, dist in rows]

    async def keyword_search(
            self,
            query: str,
            top_k: int,
            *,
            permission_tags: list[str] | None = None,
    ) -> list[tuple[DocumentChunk, float]]:
        """先执行严格 AND 查询，命中不足时放宽为有限词项的 OR。"""
        if top_k <= 0:
            return []
        config = literal_column("'chinese_zh'::regconfig")
        tsquery = func.plainto_tsquery(config, query)
        rows = await self._keyword_matches(tsquery, top_k, permission_tags)
        if len(rows) >= min(3, top_k):
            return rows

        terms = await self._session.scalar(select(func.tsvector_to_array(func.to_tsvector(config, query))))
        core_terms = sorted((term for term in terms or [] if len(term) >= 2), key=lambda term: (-len(term), term))[:6]
        if len(core_terms) < 2:
            return rows

        relaxed = func.plainto_tsquery(config, core_terms[0])
        for term in core_terms[1:]:
            relaxed = relaxed.op("||")(func.plainto_tsquery(config, term))
        extra = await self._keyword_matches(
            relaxed, top_k - len(rows), permission_tags, exclude_ids=[chunk.id for chunk, _ in rows]
        )
        return rows + extra

    async def _keyword_matches(
            self,
            tsquery: ColumnElement,
            top_k: int,
            permission_tags: list[str] | None,
            *,
            exclude_ids: Sequence[UUID] = (),
    ) -> list[tuple[DocumentChunk, float]]:
        rank_expr = func.ts_rank(DocumentChunk.content_tsv, tsquery)
        conditions: list[ColumnElement[bool]] = [
            Document.status == "ready",
            DocumentChunk.content_tsv.op("@@")(tsquery),
        ]
        perm_where = _permission_where(permission_tags)
        if perm_where is not None:
            conditions.append(perm_where)
        if exclude_ids:
            conditions.append(DocumentChunk.id.not_in(exclude_ids))

        stmt = (
            select(DocumentChunk, rank_expr.label("rank"))
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(*conditions)
            .order_by(rank_expr.desc(), DocumentChunk.id.asc())
            .limit(top_k)
            .options(selectinload(DocumentChunk.document))
        )
        rows = (await self._session.execute(stmt)).all()
        return [(chunk, float(rank)) for chunk, rank in rows]

    async def count_visible(
        self,
        *,
        permission_tags: list[str] | None = None
    ) -> int:
        """统计可见 chunk 总数。仅命中 status='ready' 文档，与检索口径一致。
        
        MCP get_knowledge_base_stats 用：让外部 Agent 看到的"知识库规模"
        与实际被检索到的 chunk 数量对齐。
        """
        stmt = (
            select(func.count())
            .select_from(DocumentChunk)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(Document.status == "ready")
        )
        perm_where = _permission_where(permission_tags)
        if perm_where is not None:
            stmt = stmt.where(perm_where)
        return int((await self._session.execute(stmt)).scalar_one())
