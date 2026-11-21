from app.core.config import settings
from app.retrieval.vector_retriever import RetrievedChunk
from app.workflows.rag_state import RAGState


async def observe_context(state: RAGState) -> RAGState:
    chunks: list[RetrievedChunk] = state.get("retrieved_chunks", [])
    sufficient = _is_sufficient(chunks)
    best_score = _best_vector_score(chunks)

    steps = list(state.get("agent_steps", []))
    if steps:
        last = dict(steps[-1])
        last["retrieved_count"] = len(chunks)
        last["top_score"] = round(best_score, 4) if best_score is not None else None
        last["sufficient"] = sufficient
        steps[-1] = last

    return {
        "agent_steps": steps,
        "retrieval_round": state.get("retrieval_round", 0) + 1,
        "context_sufficient": sufficient,
    }

def _best_vector_score(chunks: list[RetrievedChunk]) -> float | None:
    return max((chunk.vector_score for chunk in chunks if chunk.vector_score is not None), default=None)


def _is_sufficient(chunks: list[RetrievedChunk]) -> bool:
    best_score = _best_vector_score(chunks)
    return best_score is not None and best_score >= settings.retrieval_min_score
