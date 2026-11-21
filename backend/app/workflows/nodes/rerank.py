from app.core.config import settings
from app.llm.reranker import get_reranker
from app.retrieval.hybrid_retriever import select_rerank_candidates
from app.retrieval.vector_retriever import RetrievedChunk
from app.workflows.rag_state import RAGState

async def rerank(state: RAGState) -> RAGState:
    chunks = state.get("retrieved_chunks", [])
    if not settings.rerank_enabled:
        return {"retrieved_chunks": _unique_evidence(chunks, settings.retrieval_top_k)}

    candidates = {chunk.chunk_id: chunk for chunk in state.get("initial_chunks", [])}
    for chunk in chunks:
        previous = candidates.get(chunk.chunk_id)
        if previous is None or (chunk.rrf_score or 0.0) >= (previous.rrf_score or 0.0):
            candidates[chunk.chunk_id] = chunk
    selected = select_rerank_candidates(list(candidates.values()), settings.retrieval_rerank_top_k)
    if not selected:
        return {}
    question = state.get("standalone_question") or state["question"]
    reranked = await get_reranker().rerank(question, selected)
    return {"retrieved_chunks": _unique_evidence(reranked, settings.retrieval_top_k)}


def _unique_evidence(ranked: list[RetrievedChunk], top_k: int) -> list[RetrievedChunk]:
    """保留同一正文的最高排名来源，再从后续候选补齐。"""
    seen: set[str] = set()
    evidence: list[RetrievedChunk] = []
    for chunk in ranked:
        if len(evidence) >= top_k:
            break
        content = chunk.content.strip()
        if content and content not in seen:
            seen.add(content)
            evidence.append(chunk)
    return evidence
