"""混合检索器：向量 + 中文全文双路召回 + RRF 融合。

为什么用 RRF 而不是直接相加两路分数：
- 两路分数量纲完全不同（cosine sim ∈ [-1,1] vs ts_rank ∈ [0,+∞)），加起来没有物理意义
- RRF 只看排名，不依赖分数尺度，是工业界混合检索事实标准
- 公式：score(d) = sum_i 1 / (k + rank_i(d))，rank 从 1 开始
- 常数 k（默认 60）越小越偏向高排名条目；越大越平滑

实现选择：在应用层用 dict 累加，而不是写一条 FULL OUTER JOIN 大 SQL，
是为了让学员能逐行看清楚 RRF 融合到底在做什么。
"""

import asyncio
from uuid import UUID

from langsmith import traceable
from app.core.config import settings
from app.core.logging import get_logger
from app.db.session import AsyncSessionLocal
from app.retrieval.keyword_retriever import KeywordRetriever
from app.retrieval.vector_retriever import VectorRetriever, RetrievedChunk

logger = get_logger(__name__)


class HybridRetriever:
    """两路独立 session 并发召回。

    刻意不接收外部 session：
    - SQLAlchemy AsyncSession 不支持并发执行，两路 gather 共用一个 session 会
    把底层 asyncpg 连接搞成 InFailedSQLTransactionError，污染调用方事务
    - 检索过程纯只读，与调用方的写事务（落库 user / assistant 消息）天然解耦
    """
    @traceable(name="HybridRetriever.search", run_type="retriever")
    async def search(
        self,
        query: str,
        *,
        recall_top_k: int,
        final_top_k: int,
        permission_tags: list[str] | None = None,
        keyword_query: str | None = None,
    ) -> list[RetrievedChunk]:
        """
        两路并发召回 + RRF 融合 + 取 final Top-K。

        单路失败时可用另一侧的命中；没有命中且检索失败时交给调用方提示。
        """
        vector_result, keyword_result = await asyncio.gather(
            self._search(VectorRetriever, query, recall_top_k, permission_tags),
            self._search(KeywordRetriever, keyword_query or query, recall_top_k, permission_tags),
            return_exceptions=True,
        )
        results: list[list[RetrievedChunk]] = []
        errors: list[Exception] = []
        for label, result in (("vector", vector_result), ("keyword", keyword_result)):
            if isinstance(result, Exception):
                logger.warning("混合检索 %s 路失败", label, exc_info=result)
                errors.append(result)
                results.append([])
            elif isinstance(result, BaseException):
                raise result
            else:
                results.append(result)

        vector_hits, keyword_hits = results
        if errors and not (vector_hits or keyword_hits):
            raise errors[0]
        return rrf_fuse(
            vector_hits=vector_hits,
            keyword_hits=keyword_hits,
            k=settings.rrf_k,
            top_k=final_top_k,
        )

    @staticmethod
    async def _search(
        retriever_cls: type[VectorRetriever] | type[KeywordRetriever],
        query: str,
        top_k: int,
        permission_tags: list[str] | None,
    ) -> list[RetrievedChunk]:
        async with AsyncSessionLocal() as session:
            return await retriever_cls(session).search(query, top_k, permission_tags=permission_tags)


def rrf_fuse(
        vector_hits: list[RetrievedChunk],
        keyword_hits: list[RetrievedChunk],
        *,
        k: int,
        top_k: int,
) -> list[RetrievedChunk]:
    """RRF融合： rank 从 1 开始，分数 = sum 1/(k + rank).
    
    保留两路的 rank / score 与命中来源，便于前端调试面板展示。
    """
    by_id: dict[UUID, RetrievedChunk] = {}

    for rank, hit in enumerate(vector_hits, start=1):
        by_id[hit.chunk_id] = _with_vector(hit, rank=rank, k=k)

    for rank, hit in enumerate(keyword_hits, start=1):
        existing = by_id.get(hit.chunk_id)
        if existing is None:
            by_id[hit.chunk_id] = _with_keyword(hit, rank=rank, k=k)
        else:
            by_id[hit.chunk_id] = _merge_keyword_into(existing, hit, rank=rank, k=k)

    return sort_by_fusion(list(by_id.values()))[:top_k]


def sort_by_fusion(chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
    return sorted(chunks, key=lambda chunk: (-(chunk.rrf_score or 0.0), chunk.chunk_id))


def select_rerank_candidates(chunks: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
    """给两路各保留最多三个头部位置，其余按融合分填充。"""
    ranked = sort_by_fusion(chunks)
    reserved: set[UUID] = set()
    for source in ("vector_rank", "keyword_rank"):
        source_hits = [chunk for chunk in ranked if 1 <= (getattr(chunk, source) or 0) <= 3]
        source_hits.sort(key=lambda chunk: getattr(chunk, source))
        reserved.update(chunk.chunk_id for chunk in source_hits[:3])
    priority = sorted(ranked, key=lambda chunk: chunk.chunk_id not in reserved)
    return sort_by_fusion(priority[:top_k])


def _with_vector(hit: RetrievedChunk, *, rank: int, k: int) -> RetrievedChunk:
    rrf_score = 1.0 / (k + rank)
    return RetrievedChunk(
        chunk_id=hit.chunk_id,
        document_id=hit.document_id,
        document_name=hit.document_name,
        content=hit.content,
        page_no=hit.page_no,
        section_path=hit.section_path,
        score=rrf_score,
        sources=("vector", ),
        vector_rank=rank,
        vector_score=hit.vector_score,
        rrf_score=rrf_score,
    )


def _with_keyword(hit: RetrievedChunk, *, rank: int, k: int) -> RetrievedChunk:
    rrf_score = 1.0 / (k + rank)
    return RetrievedChunk(
        chunk_id=hit.chunk_id,
        document_id=hit.document_id,
        document_name=hit.document_name,
        content=hit.content,
        page_no=hit.page_no,
        section_path=hit.section_path,
        score=rrf_score,
        sources=("keyword", ),
        keyword_rank=rank,
        keyword_score=hit.keyword_score,
        rrf_score=rrf_score,
    )

def _merge_keyword_into(
    existing: RetrievedChunk,
    keyword_hit: RetrievedChunk,
    *,
    rank: int,
    k: int,
) -> RetrievedChunk:
    """existing 是已经只带 vector 信息的条目；把 keyword 路的 rank/score 叠加上来。"""
    new_rrf = (existing.rrf_score or 0.0) + 1.0 / (k + rank)
    return RetrievedChunk(
        chunk_id=existing.chunk_id,
        document_id=existing.document_id,
        document_name=existing.document_name,
        content=existing.content,
        page_no=existing.page_no,
        section_path=existing.section_path,
        score=new_rrf,
        sources=("vector", "keyword"),
        vector_rank=existing.vector_rank,
        vector_score=existing.vector_score,
        keyword_rank=rank,
        keyword_score=keyword_hit.keyword_score,
        rrf_score=new_rrf,
    )


