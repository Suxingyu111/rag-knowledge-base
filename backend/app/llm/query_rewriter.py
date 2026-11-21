import re
from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

from app.core.config import settings
from app.core.logging import get_logger
from app.db.models import Message, MessageRole
from app.llm.models import get_chat_model, thinking_options
from app.llm.prompts import (
    build_contextualize_messages,
    build_standalone_question_messages,
    build_rewrite_messages,
    build_hyde_messages,
    build_multi_query_messages,
)
from app.workflows.rag_state import QueryRoute

logger = get_logger(__name__)


@dataclass(frozen=True)
class QueryRouterResult:
    """
    Query 优化的统一返回结构。

    - route: 最终采用的策略
    - query: 要喂给向量检索的查询文本(rewrite/hyde 路径下是改写后的文本, 其余是原问题)
    - 余下三个字段按 route 选择性填充，便于前端调试展示和落库
    """
    route: QueryRoute
    query: str
    rewritten_query: str | None = None
    hyde_answer: str | None = None
    multi_queries: list[str] | None = None


class ReferenceBinding(BaseModel):
    reference: str = Field(min_length=1)
    entity: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\r\n]+$"),
    ]
    message_id: int = Field(ge=1)


class HistoryRewrite(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    bindings: list[ReferenceBinding] = Field(max_length=8)
    intent: str = Field(min_length=1, max_length=80)
    intent_message_id: int | None = Field(default=None, ge=1)


class ReferenceResolution(BaseModel):
    status: Literal["standalone", "resolved", "ambiguous", "missing_context"]
    question: str
    bindings: list[ReferenceBinding] = Field(max_length=8)


@dataclass(frozen=True)
class ContextualizedQuery:
    question: str
    required_terms: list[str] = field(default_factory=list)
    used_history_fallback: bool = False
    focused_queries: list[str] = field(default_factory=list)


def preserves_terms(query: str, terms: list[str]) -> bool:
    for term in terms:
        if not term:
            return False
        pattern = re.escape(term.casefold())
        if term[0].isascii() and term[0].isalnum():
            pattern = r"(?<![a-z0-9_])" + pattern
        if term[-1].isascii() and term[-1].isalnum():
            pattern += r"(?![a-z0-9_])"
        if not re.search(pattern, query.casefold()):
            return False
    return True


def _extract_text(content: str | list[str | dict]) -> str:
    """兼容 LangChain ChatModel 的 context 联合类型"""
    if isinstance(content, str):
        return content
    return "\n".join(part["text"] for part in content if isinstance(part, dict))

_ROLE_LABEL: dict[MessageRole, str] = {
    MessageRole.USER: "用户",
    MessageRole.ASSISTANT: "助手",
}

class QueryRewriter:
    """提供对话消歧和检索重试所需的查询改写。"""

    async def rewrite(self, question: str) -> str:
        """
        2. query_rewrite: 改写问题
        """
        messages = build_rewrite_messages(question)
        response = await get_chat_model().ainvoke(messages)
        return _extract_text(response.content).strip()

    async def hyde(self, question: str) -> str:
        """
        3. query_hyde: 生成假设答案
        """
        messages = build_hyde_messages(question)
        response = await get_chat_model().ainvoke(messages)
        return _extract_text(response.content).strip()

    async def multi_query(self, question: str, n: int) -> list[str]:
        """
        4. query_multi: 拆分子查询
        """
        messages = build_multi_query_messages(question, n)
        response = await get_chat_model().ainvoke(messages)
        text = _extract_text(response.content)
        queries = [line.strip(" \"'`。-·*1233456789.、") for line in text.splitlines()]
        return [q for q in queries if q][:n]  # 取前 n 条

    async def apply_route(
            self, question: str, route: QueryRoute, multi_query_count: int
    ) -> QueryRouterResult:
        """
        已知目标 route 时，按 route 执行对应改写链路并填充 QueryRouteResult.

        由检索规划器指定策略，跳过独立的模型路由决策。
        """
        try:
            if route == "rewrite":
                rewritten = await self.rewrite(question)
                if not rewritten:
                    return QueryRouterResult(route="original", query=question)
                return QueryRouterResult(route="rewrite", query=rewritten, rewritten_query=rewritten)
            if route == "hyde":
                hyde_answer = await self.hyde(question)
                if not hyde_answer:
                    return QueryRouterResult(route="original", query=question)
                return QueryRouterResult(route="hyde", query=hyde_answer, hyde_answer=hyde_answer)
            if route == "multi_query":
                multi_queries = await self.multi_query(question, multi_query_count)
                if not multi_queries:
                    return QueryRouterResult(route="original", query=question)
                return QueryRouterResult(route="multi_query", query=question, multi_queries=multi_queries)
            return QueryRouterResult(route="original", query=question)
        except Exception:
            logger.exception("apply_route 失败，降级 original: route=%s question=%r", route, question)
            return QueryRouterResult(route="original", query=question)

    async def contextualize(self, question: str, history: list[Message]) -> ContextualizedQuery:
        """补齐追问主体，必要时保留历史证据重试一次。"""
        evidence = {
            index: msg
            for index, msg in enumerate(history, start=1)
            if msg.role in _ROLE_LABEL and msg.content.strip()
        }
        fallback = ContextualizedQuery(question)
        if not evidence:
            return fallback
        history_text = "\n".join(
            f"[{index}] {_ROLE_LABEL[msg.role]}: {msg.content.strip()}"
            for index, msg in evidence.items()
        )

        latest_user_id = next(
            (index for index in reversed(evidence) if evidence[index].role == MessageRole.USER),
            next(reversed(evidence)),
        )
        omitted_subject = re.fullmatch(
            r"(?:那(?:么)?[，,]?)?(?:基础有哪些|基础是什么|(?:具体的?)?(?:操作)?命令(?:是)?什么|"
            r"怎么安装|如何安装|怎么操作|如何操作|有什么区别)[吗呢？?。！!]*",
            re.sub(r"\s+", "", question),
        ) is not None or question.rstrip("？?。！! ").endswith("呢")
        options = thinking_options(settings.contextualize_disable_thinking)
        for attempt in range(2):
            try:
                prompt_history = history_text
                if attempt:
                    prompt_history += (
                        "\n\n上次输出未通过校验。请重新核对每个指代对应的原文和消息编号，"
                        f"结合整个历史窗口，[{latest_user_id}] 为最近的用户问题，仅作为线索。"
                        "沿着最近几轮识别当前主题和继承的范围；当前问题明确切换子话题时，以本轮为准。"
                        "只从较早消息继承仍适用的范围，剔除已经转开的子话题。"
                    )
                messages = build_contextualize_messages(question=question, history=prompt_history)
                response = await get_chat_model().ainvoke(messages, config={"run_name": "contextualize"}, **options)
                result = ReferenceResolution.model_validate_json(_extract_text(response.content))
            except Exception:
                logger.exception("上下文改写失败")
                continue

            if result.status == "standalone" and not omitted_subject and not result.bindings:
                return fallback
            if result.status == "missing_context":
                continue

            bindings = result.bindings
            if not bindings or any(
                binding.message_id not in evidence
                or not preserves_terms(evidence[binding.message_id].content, [binding.entity])
                for binding in bindings
            ):
                logger.warning("指代绑定缺少有效的历史证据")
                continue

            entities = {}
            for binding in bindings:
                entities.setdefault(binding.entity.casefold(), binding.entity)
            terms = list(entities.values())
            if result.status == "ambiguous" and len(terms) >= 2:
                return ContextualizedQuery(
                    result.question.strip() if preserves_terms(result.question, terms) else question,
                    used_history_fallback=True,
                    focused_queries=[f"{term} {question}" for term in terms[:3]],
                )
            rewritten = result.question.strip()
            if result.status == "resolved" and rewritten and preserves_terms(rewritten, terms):
                if not omitted_subject or any(not preserves_terms(question, [term]) for term in terms):
                    return ContextualizedQuery(rewritten, required_terms=terms)
            logger.warning("上下文改写未通过指代校验")

        # 结构化绑定失败时，仍让模型综合整个历史窗口生成独立问句。
        try:
            messages = build_standalone_question_messages(question=question, history=history_text)
            response = await get_chat_model().ainvoke(
                messages, config={"run_name": "contextualize_fallback"}, **options
            )
            rewrite = HistoryRewrite.model_validate_json(_extract_text(response.content))
            intent_source = question
            if rewrite.intent_message_id is not None:
                source = evidence.get(rewrite.intent_message_id)
                if source is None:
                    return ContextualizedQuery(question, used_history_fallback=True)
                intent_source = source.content
            rewritten = rewrite.question.strip()
            terms = list(dict.fromkeys(binding.entity for binding in rewrite.bindings))
            if (
                terms
                and len(rewritten.splitlines()) == 1
                and all(binding.message_id in evidence
                        and preserves_terms(evidence[binding.message_id].content, [binding.entity])
                        for binding in rewrite.bindings)
                and preserves_terms(rewritten, [*terms, rewrite.intent])
                and preserves_terms(intent_source, [rewrite.intent])
                and (not omitted_subject or any(not preserves_terms(question, [term]) for term in terms))
            ):
                return ContextualizedQuery(rewritten, required_terms=terms, used_history_fallback=True)
        except Exception:
            logger.exception("全文历史综合改写失败")
        return ContextualizedQuery(question, used_history_fallback=True)


_rewriter: QueryRewriter | None = None


def get_query_rewriter() -> QueryRewriter:
    global _rewriter
    if _rewriter is None:
        _rewriter = QueryRewriter()
    return _rewriter
