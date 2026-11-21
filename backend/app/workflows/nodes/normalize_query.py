from app.workflows.rag_state import RAGState
from app.llm.query_rewriter import get_query_rewriter

async def normalize_query(state: RAGState) -> RAGState:
    # 聊天入口可能已为语义缓存执行了本节点。
    if state.get("standalone_question"):
        return {}

    history = state.get("chat_history") or []
    if not history:
        return {"standalone_question": state["question"]}

    rewritten = await get_query_rewriter().contextualize(
        question=state["question"], history=history
    )
    return {
        "standalone_question": rewritten.question,
        "multi_queries": rewritten.focused_queries or None,
        "required_terms": rewritten.required_terms,
        "used_history_fallback": rewritten.used_history_fallback,
    }
