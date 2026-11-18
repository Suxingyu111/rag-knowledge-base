from __future__ import annotations

import base64
import binascii
from typing import Literal

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from app.api.schemas.documents import DocumentStatusValue
from app.core.exceptions import AppException
from app.core.logging import get_logger
from app.db.models import DocumentStatus
from app.db.session import AsyncSessionLocal
from app.mcp_server.auth import require_admin, resolve_current_user
from app.mcp_server.schemas import (
    MCPAskAnswer,
    MCPCitation,
    MCPDocumentItem,
    MCPDocumentList,
    MCPDocumentStatus,
    MCPStats,
    MCPUploadResult,
)
from app.services.chat_service import ChatService
from app.services.document_service import DocumentService
from app.services.document_service import DocumentStatus
from app.services.permission_service import compute_user_permission_tags
from app.services.permission_service import is_admin


logger = get_logger(__name__)


def _to_tool_error(exc: Exception, *, default: str) -> ToolError:
    """统一把业务异常翻译为 MCP ToolError。
    
    AppException 的 message 是面向用户的中文描述，可直接透出给 Agent；
    其余未识别异常不暴露内部细节，统一兜底文案。
    """
    if isinstance(exc, AppException):
        return ToolError(exc.message)
    logger.exception("MCP tool unexpected error")
    return ToolError(default)


def _viewer_tags(user) -> list[str] | None:
    """admin 视角转 None；普通用户传合并后的有效标签。与 REST 同口径。"""
    return None if is_admin(user) else compute_user_permission_tags(user)


def _enum_value(value):
    """枚举成员或其字符串值 -> 字符串。

    这些状态列在 models 里声明为 String(...) 而非 SQLAlchemy Enum，
    从库里查出来是裸 str；刚构造出来尚未 refresh 的对象则可能还是枚举
    成员，两种都要兼容（否则 ``.value`` 会在 str 上抛 AttributeError）。
    """
    return getattr(value, "value", value)


def _status_value(status: DocumentStatus) -> DocumentStatusValue:
    """枚举 -> 字面量字符串，让 MCP schema 字段稳定为联合字面量"""
    return _enum_value(status)


def _to_document_item(document) -> MCPDocumentItem:
    """ORM Document -> MCP 列表项。

    不能直接用 ``model_validate``：ORM 上版本号列叫 ``verson``（历史拼写，
    对应数据库列名），而 MCP schema 对外字段是 ``version``，from_attributes
    按名字读取会取不到，直接抛 ValidationError。
    """
    return MCPDocumentItem(
        id=document.id,
        name=document.name,
        status=_status_value(document.status),
        mime_type=document.mime_type,
        size=document.size,
        version=document.verson,
        permission_tags=document.permission_tags or [],
        created_at=document.created_at,
        updated_at=document.updated_at,
    )


def _task_type_value(task) -> Literal["ingest", "reindex"] | None:
    return _enum_value(task.task_type) if task else None


def _task_status_value(task):
    return _enum_value(task.status) if task else None


def _parse_uuid(raw: str, *, field: str):
    from uuid import UUID

    try:
        return UUID(raw)
    except (TypeError, ValueError) as exc:
        raise ToolError(f"{field} 不是合法的 UUID") from exc


class _Base64UploadFile:
    """把已 decode 的 bytes 包装成兼容 FastAPI UploadFile 的轻量对象。

    DocumentService.upload 只用到 `filename / content_type / read()`三个
    属性，这里满足这个最小接口即可，避免再引入 `python-multipart` 的
    SpooledTemporaryFile。
    """

    def __init__(
        self,
        *,
        filename: str,
        content: bytes,
        content_type: str | None,
    ) -> None:
        self.filename = filename
        self.content_type = content_type or ""
        self._content = content

    async def read(self, size: int = -1) -> bytes:
        # size 只用于对齐 UploadFile 接口：DocumentService.upload 会传
        # max_size + 1 做超限探测，这里内容已在内存中，直接整体返回。
        return self._content


def register_tools(mcp: FastMCP) -> None:
    """把 5 个知识库工具挂到给定 FastMCP 实例。"""

    @mcp.tool(
        name="ask_knowledge_base",
        title="知识库问答",
        description=(
            "向知识库提问并得到带引用的答案。检索按调用者的权益标签过滤；"
            "命中阈值不足或答案校验未通过时返回 refused=true 与统一拒答文案。"
        ),
    )
    async def ask_knowledge_base(question: str, ctx: Context) -> MCPAskAnswer:
        user = await resolve_current_user(ctx)
        question = question.strip()
        if not question:
            raise ToolError("question 不能为空")

        async with AsyncSessionLocal() as session:
            service = ChatService(session)
            try:
                result = await service.answer_for_mcp(question, current_user=user)
            except Exception as exc:
                raise _to_tool_error(exc, default="问答处理失败") from exc

        citations = [
            MCPCitation(
                ordinal=int(c["ordinal"]),
                document_id=c["document_id"],
                document_name=c["document_name"],
                page_no=c.get("page_no"),
                section_path=c.get("section_path"),
                quote=c.get("quote", ""),
            )
            for c in result.citations
        ]
        return MCPAskAnswer(
            answer=result.answer,
            refused=result.refused,
            citations=citations,
            trace_id=result.trace_id,
        )

    @mcp.tool(
        name="upload_document",
        title="上传文档",
        description=(
            "上传文件到知识库(仅管理员)。content_base64 是文件原字节的 "
            "base64 编码；服务端按 sha256 做幂等，相同内容会复用现有文档。"
            "解析与向量化有 Celery 异步执行，调用方可通过 get_document_status 轮询进度。"
        )
    )
    async def upload_document(
        filename: str,
        content_base64: str,
        ctx: Context,
        mime_type: str | None = None,
        permission_tags: list[str] | None = None
    ) -> MCPUploadResult:
        admin = await resolve_current_user(ctx)
        require_admin(admin)

        if not filename.strip():
            raise ToolError("filenema 不能为空")

        try:
            content = base64.b64decode(content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ToolError("content_base64 不是合法的 base64 编码") from exc

        upload_file = _Base64UploadFile(
            filename=filename,
            content=content,
            content_type=mime_type,
        )

        async with AsyncSessionLocal() as session:
            service = DocumentService(session)
            try:
                document = await service.upload(
                    upload_file,
                    created_by=admin.id,
                    permission_tags=permission_tags,
                )
            except Exception as exc:
                raise _to_tool_error(exc, default="文档上传失败") from exc

        return MCPUploadResult(
            document_id=document.id,
            name=document.name,
            status=_status_value(document.status),
            version=document.verson,
            file_hash=document.file_hash,
        )

    @mcp.tool(
        name="list_documents",
        title="列出文档",
        description="按更新时间倒序分页列出当前用户的可见性。"
    )
    async def list_documents(
        ctx: Context,
        page: int = 1,
        page_size: int = 20,
        status: DocumentStatusValue | None = None
    ) -> MCPDocumentList:
        user = await resolve_current_user(ctx)
        if page < 1:
            raise ToolError("page 必须 >= 1")
        if page_size < 1 or page_size > 100:
            raise ToolError("page_size 必须在 1-100 之间")

        async with AsyncSessionLocal() as session:
            service = DocumentService(session)
            try:
                # service 的签名是 keyword-only 且用 offset/limit，
                # 与工具对外暴露的 page/page_size 需要换算后按名字传。
                items, total = await service.list_documents(
                    status=DocumentStatus(status) if status else None,
                    permission_tags=_viewer_tags(user),
                    offset=(page - 1) * page_size,
                    limit=page_size,
                )
            except Exception as exc:
                raise _to_tool_error(exc, default="文档列表查询失败") from exc

        return MCPDocumentList(
            items=[_to_document_item(d) for d in items],
            total=total,
            page=page,
            page_size=page_size,
        )

    @mcp.tool(
        name="get_document_status",
        title="查询文档状态",
        description=(
            "返回文档当前状态与最近一次入库任务（ingest / reindex）的进度。"
            "适合 upload_document 后轮询到 status='ready'。 "
        )
    )
    async def get_document_status(
        document_id: str,
        ctx: Context
    ) -> MCPDocumentStatus:
        user = await resolve_current_user(ctx)
        document_uuid = _parse_uuid(document_id, field="document_id")

        async with AsyncSessionLocal() as session:
            service = DocumentService(session)
            try:
                document = await service.get_document(
                    document_uuid, permission_tags=_viewer_tags(user)
                )
                latest = await service.get_latest_task(document.id)
            except Exception as exc:
                raise _to_tool_error(exc, default="文档状态查询失败") from exc

        return MCPDocumentStatus(
            document_id=document.id,
            name=document.name,
            status=document.status,
            version=document.verson,
            error_message=document.error_message,
            latest_task_type=_task_type_value(latest),
            latest_task_status=_task_status_value(latest),
            latest_task_progress_total=latest.progress_total if latest else None,
            latest_task_progress_done=latest.progress_done if latest else None,
            latest_task_error_message=latest.error_message if latest else None,
        )

    @mcp.tool(
        name="get_knowledge_base_stats",
        title="知识库概览",
        description=(
            "返回当前用户视角的文档总数 / chunk 总数 / 最近入库时间。"
            "admin 看全量，普通用户严格按权限标签过滤后统计。"
        )
    )
    async def get_knowledge_base_stats(ctx: Context) -> MCPStats:
        user = await resolve_current_user(ctx)
        async with AsyncSessionLocal() as session:
            service = DocumentService(session)
            try:
                stats = await service.get_stats(permission_tags=_viewer_tags(user))
            except Exception as exc:
                raise _to_tool_error(exc, default="知识库统计查询失败") from exc

        return MCPStats(
            document_count=stats.document_count,
            chunk_count=stats.chunk_count,
            last_indexed_at=stats.last_indexed_at,
        )
