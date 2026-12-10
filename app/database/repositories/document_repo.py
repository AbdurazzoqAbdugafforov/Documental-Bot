"""Document and ProcessingJob repository with strict ownership checks."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Optional, Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import SecurityError
from app.database.base import utcnow
from app.database.models.document import Document, ProcessingJob


class DocumentRepository:
    """Data access for user documents and background jobs."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_document(
        self,
        user_id: uuid.UUID,
        original_filename: str,
        stored_filename: str,
        file_path: str,
        mime_type: str,
        file_extension: str,
        file_size_bytes: int,
        sha256_hash: Optional[str] = None,
        page_count: Optional[int] = None,
        source_type: str = "upload",
    ) -> Document:
        doc = Document(
            user_id=user_id,
            original_filename=original_filename,
            stored_filename=stored_filename,
            file_path=file_path,
            mime_type=mime_type,
            file_extension=file_extension.lower(),
            file_size_bytes=file_size_bytes,
            sha256_hash=sha256_hash,
            page_count=page_count,
            source_type=source_type,
        )
        self.session.add(doc)
        await self.session.flush()
        return doc

    async def list_user_documents(
        self, user_id: uuid.UUID, limit: int = 20, offset: int = 0
    ) -> Sequence[Document]:
        res = await self.session.execute(
            select(Document)
            .where(Document.user_id == user_id, Document.is_deleted.is_(False))
            .order_by(Document.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return res.scalars().all()

    async def get_owned_document(
        self, document_id: uuid.UUID, user_id: uuid.UUID
    ) -> Optional[Document]:
        """Fetch document only if it belongs to `user_id`."""
        res = await self.session.execute(
            select(Document).where(
                Document.id == document_id,
                Document.is_deleted.is_(False),
            )
        )
        doc = res.scalar_one_or_none()
        if doc is None:
            return None
        if doc.user_id != user_id:
            raise SecurityError("You do not have permission to access this file.")
        return doc

    async def delete_owned_document(self, document_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        doc = await self.get_owned_document(document_id, user_id)
        if doc is None:
            return False
        doc.is_deleted = True
        try:
            Path(doc.file_path).unlink(missing_ok=True)
        except OSError:
            pass
        await self.session.flush()
        return True

    async def count_user_documents(self, user_id: uuid.UUID) -> int:
        res = await self.session.execute(
            select(func.count(Document.id)).where(
                Document.user_id == user_id, Document.is_deleted.is_(False)
            )
        )
        return int(res.scalar_one())

    async def count_total_documents(self) -> int:
        res = await self.session.execute(select(func.count(Document.id)))
        return int(res.scalar_one())

    async def create_job(
        self,
        user_id: uuid.UUID,
        job_type: str,
        input_document_id: Optional[uuid.UUID] = None,
        parameters: Optional[dict[str, Any]] = None,
        celery_task_id: Optional[str] = None,
    ) -> ProcessingJob:
        job = ProcessingJob(
            user_id=user_id,
            input_document_id=input_document_id,
            job_type=job_type,
            status="processing",
            celery_task_id=celery_task_id,
            parameters=parameters,
            started_at=utcnow(),
        )
        self.session.add(job)
        await self.session.flush()
        return job

    async def complete_job(
        self,
        job: ProcessingJob,
        output_document_id: Optional[uuid.UUID] = None,
        result_metadata: Optional[dict[str, Any]] = None,
    ) -> ProcessingJob:
        job.status = "completed"
        job.output_document_id = output_document_id
        job.result_metadata = result_metadata
        job.completed_at = utcnow()
        await self.session.flush()
        return job

    async def fail_job(self, job: ProcessingJob, error_message: str) -> ProcessingJob:
        job.status = "failed"
        job.error_message = error_message[:2000]
        job.completed_at = utcnow()
        await self.session.flush()
        return job
