from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from backend.database import get_db
from backend.models.user import User, Skill
from backend.schemas.user import UserProfileResponse, UserProfileUpdateRequest
from backend.services.auth_service import get_current_user, format_user_profile

router = APIRouter(prefix="/profile", tags=["Profile"])


@router.get("", response_model=UserProfileResponse)
def get_profile(current_user: User = Depends(get_current_user)):
    return format_user_profile(current_user)


@router.put("", response_model=UserProfileResponse)
def update_profile(
    req: UserProfileUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if req.name is not None:
        current_user.name = req.name.strip()
    if req.target_role is not None:
        current_user.target_role = req.target_role.strip()

    updated_skills = None
    if req.skills is not None:
        db.query(Skill).filter(Skill.user_id == current_user.id).delete()
        seen = set()
        updated_skills = []
        new_skill_rows = []
        for skill_name in req.skills:
            clean = skill_name.strip()
            if clean and clean not in seen:
                seen.add(clean)
                updated_skills.append(clean)
                new_skill_rows.append(Skill(user_id=current_user.id, skill_name=clean))
        if new_skill_rows:
            db.add_all(new_skill_rows)

    db.commit()

    # Construct response without extra DB refresh roundtrip
    if updated_skills is None:
        updated_skills = [s.skill_name for s in current_user.skills] if current_user.skills else []

    return UserProfileResponse(
        id=current_user.id,
        name=current_user.name,
        email=current_user.email,
        target_role=current_user.target_role,
        created_at=current_user.created_at,
        skills=updated_skills,
    )


@router.delete("", status_code=200)
def delete_account(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Permanently delete user account and cascade delete all associated data."""
    db.delete(current_user)
    db.commit()
    return {"status": "success", "message": "Account and all associated data permanently deleted."}
