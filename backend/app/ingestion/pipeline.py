"""下载、解析、切分、向量化和分块入库的异步流水线。"""

import asyncio
from collections.abc import Awaitable
from hashlib import sha256
from uuid import UUID

from langchain_core.documents import Document as LangChainDocument

from app.core.config import settings
from app.core.exceptions import NotFoundError, UnprocessableEntityError
from app.core.logging import get_logger
from app.core.public_errors import public_error
from app.db.models import Document, DocumentChunk, DocumentStatus, IngestionTask, IngestionTaskStatus
from app.db.repositories.chunk_repo import ChunkRepository
from app.db.repositories.document_repo import DocumentRepository
from app.db.session import AsyncSessionLocal, engine
from app.ingestion import embedder, parser, splitter
from app.storage.file_service import get_file_service
from app.db.repositories.ingestion_task_repo import IngestionTaskRepository


logger = get_logger(__name__)


async def _claim_task(document_id: UUID, task_id: UUID) -> bool:
    async with AsyncSessionLocal() as session:
        claimed = await IngestionTaskRepository(session).claim_pending(task_id, document_id)
        await session.commit()
        return claimed


async def _mark_task_failed(task_id: UUID, error_message: str) -> None:
    async with AsyncSessionLocal() as session:
        repo = IngestionTaskRepository(session)
        await repo.mark_failed(task_id, error_message)
        await session.commit()


async def _fail_document_task(
    document_id: UUID, task_id: UUID, stage: str, exc: Exception
) -> None:
    logger.exception("文档任务失败: document_id=%s | task_id=%s | stage=%s", document_id, task_id, stage)
    error = public_error(exc, code="document_processing_failed", message="请稍后重试，持续失败请联系管理员。")
    message = f"{stage}失败。{error.message}"[:500]
    async with AsyncSessionLocal() as session:
        await DocumentRepository(session).update_status(document_id, DocumentStatus.FAILED, error_message=message)
        await IngestionTaskRepository(session).mark_failed(task_id, message)
        await session.commit()


async def _mark_task_success(task_id: UUID) -> None:
    async with AsyncSessionLocal() as session:
        repo = IngestionTaskRepository(session)
        await repo.mark_success(task_id)
        await session.commit()


def _make_chunk(
    document_id: UUID, chunk: LangChainDocument, embedding: list[float]
) -> DocumentChunk:
    return DocumentChunk(
        document_id=document_id,
        content=chunk.page_content,
        embedding=embedding,
        page_no=chunk.metadata.get("page_no"),
        section_path=chunk.metadata.get("section_path"),
        chunk_index=chunk.metadata["chunk_index"],
        extra_metadata=chunk.metadata,
    )


def _chunk_hash(content: str) -> str:
    return sha256(content.encode("utf-8")).hexdigest()


async def _run_worker_pipeline(pipeline: Awaitable[None]) -> None:
    try:
        await pipeline
    finally:
        # asyncio.run 每次创建新循环，连接池不能跨循环复用。
        await engine.dispose()


def run_ingest_sync(document_id: UUID, task_id: UUID) -> None:
    asyncio.run(_run_worker_pipeline(_run_ingest(document_id, task_id)))


def run_reindex_sync(document_id: UUID, task_id: UUID) -> None:
    asyncio.run(_run_worker_pipeline(_run_reindex(document_id, task_id)))


async def update_status(
    document_id: UUID,
    status: DocumentStatus,
    *,
    error_message: str | None = None,
) -> Document:
    """用独立会话和事务提交状态，让其他请求可以轮询已提交进度。"""
    async with AsyncSessionLocal() as session:
        async with session.begin():
            document = await DocumentRepository(session).update_status(
                document_id, status, error_message=error_message
            )
            if document is None:
                raise NotFoundError("文档不存在")
        return document


async def ingest_document(document_id: UUID) -> None:
    """处理已提交到数据库且已上传 COS 的文档。

    调用方应先提交文档记录，再调度本函数；同一文档不得并发入库。
    每个阶段独立提交状态，耗时处理不持有数据库事务。
    失败时记录 FAILED 并继续抛出原始异常，供任务调用方处理。
    """
    document = await update_status(document_id, DocumentStatus.UPLOADING)
    try:
        content = await get_file_service().download(document.cos_object_key)

        await update_status(document_id, DocumentStatus.PARSING)
        documents = await parser.parse(document.name, content)

        await update_status(document_id, DocumentStatus.SPLITTING)
        chunks = await asyncio.to_thread(splitter.split_documents, documents)
        if not chunks:
            raise ValueError("文档切分结果为空")

        await update_status(document_id, DocumentStatus.EMBEDDING)
        vectors = await embedder.get_embeddings().aembed_documents(
            [chunk.page_content for chunk in chunks]
        )
        if len(vectors) != len(chunks):
            raise ValueError("向量数量与文档分块数量不一致")
        if any(len(vector) != settings.embedding_dim for vector in vectors):
            raise ValueError("向量维度与配置不一致")

        await update_status(document_id, DocumentStatus.INDEXING)
        records = [
            DocumentChunk(
                document_id=document_id,
                content=chunk.page_content,
                embedding=vector,
                chunk_index=index,
                page_no=chunk.metadata.get("page_no"),
                section_path=chunk.metadata.get("section_path"),
                extra_metadata=dict(chunk.metadata),
            )
            for index, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True))
        ]
        async with AsyncSessionLocal() as session:
            async with session.begin():
                repository = ChunkRepository(session)
                await repository.delete_chunks(document_id)
                await repository.add_chunks(records)

        await update_status(document_id, DocumentStatus.READY)
    except Exception as exc:
        logger.exception("文档入库失败: document_id=%s", document_id)
        try:
            await update_status(
                document_id, DocumentStatus.FAILED, error_message=public_error(
                    exc, code="document_processing_failed", message="文档入库失败，请查看服务日志。"
                ).message
            )
        except Exception:
            logger.exception("记录文档失败状态失败: document_id=%s", document_id)
        raise


async def _embed_with_progress(
    texts: list[str], task_id: UUID
) -> list[list[float]]:
    """按 EMBEDDING_BATCH_SIZE 分批 embedding，逐批写入任务进度。
    
    LangChain `OpenAIEmbeddings.aembed_documents` 内部也会分批，但回调粒度藏在
    SDK 里；这里手动分批时为了让 `progress_done` 跟着每个批次走，前端轮询有连续反馈。
    """
    from app.core.config import settings

    if not texts:
        return []
    embeddings_client = embedder.get_embeddings()
    batch_size = max(1, settings.embedding_batch_size)
    results: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start : start + batch_size]
        try:
            vectors = await embeddings_client.aembed_documents(batch)
            if len(vectors) != len(batch):
                raise UnprocessableEntityError("向量服务返回数量与分块数量不一致。")
            if any(len(vector) != settings.embedding_dim for vector in vectors):
                raise UnprocessableEntityError("向量维度与知识库配置不一致，请联系管理员检查向量模型。")
        except Exception as exc:
            error = public_error(exc, code="embedding_failed", message="向量服务调用失败，请稍后重试。")
            if error is exc:
                raise
            raise error from exc
        results.extend(vectors)
        await _increment_task_progress(task_id, len(batch))
    return results


async def _run_ingest(document_id: UUID, task_id: UUID) -> None:
    """首次入库：全量解析 -> 切分 -> embedding -> 写库。"""
    if not await _claim_task(document_id, task_id):
        return

    stage = "读取文档记录"
    try:
        async with AsyncSessionLocal() as session:
            document = await DocumentRepository(session).get_by_id(document_id)
            if document is None:
                logger.warning("document not found, skip ingest: %s", document_id)
                await _mark_task_failed(task_id, "文档不存在")
                return
            object_key = document.cos_object_key
            filename = document.name

        await update_status(document_id, DocumentStatus.PARSING)
        stage = "下载原文件"
        content = await get_file_service().download(object_key)
        stage = "解析文档"
        parsed = await parser.parse(filename, content)

        await update_status(document_id, DocumentStatus.INDEXING)
        stage = "切分文档"
        chunks = splitter.split_documents(parsed)
        if not chunks:
            raise UnprocessableEntityError("未提取到可索引的文本，请检查文档内容。")

        stage = "向量化分块"
        await _set_task_total(task_id, len(chunks))
        embeddings = await _embed_with_progress(
            [c.page_content for c in chunks], task_id
        )

        stage = "写入文档索引"
        async with AsyncSessionLocal() as session:
            chunk_repo = ChunkRepository(session)
            await chunk_repo.add_chunks(
                [_make_chunk(document_id, c, vec) for c, vec in zip(chunks, embeddings, strict=True)]
            )
            await session.commit()

        await update_status(document_id, DocumentStatus.READY, error_message=None)
        await _mark_task_success(task_id)
        logger.info("ingest done: document_id=%s chunk=%d", document_id, len(chunks))

    except Exception as exc:
        await _fail_document_task(document_id, task_id, stage, exc)


async def _run_reindex(document_id: UUID, task_id: UUID) -> None:
    """增量重建：按 chunk_hash 对齐，仅对变化部分重新 embedding。
    
    与 _run_ingest 的区别：
    - 命中的 chunk 不重新计算 embedding，仅更新 chunk_index / metadata
    - 新增 chunk 才走 embedding，progress_total 也只统计新增数量
    - 全删全插作为 hash 冲突场景的兜底
    """
    logger.info("reindex start: document_id=%s task_id=%s", document_id, task_id)

    if not await _claim_task(document_id, task_id):
        return

    stage = "读取文档记录"
    try:
        async with AsyncSessionLocal() as session:
            document = await DocumentRepository(session).get_by_id(document_id)
            if document is None:
                logger.warning("document not found, skip reindex: %s", document_id)
                await _mark_task_failed(task_id, "文档不存在")
                return
            object_key = document.cos_object_key
            filename = document.name

        await update_status(document_id, DocumentStatus.PARSING)
        stage = "下载原文件"
        content = await get_file_service().download(object_key)
        stage = "解析文档"
        parsed = await parser.parse(filename, content)

        await update_status(document_id, DocumentStatus.INDEXING)
        stage = "切分文档"
        new_chunks = splitter.split_documents(parsed)
        if not new_chunks:
            raise UnprocessableEntityError("未提取到可索引的文本，请检查文档内容。")

        stage = "重建文档索引"
        # 拉旧 chunks 做 hash 对齐
        async with AsyncSessionLocal() as session:
            old_chunks = await ChunkRepository(session).list_all_by_document(
                document_id
            )

        old_by_hash = {_chunk_hash(chunk.content): chunk for chunk in old_chunks}
        new_hashes = [_chunk_hash(chunk.page_content) for chunk in new_chunks]
        if len(old_by_hash) != len(old_chunks) or len(set(new_hashes)) != len(new_hashes):
            # 同文档内 chunk_hash 重复（多见于极短文档或重复段落），
            # 增量对齐逻辑会歧义；退化为「全删全插」是最稳的兜底
            logger.warning(
                "reindex fallback to full rebuild due to duplicate chunk_hash: %s",
                document_id,
            )
            await _run_full_rebuild(document_id, task_id, new_chunks)
        else:
            await _run_incremental(document_id, task_id, old_by_hash, dict(zip(new_hashes, new_chunks, strict=True)))

        # 内容已成功重建：版本号 + 1
        async with AsyncSessionLocal() as session:
            doc_repo = DocumentRepository(session)
            doc = await doc_repo.get_by_id(document_id)
            if doc is not None:
                doc.verson += 1
            await session.commit()

        await update_status(document_id, DocumentStatus.READY, error_message=None)
        await _mark_task_success(task_id)

    except Exception as exc:
        await _fail_document_task(document_id, task_id, stage, exc)


async def _run_incremental(
    document_id: UUID,
    task_id: UUID,
    old_by_hash: dict[str, DocumentChunk],
    new_by_hash: dict[str, LangChainDocument],
) -> None:
    """按 chunk_hash 对齐增删改。
    
    分类规则：
    - old 中存在但 new 已经没有的 hash -> DELETE
    - new 中已经存在于 old 的 hash -> 只更新 chunk_index / metadata，不重新 embedding
    - new 中不存在于 old 的 hash -> INSERT，需要 embedding
    """
    to_delete_ids = [
        chunk.id for chunk_hash, chunk in old_by_hash.items() if chunk_hash not in new_by_hash
    ]
    to_insert: list[LangChainDocument] = []
    to_update: list[tuple[DocumentChunk, LangChainDocument]] = []
    for chunk_hash, nc in new_by_hash.items():
        existing = old_by_hash.get(chunk_hash)
        if existing is None:
            to_insert.append(nc)
        else:
            to_update.append((existing, nc))

    await _set_task_total(task_id, len(to_insert))
    new_embedding = await _embed_with_progress(
        [c.page_content for c in to_insert], task_id
    )

    async with AsyncSessionLocal() as session:
        chunk_repo = ChunkRepository(session)
        await chunk_repo.delete_by_ids(to_delete_ids)

        # 更新命中 chunk 的位置 / 段落元数据：内容（即 hash）未变所以不动 embedding
        for old, nc in to_update:
            session.add(old)
            old.chunk_index = nc.metadata["chunk_index"]
            old.page_no = nc.metadata.get("page_no")
            old.section_path = nc.metadata.get("section_path")
            old.extra_metadata = nc.metadata

        await chunk_repo.add_chunks(
            [
                _make_chunk(document_id, c, vec)
                for c, vec in zip(to_insert, new_embedding, strict=True)
            ]
        )
        await session.commit()


async def _run_full_rebuild(
    document_id: UUID,
    task_id: UUID,
    new_chunks: list[LangChainDocument]
) -> None:
    """hash 冲突场景的兜底：清空旧的 chunks，全量 embedding 后写入。"""
    await _set_task_total(task_id, len(new_chunks))
    embeddings = await _embed_with_progress(
        [c.page_content for c in new_chunks], task_id
    )

    async with AsyncSessionLocal() as session:
        chunk_repo = ChunkRepository(session)
        await chunk_repo.delete_chunks(document_id)
        await chunk_repo.add_chunks(
            [
                _make_chunk(document_id, c, vec)
                for c, vec in zip(new_chunks, embeddings, strict=True)
            ]
        )
        await session.commit()


async def _set_task_total(task_id: UUID, total: int) -> None:
    async with AsyncSessionLocal() as session:
        repo = IngestionTaskRepository(session)
        await repo.set_progress_total(task_id, total)
        await session.commit()


async def _increment_task_progress(task_id: UUID, delta: int) -> None:
   async with AsyncSessionLocal() as session:
        repo = IngestionTaskRepository(session)
        await repo.increment_progress(task_id, delta)
        await session.commit() 

