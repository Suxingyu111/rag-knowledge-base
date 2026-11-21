from app.core.config import settings
from app.llm.reranker import get_reranker
from app.workflows.rag_state import RAGState

async def rerank(state: RAGState) -> RAGState:
    chunks = state.get("retrieved_chunks", [])
    if not settings.rerank_enabled or not (chunks or state.get("initial_chunks")):
        return {}

    candidates = {chunk.chunk_id: chunk for chunk in state.get("initial_chunks", [])}
    candidates.update((chunk.chunk_id, chunk) for chunk in chunks)
    question = state.get("standalone_question") or state["question"]
    reranked = await get_reranker().rerank(question, list(candidates.values()))
    return {"retrieved_chunks": reranked[: settings.retrieval_top_k]}
