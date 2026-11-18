"""文档业务服务使用的上传类型校验。"""

import hashlib
from http import HTTPStatus
from pathlib import Path
from uuid import UUID
from dataclasses import dataclass
from datetime import datetime

from fastapi import UploadFile
from kombu.exceptions import KombuError
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger

from app.core.exceptions import AppException, BadRequestError, ConflictError, NotFoundError, PermissionDeniedError, ValidationError
from app.db.models import Document, DocumentChunk, DocumentStatus, IngestionTaskType, IngestionTask, IngestionTaskStatus
from app.db.repositories.document_repo import DocumentRepository
from app.db.repositories.chunk_repo import ChunkRepository, ChunkStats
from app.ingestion.pipeline import ingest_document
from app.storage.file_service import FileService, get_file_service
from app.services.role_service import _normalize_tags
from app.db.repositories.ingestion_task_repo import IngestionTaskRepository
from app.ingestion.tasks import ingest_document_task, reindex_document_task

logger = get_logger(__name__)

_REINDEX_DUPLICATE_CONTENT = "文件内容已存在于其他文档，请选择不同内容的文件。"

MIME_TO_EXTENSIONS: dict[str, set[str]] = {
    "application/pdf": {".pdf"},
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": {".docx"},
    "text/markdown": {".md", ".markdown"},
    "text/x-markdown": {".md", ".markdown"},
    "text/plain": {".txt", ".md", ".markdown"},
    "text/html": {".html", ".htm"},
    "application/xhtml+xml": {".html", ".htm"},
}
# 同一后缀可接受多个 MIME；反向映射明确指定存储时的规范 MIME。
EXTENSION_TO_MIME: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".html": "text/html",
    ".htm": "text/html",
}


def _resolve_mime_and_suffix(file: UploadFile) -> tuple[str, str]:
    """联合校验声明的 MIME 与后缀，返回规范 MIME 和扩展名。

    缺失 MIME 或通用二进制 MIME 时按后缀判断；明确声明的 MIME
    必须与后缀一致。本函数不读取文件内容，不能用于验证真实文件格式。
    """
    extension = Path(file.filename or "").suffix.lower()
    expected_mime = EXTENSION_TO_MIME.get(extension)
    if expected_mime is None:
        raise BadRequestError("不支持的文件扩展名")

    mime_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    if mime_type in ("", "application/octet-stream"):
        return expected_mime, extension
    if mime_type not in MIME_TO_EXTENSIONS:
        raise BadRequestError("不支持的文件 MIME 类型")
    if extension not in MIME_TO_EXTENSIONS[mime_type]:
        raise BadRequestError("文件 MIME 类型与扩展名不匹配")
    return expected_mime, extension


_DELETEABLE_STATUSES = frozenset(
    {DocumentStatus.READY, DocumentStatus.FAILED, DocumentStatus.UPLOADING}
)


@dataclass(frozen=True)
class KnowledgeBaseStats:
    """知识库整体规模快照，按调用者权限范围统计。
    
    chunk_count 仅计入 status='ready' 的文档，与检索可见性一致；
    last_indexed_at 取最近一次 ready 文档的 updated_at (含 reindex 后的刷新)。
    """
    document_count: int
    chunk_count: int
    last_indexed_at: datetime | None


class DocumentService:
    """组装文档存储与入库流程；上传成功后自行提交事务。"""

    def __init__(self, session: AsyncSession, file_service: FileService | None = None) -> None:
        self._session = session
        self._document_repo = DocumentRepository(session)
        self._chunk_repo = ChunkRepository(session)
        self._task_repo = IngestionTaskRepository(session)
        self._file_service = file_service if file_service is not None else get_file_service()

    async def upload(
        self,
        file: UploadFile,
        *,
        created_by: UUID | None = None,
        permission_tags: list[str] | None = None
    ) -> Document:
        """校验、按内容去重并上传；记录提交成功后才调度独立会话的流水线。"""
        mime_type, suffix = _resolve_mime_and_suffix(file)
        max_size = settings.upload_max_size_mb * 1024 * 1024
        content = await file.read(max_size + 1)
        if not content:
            raise BadRequestError("不能上传空文件")
        if len(content) > max_size:
            raise BadRequestError(f"文件大小不能超过 {settings.upload_max_size_mb} MB")

        file_hash = hashlib.sha256(content).hexdigest()
        existing = await self._document_repo.get_by_hash(file_hash)
        if existing is not None:
            return existing

        object_key = await self._file_service.upload(
            content=content, file_hash=file_hash, suffix=suffix, mime_type=mime_type
        )
        document = Document(
            name=file.filename,
            file_hash=file_hash,
            mime_type=mime_type,
            size=len(content),
            storage_provider="cos",
            cos_bucket=self._file_service.bucket,
            cos_object_key=object_key,
            cos_region=self._file_service.region,
            status=DocumentStatus.UPLOADING,
            permission_tags=_normalize_tags(permission_tags),
            created_by=created_by,
        )
        try:
            await self._document_repo.add(document)
            task = await self._task_repo.create(document.id, IngestionTaskType.INGEST)
            await self._session.commit()
        except IntegrityError:
            await self._session.rollback()
            existing = await self._document_repo.get_by_hash(file_hash)
            if existing is not None:
                return existing
            raise
        except Exception:
            await self._session.rollback()
            raise

        await self._dispatch_ingestion(document, task)
        return document


    async def get_document(
        self,
        document_id: UUID,
        *,
        permission_tags: list[str] | None = None
    ) -> Document:
        """按 ID 获取文档；不存在时抛出业务异常。"""
        document = await self._document_repo.get_by_id(document_id, permission_tags=permission_tags)
        if document is None:
            raise NotFoundError("文档不存在")
        return document

    async def list_documents(
        self,
        *,
        status: DocumentStatus | None = None,
        permission_tags: list[str] | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[Document], int]:
        """按创建时间和 ID 倒序分页，并返回相同筛选条件下的总数。"""
        if offset < 0 or limit <= 0:
            raise BadRequestError("offset 必须非负，limit 必须为正整数")
        return await self._document_repo.list_documents(
            status=status, offset=offset, limit=limit, permission_tags=permission_tags
        )

    async def get_preview_content(
        self,
        document_id: UUID,
        *,
        permission_tags: list[str] | None = None,
    ) -> tuple[bytes, str]:
        """预览内容由后端返回，避免 COS 强制 attachment 破坏 iframe。"""
        document = await self.get_document(document_id, permission_tags=permission_tags)
        if document.mime_type not in {"application/pdf", "text/html", "application/xhtml+xml"}:
            raise BadRequestError("此接口仅支持 PDF 或 HTML 预览")
        content = await self._file_service.download(document.cos_object_key)
        mime_type = "application/pdf" if document.mime_type == "application/pdf" else "text/html"
        return content, mime_type

    async def get_text_content(
        self,
        document_id: UUID,
        *,
        permission_tags: list[str] | None = None,
    ) -> str:
        """通过后端读取文本原文，避免浏览器跟随 COS 跳转触发跨域限制。"""
        document = await self.get_document(document_id, permission_tags=permission_tags)
        if document.mime_type not in {"text/plain", "text/markdown", "text/x-markdown"}:
            raise BadRequestError("仅支持读取 TXT 或 Markdown 原文，请下载其他类型文件")
        content = await self._file_service.download(document.cos_object_key)
        try:
            return content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise BadRequestError("文本文件不是有效 UTF-8 编码，请下载原文件查看") from exc

    async def get_file_url(
        self,
        document_id: UUID,
        *,
        disposition: int = 0,
        permission_tags: list[str] | None = None,
    ) -> str:
        """访问原文件：0 尝试内联预览，1 强制下载，不限制入库状态。"""
        document = await self.get_document(document_id, permission_tags=permission_tags)
        mime_type = document.mime_type
        if disposition == 0 and mime_type in {
            "text/plain", "text/markdown", "text/x-markdown",
            "text/html", "application/xhtml+xml",
        }:
            mime_type = "text/plain"
        return await self._file_service.get_file_url(
            document.cos_object_key,
            filename=document.name,
            mime_type=mime_type,
            disposition="attachment" if disposition == 1 else "inline",
        )

    async def delete_document(self, document_id: UUID, admin_id: UUID) -> None:
        """先提交数据库删除，再尽力删除 COS；存储失败仅记录告警。"""
        if not admin_id:
            raise PermissionDeniedError("删除需要管理员权限")
        document = await self.get_document(document_id)
        if document.status not in _DELETEABLE_STATUSES:
            raise ConflictError("文档正在处理中，暂不能删除")
        object_key = document.cos_object_key
        try:
            if not await self._document_repo.delete(document_id):
                raise NotFoundError("文档不存在")
            await self._session.commit()
        except Exception:
            await self._session.rollback()
            raise

        try:
            await self._file_service.delete(object_key)
        except Exception as exc:
            logger.warning(
                "COS 文档删除失败: document_id=%s, key=%s, err=%s",
                document_id, object_key, exc,
            )


    async def retry(self, document_id: UUID, admin_id: UUID | None) -> Document:
        """按最近失败的任务类型重新调度，首次入库清理残余分块。"""
        if not admin_id:
            raise PermissionDeniedError("重试需要管理员权限")
        document = await self.get_document(document_id)
        if document.status != DocumentStatus.FAILED:
            raise ConflictError("仅失败的文档可以重试")

        latest = await self._task_repo.get_latest_by_document(document_id)
        task_type = IngestionTaskType(latest.task_type) if latest else IngestionTaskType.INGEST
        status = DocumentStatus.PARSING if task_type == IngestionTaskType.REINDEX else DocumentStatus.UPLOADING
        try:
            if task_type == IngestionTaskType.INGEST:
                await self._chunk_repo.delete_chunks(document_id)
            document = await self._document_repo.update_status(document_id, status, error_message=None)
            if document is None:
                raise NotFoundError("文档不存在")
            task = await self._task_repo.create(document.id, task_type)
            await self._session.commit()
        except Exception:
            await self._session.rollback()
            raise

        await self._dispatch_ingestion(document, task)
        return document


    async def get_chunk(self, document_id: UUID, chunk_id: UUID, permission_tags: list[str] | None = None) -> DocumentChunk:
        """获取指定文档的分块，缺失或不属于该文档时返回业务 404。"""
        await self.get_document(document_id, permission_tags=permission_tags)
        chunk = await self._chunk_repo.get_by_document_and_chunk_id(document_id, chunk_id)
        if chunk is None:
            raise NotFoundError("文档分块不存在")
        return chunk

    async def list_chunks(
        self,
        document_id: UUID,
        permission_tags: list[str] | None = None,
        *,
        offset: int = 0,
        limit: int = 20,
    ) -> list[DocumentChunk]:
        """分页浏览指定文档的分块，按 chunk_index 和 ID 升序返回。"""
        if offset < 0 or limit <= 0:
            raise BadRequestError("offset 必须非负，limit 必须为正整数")
        await self.get_document(document_id, permission_tags=permission_tags)
        return await self._chunk_repo.list_chunks(document_id, offset=offset, limit=limit)

    async def count_chunks(self, document_id: UUID, permission_tags: list[str] | None = None) -> int:
        """统计指定文档的分块总数；文档不存在时返回业务 404。"""
        await self.get_document(document_id, permission_tags=permission_tags)
        return await self._chunk_repo.count_chunks(document_id)

    async def get_chunk_stats(
        self, document_id: UUID, *, permission_tags: list[str] | None = None,
    ) -> ChunkStats:
        """确认文档存在，再以单条聚合 SQL 查询分块数量与正文字符长度。"""
        await self.get_document(document_id, permission_tags=permission_tags)
        return await self._chunk_repo.get_chunk_stats(document_id)

    async def update_permission_tags(
        self,
        document_id: UUID,
        permission_tags: list[str],
        admin_id: UUID | None
    ) -> Document:
        """admin 修改文档可见性标签。"""
        if not admin_id:
            raise PermissionDeniedError("修改文档可见性需要管理员权限")
        doc = await self._document_repo.get_by_id(document_id)
        if doc is None:
            raise NotFoundError("文档不存在")
        if any(not tag.strip() for tag in permission_tags):
            raise BadRequestError("权限标签不能为空")
        doc.permission_tags = _normalize_tags(permission_tags)
        await self._session.commit()
        await self._session.refresh(doc)
        return doc

    async def reindex(
        self,
        document_id: UUID,
        file: UploadFile
    ) -> Document:
        """用新文件替换源问答并触发增量重建。
        
        - 只允许 READY / FAILED 状态触发，避免与正在进行的 ingest 抢资源
        - 文件 MIME 必须与原文档一致：避免「PDF 文档被 Markdown 覆盖」造成的预览 / 下载链路状态混乱
        - 新文件覆盖到 COS 的同一个 object_key，version + 1 由 worker 在 reindex
          成功后才提交，避免失败的话用户列表里看到版本号但内容没变
        """
        doc = await self._document_repo.get_by_id(document_id)
        if doc is None:
            raise NotFoundError("文档不存在")
        if doc.status not in {DocumentStatus.READY, DocumentStatus.FAILED}:
            raise ConflictError("文档正在处理中，请等待当前任务结束后再上传新版本。", code="document_processing")

        mime_type, suffix = _resolve_mime_and_suffix(file)
        if mime_type != doc.mime_type:
            raise ValidationError(
                f"新版本文件类型必须与原文档一致（当前为 {doc.mime_type}）"
            )

        content = await file.read()
        max_bytes = settings.upload_max_size_mb * 1024 * 1024
        if len(content) == 0:
            raise ValidationError("上传文件为空")
        if len(content) > max_bytes:
            raise ValidationError(f"文件超过 {settings.upload_max_size_mb} MB")

        new_hash = hashlib.sha256(content).hexdigest()
        if new_hash == doc.file_hash:
            # 内容完全一致没有重建必要，避免浪费 embedding 配额
            raise ValidationError("文件内容与现有版本一致，无需重新索引")

        if await self._document_repo.get_by_hash(new_hash) is not None:
            raise ConflictError(_REINDEX_DUPLICATE_CONTENT)

        new_object_key = await self._file_service.upload(
            content=content,
            file_hash=new_hash,
            suffix=suffix,
            mime_type=mime_type,
        )

        doc.file_hash = new_hash
        doc.size = len(content)
        doc.cos_object_key = new_object_key
        doc.cos_bucket = self._file_service.bucket
        doc.cos_region = self._file_service.region
        doc.status = DocumentStatus.PARSING
        doc.error_message = None
        if file.filename:
            doc.name = file.filename

        try:
            task = await self._task_repo.create(doc.id, IngestionTaskType.REINDEX)
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            driver_error = exc.orig.__cause__
            if getattr(driver_error, "constraint_name", None) == "ix_documents_file_hash":
                raise ConflictError(_REINDEX_DUPLICATE_CONTENT) from exc
            raise
        await self._dispatch_ingestion(doc, task)
        logger.info("document reindex scheduled: id=%s", document_id)
        return doc

    async def _dispatch_ingestion(self, document: Document, task: IngestionTask) -> None:
        worker_task = reindex_document_task if task.task_type == IngestionTaskType.REINDEX else ingest_document_task
        try:
            worker_task.delay(str(document.id), str(task.id))
        except (KombuError, RedisError, OSError) as exc:
            logger.exception("文档任务投递失败: document_id=%s | task_id=%s", document.id, task.id)
            message = "文档已保存，但后台任务队列暂不可用。请在文档列表点击「重试」。"
            # 投递结果不明确时，与 worker 的领取操作竞争同一行锁。
            current = await self._session.get(IngestionTask, task.id, populate_existing=True, with_for_update=True)
            if current is None or current.status != IngestionTaskStatus.PENDING:
                await self._session.rollback()
                await self._session.refresh(document)
                return
            await self._task_repo.mark_failed(current.id, message)
            await self._document_repo.update_status(document.id, DocumentStatus.FAILED, error_message=message)
            await self._session.commit()
            raise AppException(message, code="ingestion_queue_unavailable",
                               http_status=HTTPStatus.SERVICE_UNAVAILABLE) from exc

        await self._session.refresh(document)

    async def get_latest_task(self, document_id: UUID) -> IngestionTask | None:
        return await self._task_repo.get_latest_by_document(document_id)

    async def get_stats(
        self,
        *,
        permission_tags: list[str] | None = None
    ) -> KnowledgeBaseStats:
        """聚合 documents / chunks 总数与最新入库时间。
        
        permission_tags: admin 视角传 None 不限；普通用户传合并后的有效标签，
        三处统计 SQL 共用 `_permission_where` 保证可见性一致。
        """
        document_count = await self._document_repo.count(permission_tags=permission_tags)
        chunk_count = await self._chunk_repo.count_visible(permission_tags=permission_tags)
        last_indexed_at = await self._document_repo.get_last_indexed_at(permission_tags=permission_tags)

        return KnowledgeBaseStats(
            document_count=document_count,
            chunk_count=chunk_count,
            last_indexed_at=last_indexed_at,
        )

        
