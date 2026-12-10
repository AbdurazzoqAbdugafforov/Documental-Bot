"""Unit tests for AI failover, RAG retrieval, PDF assistant, Translator, and Document Generator."""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document as DocxDocument

from app.core.exceptions import AIUnavailableError
from app.services.ai.manager import AIService
from app.services.ai.rag import DocumentRAG, chunk_pages
from app.services.converter.service import ConverterService
from app.services.generator.service import DocumentGeneratorService
from app.services.pdf.service import PDFService
from app.services.translator.service import TranslatorService
from tests.conftest import FakeAIProvider


@pytest.mark.asyncio
async def test_ai_provider_failover_and_unavailable():
    failing = FakeAIProvider(should_fail=True)
    backup = FakeAIProvider(reply_text="Backup answer")
    svc = AIService(providers=[failing, backup])

    resp = await svc.generate("Hello")
    assert resp.content == "Backup answer"
    assert resp.provider == "fake_ai"

    only_failing = AIService(providers=[FakeAIProvider(should_fail=True)])
    with pytest.raises(AIUnavailableError):
        await only_failing.generate("Hello")


@pytest.mark.asyncio
async def test_rag_bm25_retrieval_and_grounded_qa(fake_ai_service: AIService):
    pages = [
        (1, "Contract #42 signed on 2026-03-15 between Acme Corp and Tashkent Tech for $120,000."),
        (2, "Payment schedule: 50% upfront and 50% upon delivery of the AI platform."),
    ]
    chunks = chunk_pages(pages, source_name="contract.pdf", chunk_size=200, overlap=30)
    rag = DocumentRAG(chunks=chunks, ai_service=fake_ai_service)
    await rag.build_index()

    hits = await rag.retrieve("When was Contract #42 signed?", top_k=1)
    assert len(hits) == 1
    assert "2026-03-15" in hits[0].text

    ans = await rag.answer_question("What is the contract value?", response_language="uz")
    assert ans.content


@pytest.mark.asyncio
async def test_pdf_assistant_summarize_entities_multidoc(tmp_path: Path, fake_ai_service: AIService):
    conv = ConverterService()
    d1 = DocxDocument()
    d1.add_paragraph("Project Alpha launched on 2026-05-01 by Aziz Karimov with budget $25,000.")
    d1_path = tmp_path / "doc1.docx"
    d1.save(str(d1_path))
    pdf1 = conv.docx_to_pdf(d1_path, tmp_path / "doc1.pdf")

    d2 = DocxDocument()
    d2.add_paragraph("Project Beta launched on 2026-06-10 by Elena Ivanova with budget $40,000.")
    d2_path = tmp_path / "doc2.docx"
    d2.save(str(d2_path))
    pdf2 = conv.docx_to_pdf(d2_path, tmp_path / "doc2.pdf")

    pdf_svc = PDFService(ai_service=fake_ai_service)
    s_resp = await pdf_svc.summarize(pdf1, length="short", lang="en")
    assert s_resp.content

    e_resp = await pdf_svc.extract_entities(pdf1, lang="ru")
    assert e_resp.content

    m_resp = await pdf_svc.analyze_multiple_documents([pdf1, pdf2], lang="uz")
    assert m_resp.content


@pytest.mark.asyncio
async def test_translator_docx_structure_preserved(tmp_path: Path, fake_ai_service: AIService):
    doc = DocxDocument()
    doc.add_heading("Annual Report", level=1)
    doc.add_paragraph("Sales grew by 35% this year.")
    tbl = doc.add_table(rows=1, cols=2)
    tbl.cell(0, 0).text = "Region"
    tbl.cell(0, 1).text = "Uzbekistan"
    in_docx = tmp_path / "report.docx"
    doc.save(str(in_docx))

    trans = TranslatorService(ai_service=fake_ai_service)
    out_path, provider, tokens = await trans.translate_document(
        in_docx, target_language="uz", output_dir=tmp_path / "out"
    )
    assert out_path.exists()
    assert provider == "fake_ai"
    assert tokens > 0

    translated_doc = DocxDocument(str(out_path))
    assert "[TR]" in translated_doc.paragraphs[0].text
    assert len(translated_doc.tables) == 1


@pytest.mark.asyncio
async def test_document_generator_outputs_docx_and_pdf(tmp_path: Path, fake_ai_service: AIService):
    gen = DocumentGeneratorService(ai_service=fake_ai_service)
    res = await gen.generate(
        doc_type="invoice",
        user_details="Invoice #101 for Consulting Services, $400, Client: Tech LLC",
        output_dir=tmp_path / "gen",
        output_format="both",
        lang="en",
    )
    assert res.docx_path is not None and res.docx_path.exists()
    assert res.pdf_path is not None and res.pdf_path.exists()
