from app.core.config import settings
from app.workflows.rag_state import RAGState


async def judge_context(state: RAGState) -> RAGState:
    chunks = state.get("retrieved_chunks", [])
    score = None
    threshold = settings.retrieval_min_score
    if chunks:
        top = chunks[0]
        if top.rerank_score is not None:
            score = top.rerank_score
            threshold = settings.rerank_min_score
        else:
            score = top.vector_score

    sufficient = score is not None and score >= threshold
    update: RAGState = {"context_is_enough": sufficient}
    steps = state.get("agent_steps", [])
    if steps:
        # 结束轮记录最终候选的实际判定；此前轮次保留触发重试的观察结果。
        final_step = dict(steps[-1], sufficient=sufficient,
                          top_score=round(score, 4) if score is not None else None)
        update["agent_steps"] = [*steps[:-1], final_step]
    return update
