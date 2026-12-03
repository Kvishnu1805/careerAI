import logging
from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, status
from sqlalchemy.orm import Session
from backend.database import get_db
from backend.models.user import User
from backend.models.resume import Resume
from backend.schemas.resume import ResumeResponse, ResumeAnalyzeRequest, ResumeAnalysisResult
from backend.services.auth_service import get_current_user
from backend.services.resume_service import (
    extract_text_from_pdf,
    index_resume_to_faiss,
    analyze_resume_with_rag,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/resume", tags=["Resume"])


@router.post("/upload", response_model=ResumeResponse)
def upload_resume(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    extracted_text = extract_text_from_pdf(file)

    resume = (
        db.query(Resume)
        .filter(Resume.user_id == current_user.id)
        .order_by(Resume.id.desc())
        .first()
    )
    if resume:
        resume.filename = file.filename
        resume.resume_text = extracted_text
        resume.analysis = None
    else:
        resume = Resume(
            user_id=current_user.id,
            filename=file.filename,
            resume_text=extracted_text,
            analysis=None,
        )
        db.add(resume)

    db.commit()
    db.refresh(resume)

    # Index chunks into FAISS and warm in-memory cache so /analyze is instant
    try:
        index_resume_to_faiss(extracted_text, current_user.id, file.filename)
    except Exception as e:
        logger.warning(f"FAISS index creation warning: {e}")

    return resume


@router.post("/analyze", response_model=ResumeAnalysisResult)
def analyze_resume(
    req: ResumeAnalyzeRequest = ResumeAnalyzeRequest(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    resume = (
        db.query(Resume)
        .filter(Resume.user_id == current_user.id)
        .order_by(Resume.id.desc())
        .first()
    )
    if not resume or not resume.resume_text:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No resume found. Please upload your resume PDF first.",
        )

    role = req.target_role or current_user.target_role or "Software Engineer"

    raw_ai_result = analyze_resume_with_rag(
        resume_text=resume.resume_text,
        target_role=role,
        user_id=current_user.id,
        filename=resume.filename,
    )

    try:
        raw_score = int(raw_ai_result.get("score", 75))
        if 0 < raw_score <= 10:
            raw_score *= 10
        raw_score = max(0, min(100, raw_score))

        validated = ResumeAnalysisResult(
            score=raw_score,
            detected_skills=[str(s) for s in raw_ai_result.get("detected_skills", [])],
            missing_skills=[str(s) for s in raw_ai_result.get("missing_skills", [])],
            suggestions=[str(s) for s in raw_ai_result.get("suggestions", [])],
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"AI returned invalid structure: {e}",
        )

    resume.analysis = validated.model_dump()
    db.commit()
    return validated


@router.get("", response_model=ResumeResponse)
def get_resume(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    resume = (
        db.query(Resume)
        .filter(Resume.user_id == current_user.id)
        .order_by(Resume.id.desc())
        .first()
    )
    if not resume:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No resume found for current user.",
        )
    return resume
