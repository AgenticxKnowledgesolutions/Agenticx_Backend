import io
from datetime import datetime
from typing import List
import httpx
from fastapi import APIRouter, Depends, status, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_

from app.core.database import get_db
from app.core.limiter import limiter
from app.deps import require_admin
from app.models.user import User
from app.models.candidate_application import CandidateApplication
from app.schemas.certificate import (
    CertificateFetchRequest,
    CertificateFetchResponse,
    CertificateVerifyResponse,
)
from app.core.security import verify_certificate_token

router = APIRouter(prefix="/certificates", tags=["certificates"])


async def _query_valid_certificates_by_email_dob(
    db: AsyncSession,
    payload: CertificateFetchRequest,
    include_confirmation_letters: bool = False,
) -> List[CandidateApplication]:
    """Find all valid, non-deleted certificates (and optionally confirmation letters) matching email and DOB."""
    email = payload.email.strip().lower()
    try:
        dob = datetime.strptime(payload.dob, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid date of birth format. Must be YYYY-MM-DD.",
        )

    doc_filter = (
        or_(
            CandidateApplication.certificate_status == "valid",
            CandidateApplication.confirmation_letter_url.isnot(None),
        )
        if include_confirmation_letters
        else (CandidateApplication.certificate_status == "valid")
    )

    stmt = (
        select(CandidateApplication)
        .where(
            func.date(CandidateApplication.date_of_birth) == dob,
            func.lower(CandidateApplication.email) == email,
            doc_filter,
            CandidateApplication.is_deleted == False,
        )
        .order_by(
            CandidateApplication.completed_at.desc().nullslast(),
            CandidateApplication.created_at.desc(),
        )
    )
    res = await db.execute(stmt)
    return list(res.scalars().all())


def _to_certificate_fetch_response(
    matched_candidate: CandidateApplication,
    course_override: str | None = None,
    url_override: str | None = None,
) -> CertificateFetchResponse:
    """Map a CandidateApplication row to CertificateFetchResponse."""
    date_str = (
        matched_candidate.completed_at.strftime("%B %d, %Y")
        if matched_candidate.completed_at
        else ""
    )
    return CertificateFetchResponse(
        name=matched_candidate.full_name,
        course=course_override or matched_candidate.course_applied or "Professional Certification Program",
        completion_date=date_str,
        certificate_url=url_override if url_override is not None else (matched_candidate.certificate_url or ""),
        certificate_id=matched_candidate.application_number or matched_candidate.certificate_id or "",
    )


@router.post("/fetch", response_model=CertificateFetchResponse)
@limiter.limit("10/minute")
async def fetch_certificate(
    request: Request,
    payload: CertificateFetchRequest,
    db: AsyncSession = Depends(get_db),
):
    """Public endpoint to fetch a generated certificate using candidate email and date of birth.

    Rate-limited to prevent brute forcing.
    """
    matches = await _query_valid_certificates_by_email_dob(db, payload, include_confirmation_letters=False)
    if not matches:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No candidate matches the provided email and date of birth.",
        )
    return _to_certificate_fetch_response(matches[0])


@router.post("/fetch-all", response_model=List[CertificateFetchResponse])
@limiter.limit("10/minute")
async def fetch_all_certificates(
    request: Request,
    payload: CertificateFetchRequest,
    db: AsyncSession = Depends(get_db),
):
    """Public endpoint to fetch all generated certificates and confirmation letters matching email and DOB."""
    matches = await _query_valid_certificates_by_email_dob(db, payload, include_confirmation_letters=True)
    items: List[CertificateFetchResponse] = []
    for c in matches:
        course_name = c.course_applied or "Professional Certification Program"
        if c.certificate_status == "valid" and c.certificate_url:
            items.append(_to_certificate_fetch_response(c))
        if c.confirmation_letter_url:
            items.append(
                _to_certificate_fetch_response(
                    c,
                    course_override=f"{course_name} — Confirmation Letter",
                    url_override=c.confirmation_letter_url,
                )
            )
    if not items:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No candidate matches the provided email and date of birth.",
        )
    return items

@router.get("/verify", response_model=CertificateVerifyResponse)
async def verify_certificate_by_token(
    token: str | None = None,
    certId: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Public verification endpoint to authenticate a certificate using a secure signed JWT token or certId."""
    if token:
        certificate_id = verify_certificate_token(token)
        if not certificate_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid certificate token.",
            )
    elif certId:
        certificate_id = certId
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing token or certId parameter.",
        )

    stmt = select(CandidateApplication).where(
        or_(
            CandidateApplication.certificate_id == certificate_id,
            CandidateApplication.application_number == certificate_id
        )
    )
    res = await db.execute(stmt)
    candidate = res.scalar_one_or_none()

    if not candidate:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Certificate verification failed: Invalid certificate ID.",
        )

    status_val = "valid" if candidate.certificate_status == "valid" else "revoked"
    date_str = (
        candidate.completed_at.strftime("%B %d, %Y")
        if candidate.completed_at
        else ""
    )

    return CertificateVerifyResponse(
        name=candidate.full_name,
        course=candidate.course_applied or "Professional Certification Program",
        status=status_val,
        completion_date=date_str,
        certificate_url=candidate.certificate_url,
        certificate_id=candidate.application_number or candidate.certificate_id,
    )


@router.get("/verify/{certificate_id}", response_model=CertificateVerifyResponse)
async def verify_certificate(
    certificate_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Public verification endpoint to authenticate a certificate using its UUID/ID or application number."""
    stmt = select(CandidateApplication).where(
        or_(
            CandidateApplication.certificate_id == certificate_id,
            CandidateApplication.application_number == certificate_id
        )
    )
    res = await db.execute(stmt)
    candidate = res.scalar_one_or_none()

    if not candidate:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Certificate verification failed: Invalid certificate ID.",
        )

    # Formulate status value based on DB status field
    status_val = "valid" if candidate.certificate_status == "valid" else "revoked"
    date_str = (
        candidate.completed_at.strftime("%B %d, %Y")
        if candidate.completed_at
        else ""
    )

    return CertificateVerifyResponse(
        name=candidate.full_name,
        course=candidate.course_applied or "Professional Certification Program",
        status=status_val,
        completion_date=date_str,
        certificate_url=candidate.certificate_url,
        certificate_id=candidate.application_number or candidate.certificate_id,
    )


@router.post("/{candidate_id}/regenerate")
async def regenerate_certificate(
    candidate_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Admin-only endpoint to force manual regeneration of a candidate's certificate."""
    stmt = select(CandidateApplication).where(CandidateApplication.id == candidate_id)
    res = await db.execute(stmt)
    candidate = res.scalar_one_or_none()

    if not candidate:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Candidate not found.",
        )

    from app.services.certificate_service import certificate_service

    # Re-run certificate generation and upload
    await certificate_service.generate_and_save_certificate(db, candidate)
    await db.commit()
    await db.refresh(candidate)

    return {
        "message": "Certificate generated successfully.",
        "certificate_url": candidate.certificate_url,
    }


@router.get("/{candidate_id}/download")
async def download_certificate(
    candidate_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """Admin-only endpoint to download/stream the PDF certificate from storage."""
    stmt = select(CandidateApplication).where(CandidateApplication.id == candidate_id)
    res = await db.execute(stmt)
    candidate = res.scalar_one_or_none()

    if not candidate:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Candidate not found.",
        )

    if not candidate.certificate_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Certificate has not been generated for this candidate.",
        )

    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(candidate.certificate_url, timeout=30.0)
            if response.status_code != 200:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to retrieve PDF certificate from storage.",
                )

            # Strip non-alphanumeric chars to create a clean, safe filename
            safe_name = "".join(
                c for c in candidate.full_name if c.isalnum() or c in (" ", "_", "-")
            ).strip()
            filename = f"Certificate_{safe_name.replace(' ', '_')}.pdf"

            return StreamingResponse(
                io.BytesIO(response.content),
                media_type="application/pdf",
                headers={
                    "Content-Disposition": f"attachment; filename={filename}"
                },
            )
        except httpx.HTTPError as e:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Network error downloading certificate from storage: {str(e)}",
            )
