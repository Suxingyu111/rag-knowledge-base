from langsmith import traceable

from app.workflows.rag_state import RAGState


@traceable(
    name="RAG.initial_query",
    process_inputs=lambda inputs: {
        "question": inputs["state"]["question"],
        "standalone_question": inputs["state"].get("standalone_question"),
    },
)
async def route_query(state: RAGState) -> RAGState:
    question = state.get("standalone_question") or state["question"]
    if state.get("multi_queries"):
        return {"route": "multi_query", "query": question}
    return {"route": "original", "query": question}
