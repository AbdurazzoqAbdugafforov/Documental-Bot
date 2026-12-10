"""Professional Document Generator: CV, Cover Letter, Business Letter, Application, Invoice, Report, Meeting Summary, Proposal."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from docx import Document as DocxDocument
from docx.shared import Inches, Pt, RGBColor

from app.core.exceptions import ValidationError
from app.core.security import validate_file
from app.services.ai.manager import AIService, get_ai_service
from app.services.converter.service import ConverterService
from app.utils.files import strip_markdown_bold

DOCUMENT_TYPES: dict[str, dict[str, str]] = {
    "cv": {
        "title": "Professional CV / Resume",
        "guidance": (
            "Structure with: Full Name & Contact Header, Professional Summary, Core Skills, "
            "Work Experience (with quantified impact bullets), Education, Languages & Certifications."
        ),
    },
    "cover_letter": {
        "title": "Cover Letter",
        "guidance": (
            "Structure with: Sender & Recipient Header, Date, Professional Salutation, "
            "Compelling Opening, Relevant Achievements Body, Cultural Fit & Closing Call-to-Action, Sign-off."
        ),
    },
    "business_letter": {
        "title": "Formal Business Letter",
        "guidance": (
            "Structure with: Company/Sender Header, Date, Recipient Details, Subject Line, "
            "Formal Salutation, Clear Structured Body Paragraphs, Action Items/Next Steps, Formal Closing."
        ),
    },
    "application": {
        "title": "Formal Application",
        "guidance": (
            "Structure with: Addressed To Header, Applicant Details, Title (APPLICATION), "
            "Clear Statement of Request, Supporting Justification/Dates, Attachments List, Date & Signature block."
        ),
    },
    "invoice": {
        "title": "Commercial Invoice",
        "guidance": (
            "Structure with: INVOICE Header & Number, Issue & Due Dates, Seller & Buyer Details, "
            "Itemized Table (using Markdown table syntax | Item | Qty | Unit Price | Total |), "
            "Subtotal, Tax, Grand Total, Payment Instructions & Notes."
        ),
    },
    "report": {
        "title": "Professional Report",
        "guidance": (
            "Structure with: Title, Executive Summary, Background & Objectives, Key Findings & Analysis, "
            "Data/Metrics Summary, Actionable Recommendations, Conclusion."
        ),
    },
    "meeting_summary": {
        "title": "Meeting Summary / Minutes",
        "guidance": (
            "Structure with: Meeting Title, Date & Participants, Agenda Overview, Key Discussion Points, "
            "Decisions Made, Action Items Table (| Action | Owner | Deadline |), Next Meeting Date."
        ),
    },
    "proposal": {
        "title": "Project Proposal",
        "guidance": (
            "Structure with: Project Title, Executive Summary, Problem Statement, Proposed Solution & Scope, "
            "Deliverables & Timeline, Budget / Investment Overview, Expected Outcomes & Next Steps."
        ),
    },
}


@dataclass(slots=True)
class GeneratedDocumentResult:
    """Outputs produced by DocumentGeneratorService."""

    docx_path: Optional[Path]
    pdf_path: Optional[Path]
    markdown_content: str
    provider: str
    tokens_used: int


class DocumentGeneratorService:
    """Generates styled DOCX and PDF professional documents using AI."""

    def __init__(self, ai_service: Optional[AIService] = None) -> None:
        self.ai_service = ai_service or get_ai_service()
        self.converter = ConverterService()

    async def generate(
        self,
        doc_type: str,
        user_details: str,
        output_dir: Path,
        output_format: str = "both",  # "docx" | "pdf" | "both"
        lang: str = "en",
    ) -> GeneratedDocumentResult:
        if doc_type not in DOCUMENT_TYPES:
            raise ValidationError(f"Unsupported document type: {doc_type}")
        if not user_details or not user_details.strip():
            raise ValidationError("Please provide details for the document.")

        spec = DOCUMENT_TYPES[doc_type]
        lang_name = {"uz": "Uzbek", "ru": "Russian", "en": "English"}.get(lang, "English")

        system_prompt = (
            f"You are DocuAI, an executive document writer creating a {spec['title']}. "
            f"{spec['guidance']} "
            "Format the output cleanly using Markdown headings (# Title, ## Section, ### Subsection), "
            "bullet points (- item), and Markdown tables where appropriate. "
            "Write in the language requested by the user, or default to "
            f"{lang_name} if not specified. Do NOT wrap the whole output in code fences."
        )
        prompt = f"Create a complete, ready-to-use {spec['title']} based on these details:\n\n{user_details.strip()}"

        ai_resp = await self.ai_service.generate(
            prompt=prompt,
            system_prompt=system_prompt,
            temperature=0.35,
            max_tokens=2800,
        )

        output_dir.mkdir(parents=True, exist_ok=True)
        base_name = f"DocuAI_{doc_type}"
        docx_path = output_dir / f"{base_name}.docx"
        self._render_markdown_to_docx(ai_resp.content, docx_path, fallback_title=spec["title"])

        final_docx: Optional[Path] = docx_path if output_format in ("docx", "both") else None
        final_pdf: Optional[Path] = None

        if output_format in ("pdf", "both"):
            pdf_path = output_dir / f"{base_name}.pdf"
            self.converter.docx_to_pdf(docx_path, pdf_path)
            final_pdf = pdf_path

        if output_format == "pdf":
            docx_path.unlink(missing_ok=True)

        return GeneratedDocumentResult(
            docx_path=final_docx,
            pdf_path=final_pdf,
            markdown_content=ai_resp.content,
            provider=ai_resp.provider,
            tokens_used=ai_resp.tokens_used,
        )

    @staticmethod
    def _render_markdown_to_docx(markdown_text: str, output_path: Path, fallback_title: str) -> Path:
        """Convert structured Markdown text into a professionally styled DOCX file."""
        doc = DocxDocument()

        # Page margins
        for section in doc.sections:
            section.top_margin = Inches(0.85)
            section.bottom_margin = Inches(0.85)
            section.left_margin = Inches(0.9)
            section.right_margin = Inches(0.9)

        normal_style = doc.styles["Normal"]
        normal_style.font.name = "Calibri"
        normal_style.font.size = Pt(11)
        normal_style.font.color.rgb = RGBColor(0x22, 0x22, 0x22)

        lines = markdown_text.splitlines()
        idx = 0
        has_title = False

        while idx < len(lines):
            raw = lines[idx].strip()
            if not raw or raw in ("---", "***"):
                idx += 1
                continue

            # Markdown table block
            if raw.startswith("|") and "|" in raw[1:]:
                table_lines = []
                while idx < len(lines) and lines[idx].strip().startswith("|"):
                    row_str = lines[idx].strip().strip("|")
                    cells = [strip_markdown_bold(c.strip()) for c in row_str.split("|")]
                    # Skip separator row (|---|---|)
                    if not all(set(c.replace(" ", "")) <= {"-", ":"} for c in cells):
                        table_lines.append(cells)
                    idx += 1
                if table_lines:
                    cols = max(len(r) for r in table_lines)
                    tbl = doc.add_table(rows=len(table_lines), cols=cols)
                    tbl.style = "Table Grid"
                    for r_i, r_vals in enumerate(table_lines):
                        for c_i in range(cols):
                            val = r_vals[c_i] if c_i < len(r_vals) else ""
                            cell = tbl.cell(r_i, c_i)
                            cell.text = val
                            if r_i == 0:
                                for run in cell.paragraphs[0].runs:
                                    run.bold = True
                    doc.add_paragraph("")
                continue

            if raw.startswith("# "):
                h = doc.add_heading(strip_markdown_bold(raw[2:].strip()), level=0)
                for run in h.runs:
                    run.font.color.rgb = RGBColor(0x1B, 0x3A, 0x5C)
                has_title = True
            elif raw.startswith("## "):
                h = doc.add_heading(strip_markdown_bold(raw[3:].strip()), level=1)
                for run in h.runs:
                    run.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)
            elif raw.startswith("### "):
                doc.add_heading(strip_markdown_bold(raw[4:].strip()), level=2)
            elif raw.startswith(("- ", "* ", "• ")):
                doc.add_paragraph(strip_markdown_bold(raw[2:].strip()), style="List Bullet")
            else:
                p = doc.add_paragraph()
                # Preserve inline **bold** segments
                segments = raw.split("**")
                for seg_i, seg in enumerate(segments):
                    if not seg:
                        continue
                    run = p.add_run(seg)
                    if seg_i % 2 == 1:
                        run.bold = True
            idx += 1

        if not has_title and not doc.paragraphs:
            doc.add_heading(fallback_title, level=0)

        doc.save(str(output_path))
        validate_file(output_path, allowed_extensions={".docx"})
        return output_path
