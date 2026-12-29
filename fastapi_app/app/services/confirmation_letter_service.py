import html
import io
import os
import logging
from datetime import datetime
from typing import Dict, Any, Optional

from fastapi import HTTPException, status
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph
from reportlab.lib.utils import ImageReader
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.candidate_application import CandidateApplication
from app.services.upload_service import upload_service

logger = logging.getLogger(__name__)

TEAL_BRAND = HexColor("#1AA3B8")
BLUE_BAR = HexColor("#2B6CB0")
DARK_TEXT = HexColor("#1A202C")
BLACK = HexColor("#000000")


class ConfirmationLetterService:
    """Generates and uploads Internship Confirmation Letter PDFs for candidates."""

    @staticmethod
    def _resolve_metadata(
        candidate: CandidateApplication,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, str]:
        ov = overrides or {}
        addressed_to = (ov.get("addressed_to") or "").strip() or "The Principal / Internship Coordinator"
        college_name = (ov.get("college_name") or candidate.college_name or "").strip()
        college_address = (ov.get("college_address") or candidate.college_address or "").strip()
        mode = (ov.get("mode") or candidate.mode_of_learning or "Offline").strip()
        duration = (ov.get("duration") or candidate.course_duration or "6-8 Weeks").strip()
        domain = (
            ov.get("domain")
            or candidate.programme_domain
            or candidate.course_applied
            or "Artificial Intelligence & Data Science"
        ).strip()

        start_date_str = (ov.get("start_date") or "").strip()
        if not start_date_str:
            if candidate.course_start_date:
                start_date_str = candidate.course_start_date.strftime("%d %B %Y")
            else:
                start_date_str = datetime.utcnow().strftime("%d %B %Y")

        issue_date_str = (ov.get("issue_date") or "").strip() or datetime.utcnow().strftime("%d %B %Y")

        return {
            "candidateName": (candidate.full_name or "").strip(),
            "addressedTo": addressed_to,
            "collegeName": college_name,
            "collegeAddress": college_address,
            "mode": mode,
            "duration": duration,
            "domain": domain,
            "startDate": start_date_str,
            "issueDate": issue_date_str,
        }

    @staticmethod
    def generate_pdf_bytes(data: Dict[str, str]) -> bytes:
        """Render the Confirmation of Internship Training Program PDF (A4 Portrait)."""
        pdf_buffer = io.BytesIO()
        c = canvas.Canvas(pdf_buffer, pagesize=A4)
        width, height = A4
        margin = 20 * mm
        content_w = width - 2 * margin

        assets_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")

        # ===================== Header =====================
        logo_size = 24 * mm
        logo_path = os.path.join(assets_dir, "AgenticX-removebg-preview.png")
        try:
            logo_img = ImageReader(logo_path)
            c.drawImage(
                logo_img,
                margin,
                height - 34 * mm,
                width=logo_size,
                height=logo_size,
                mask="auto",
                preserveAspectRatio=True,
            )
        except Exception:
            pass

        header_cx = margin + logo_size + (content_w - logo_size) / 2
        c.setFillColor(TEAL_BRAND)
        c.setFont("Helvetica-Bold", 20)
        c.drawCentredString(header_cx, height - 18 * mm, "AgenticX Knowledge Solutions")

        c.setFillColor(BLACK)
        c.setFont("Helvetica", 10.5)
        c.drawCentredString(header_cx, height - 24.5 * mm, "A&S Towers, Kallumthazham, Kollam, Kerala")
        c.drawCentredString(header_cx, height - 29.5 * mm, "www.agenticx.co.in")
        c.drawCentredString(header_cx, height - 34.5 * mm, "anju.muraleedharan@agenticx.co.in , +91 94965 52094")

        # Teal horizontal divider
        rule_y = height - 40 * mm
        c.setStrokeColor(TEAL_BRAND)
        c.setLineWidth(2.2)
        c.line(margin, rule_y, width - margin, rule_y)

        # ===================== Date & Title =====================
        c.setFont("Helvetica", 10)
        c.setFillColor(BLACK)
        c.drawRightString(width - margin, rule_y - 7 * mm, f"Date: {data['issueDate']}")

        title_y = rule_y - 13 * mm
        title_text = "Confirmation of Internship Training Program"
        c.setFont("Helvetica-Bold", 12)
        c.drawCentredString(width / 2, title_y, title_text)
        title_w = c.stringWidth(title_text, "Helvetica-Bold", 12)
        c.setStrokeColor(BLACK)
        c.setLineWidth(0.9)
        c.line(width / 2 - title_w / 2, title_y - 1.5, width / 2 + title_w / 2, title_y - 1.5)

        # ===================== To Block =====================
        y = title_y - 8 * mm
        c.setFont("Helvetica-Bold", 10)
        c.drawString(margin, y, "To:")
        y -= 5 * mm

        to_lines = [html.escape(data["addressedTo"])]
        if data["collegeName"]:
            to_lines.append(html.escape(data["collegeName"]))
        if data["collegeAddress"]:
            for line in data["collegeAddress"].splitlines():
                stripped = line.strip()
                if stripped:
                    to_lines.append(html.escape(stripped))

        to_style = ParagraphStyle(
            "ToAddress",
            fontName="Helvetica",
            fontSize=10,
            leading=13.5,
            textColor=BLACK,
        )
        to_para = Paragraph("<br/>".join(to_lines), to_style)
        _, to_h = to_para.wrap(content_w - 12 * mm, 60 * mm)
        to_para.drawOn(c, margin + 12 * mm, y - to_h + 3 * mm)
        y = y - to_h - 6 * mm

        # ===================== Letter Body =====================
        body_style = ParagraphStyle(
            "LetterBody",
            fontName="Helvetica",
            fontSize=10,
            leading=14,
            textColor=DARK_TEXT,
        )

        safe_name = html.escape(data["candidateName"])
        safe_college = html.escape(data["collegeName"]) if data["collegeName"] else ""
        college_inline = f" of <b>{safe_college}</b>" if safe_college else ""
        paragraphs = [
            "Dear Sir/Madam,",
            "Greetings from <b>AgenticX Knowledge Solutions LLP</b>.<br/>"
            f"This is to formally confirm that AgenticX Knowledge Solutions LLP is willing to provide "
            f"an Internship Training Program to <b>{safe_name}</b>, student{college_inline}, "
            f"as part of their academic internship requirement.",
            "The internship program is designed to provide industry-oriented practical exposure, "
            "hands-on training, and professional guidance aligned with current market and technology trends. "
            "The program will be conducted under the supervision of experienced industry professionals and "
            "will include structured learning modules, practical assignments, and project-based learning.",
            f"<b>Internship Details (Tentative):</b><br/>"
            f"Organization: AgenticX Knowledge Solutions LLP<br/>"
            f"Mode: {html.escape(data['mode'])}<br/>"
            f"Duration: {html.escape(data['duration'])}<br/>"
            f"Domain(s): {html.escape(data['domain'])}<br/>"
            f"Start Date: {html.escape(data['startDate'])}",
            "Upon successful completion of the internship, students will be provided with an "
            "Internship Completion Certificate and performance-based evaluation, as applicable.<br/>"
            "We assure you that the internship will be conducted in a professional, ethical, and "
            "academic-friendly manner, in compliance with institutional guidelines.<br/>"
            "We request you to kindly grant approval for the same. Should you require any "
            "additional information or clarification, please feel free to contact us.<br/>"
            "Thank you for your support and cooperation.",
        ]

        for text in paragraphs:
            p = Paragraph(text, body_style)
            _, ph = p.wrap(content_w, 120 * mm)
            p.drawOn(c, margin, y - ph)
            y -= ph + 4.5 * mm

        # ===================== Signature =====================
        sig_x = width - margin - 48 * mm
        sig_base_y = max(y - 6 * mm, 34 * mm)
        c.setFont("Helvetica", 10)
        c.setFillColor(BLACK)
        c.drawCentredString(sig_x + 22 * mm, sig_base_y + 16 * mm, "Sincerely,")

        sig_path = os.path.join(assets_dir, "signature.png")
        try:
            sig_img = ImageReader(sig_path)
            c.drawImage(
                sig_img,
                sig_x + 4 * mm,
                sig_base_y + 3 * mm,
                width=36 * mm,
                height=12 * mm,
                mask="auto",
                preserveAspectRatio=True,
            )
        except Exception:
            pass

        c.setFont("Helvetica", 10)
        c.drawCentredString(sig_x + 22 * mm, sig_base_y - 1 * mm, "Anju Muraleedharan")
        c.drawCentredString(sig_x + 22 * mm, sig_base_y - 5.5 * mm, "Managing Partner")

        # ===================== Footer =====================
        c.setFillColor(BLUE_BAR)
        c.rect(margin, 17 * mm, content_w, 2.2 * mm, fill=1, stroke=0)

        c.setFillColor(BLACK)
        c.setFont("Helvetica-Oblique", 9)
        c.drawString(margin, 11.5 * mm, "AgenticX Knowledge Solutions LLP")
        c.setFont("Helvetica", 9)
        c.drawRightString(width - margin, 11.5 * mm, "1")

        c.showPage()
        c.save()
        pdf_buffer.seek(0)
        return pdf_buffer.getvalue()

    @classmethod
    async def generate_and_save(
        cls,
        db: AsyncSession,
        candidate: CandidateApplication,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Generate confirmation letter PDF, upload to Supabase, and persist URL."""
        ov = overrides or {}
        if ov.get("college_name") is not None and ov["college_name"].strip():
            candidate.college_name = ov["college_name"].strip()
        if ov.get("college_address") is not None and ov["college_address"].strip():
            candidate.college_address = ov["college_address"].strip()

        data = cls._resolve_metadata(candidate, ov)
        pdf_bytes = cls.generate_pdf_bytes(data)

        try:
            public_url = await upload_service.upload_file(
                file_content=pdf_bytes,
                folder="confirmation-letters",
                original_filename=f"confirmation_{candidate.application_number or candidate.id}.pdf",
                mime_type="application/pdf",
            )
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to upload confirmation letter: {str(e)}",
            )

        candidate.confirmation_letter_url = public_url
        candidate.updated_at = datetime.utcnow()
        return public_url


confirmation_letter_service = ConfirmationLetterService()
