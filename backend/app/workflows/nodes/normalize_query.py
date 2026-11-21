import re

from app.workflows.rag_state import RAGState
from app.llm.query_rewriter import get_query_rewriter

async def normalize_query(state: RAGState) -> RAGState:
    # 聊天入口可能已为语义缓存执行了本节点。
    if state.get("standalone_question"):
        return {}

    history = state.get("chat_history") or []
    # 仅放行明确命名文档的固定问句，避免自由文本中的省略和指代误判。
    named_document_summary = re.fullmatch(
        r"(?:请)?(?:总结|概括)《[^《》\n]{1,120}》(?:的(?:主要内容|核心观点))?[。？！?]?",
        state["question"].strip(),
    )
    if not history or named_document_summary:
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
