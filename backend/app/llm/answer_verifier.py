from app.core.config import settings
import json
import re
from dataclasses import dataclass

from langchain_core.messages import HumanMessage

from app.core.logging import get_logger
from app.core.public_errors import public_error

from app.retrieval.vector_retriever import RetrievedChunk
from app.llm.models import get_chat_model, thinking_options
from app.llm.prompts import build_verify_answer_messages, format_context

logger = get_logger(__name__)


@dataclass(frozen=True)
class VerifyResult:
    """
    answer_verifier 单次校验结果。

    verified=True 时 reason 可能是空字符串（不需要解释为什么通过）。
    """

    verified: bool
    reason: str
    corrected_answer: str | None = None


class AnswerVerifier:
    """LLM 答案可信度校验器。"""

    async def verify(
        self,
        question: str,
        answer: str,
        chunks: list[RetrievedChunk],
    ) -> VerifyResult:
        if not chunks or not answer.strip():
            return VerifyResult(verified=False, reason="缺少可校验的答案或参考片段")

        try:
            messages = build_verify_answer_messages(
                question=question,
                answer=answer,
                chunks_text=format_context(chunks),
            )
            response = await get_chat_model().ainvoke(messages, config={"run_name": "verify_answer"}, **thinking_options(settings.verify_disable_thinking))
            raw = _extract_text(response.content).strip()
            result = _parse_result(raw, answer, len(chunks))
            if not result.verified and "引用" in result.reason:
                # 用原文摘录恢复答案，避免第二次再要求模型数一遍草稿中的编号。
                messages.append(HumanMessage(content=(
                    "重新核对当前问题。原稿及原稿中的引用编号都可以舍弃。"
                    "如果参考片段可以回答问题，从片段中逐字摘取能直接回答问题的完整句子，"
                    "按回答顺序输出 JSON，例如 "
                    '{"verified":true,"excerpts":[{"ordinal":2,"quote":"片段中的完整原句"}]}。'
                    "没有依据时返回 verified=false 和 reason。只输出 JSON。"
                )))
                retry = await get_chat_model().ainvoke(
                    messages, config={"run_name": "repair_citations"},
                    **thinking_options(settings.verify_disable_thinking),
                )
                return _parse_recovery(_extract_text(retry.content), answer, chunks)
            return result
        except Exception as exc:
            logger.exception("答案校验服务调用失败")
            error = public_error(exc, code="answer_verification_failed", message="校验服务调用失败，请稍后重试。")
            return VerifyResult(verified=False, reason=error.message)


def _read_json(raw: str) -> dict:
    text = raw.strip()
    # 容错：模型偶尔会把 JSON 包住 ```json...``` 里
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        logger.warning("answer verifier JSON 解析失败，按校验未通过处理：raw=%r", raw)
        return {}
    return data if isinstance(data, dict) else {}


def _parse_recovery(raw: str, answer: str, chunks: list[RetrievedChunk]) -> VerifyResult:
    data = _read_json(raw)
    if "excerpts" not in data:
        # 兼容模型沿用首轮协议，包含明确确认原稿已通过的情况。
        return _parse_result(raw, answer, len(chunks))
    if data.get("verified") is not True:
        return VerifyResult(False, str(data.get("reason") or "参考片段不足以支撑答案"))
    excerpts = data["excerpts"]
    lines = []
    if isinstance(excerpts, list):
        for item in excerpts:
            if not isinstance(item, dict):
                break
            ordinal, quote = item.get("ordinal"), item.get("quote")
            if (type(ordinal) is not int or not 1 <= ordinal <= len(chunks)
                    or not isinstance(quote, str) or not quote.strip()
                    or quote not in chunks[ordinal - 1].content):
                break
            lines.append(f"{quote.strip()} [{ordinal}]")
        else:
            if lines:
                return VerifyResult(True, "已按参考片段原文回答", "\n\n".join(lines))
    return VerifyResult(False, "未能核实修正答案的原文出处")


def _parse_result(raw: str, answer: str, chunk_count: int) -> VerifyResult:
    data = _read_json(raw)
    verified_raw = data.get("verified")
    # 严格只认布尔值；字符串 "true" / 1 等都视为非法，避免歧义
    if not isinstance(verified_raw, bool):
        logger.warning(
            "answer verifier 返回 verified 字段非布尔，按校验未通过处理：raw=%r", raw
        )
        return VerifyResult(verified=False, reason="答案校验结果缺少有效结论")
    
    reason = str(data.get("reason") or "").strip()
    if verified_raw and "citation_ordinals" in data:
        ordinals = data["citation_ordinals"]
        citations = re.compile(r"\[([0-9]+)\]")
        if (not isinstance(ordinals, list) or not ordinals
                or len(ordinals) != len(citations.findall(answer))
                or any(type(n) is not int or not 1 <= n <= chunk_count for n in ordinals)):
            return VerifyResult(False, "引用修正结果无效")
        replacements = iter(ordinals)
        corrected = citations.sub(lambda _: f"[{next(replacements)}]", answer)
        return VerifyResult(True, reason, corrected)
    return VerifyResult(verified=verified_raw, reason=reason)

def _extract_text(content: str | list[str | dict]) -> str:
    """兼容 langchain ChatModel 的 content 联合类型。"""
    if isinstance(content, str):
        return content
    return "".join(part.get("text", "") for part in content if isinstance(part, dict))


_verifier: AnswerVerifier | None = None

def get_answer_verifier() -> AnswerVerifier:
    global _verifier
    if _verifier is None:
        _verifier = AnswerVerifier()
    return _verifier