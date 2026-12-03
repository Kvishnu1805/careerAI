from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session, joinedload
from backend.database import get_db
from backend.models.user import User, Skill
from backend.schemas.user import UserRegisterRequest, UserLoginRequest, TokenResponse, UserProfileResponse
from backend.services.auth_service import (
    verify_password,
    get_password_hash,
    create_access_token,
    get_current_user,
    format_user_profile,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/register", response_model=TokenResponse)
def register(req: UserRegisterRequest, db: Session = Depends(get_db)):
    clean_email = req.email.lower().strip()

    # Fast indexed check if user already exists
    if db.query(User.id).filter(User.email == clean_email).first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="An account with this email address already exists.",
        )

    new_user = User(
        name=req.name.strip(),
        email=clean_email,
        password_hash=get_password_hash(req.password),
        target_role=(req.target_role or "Software Engineer").strip(),
    )
    db.add(new_user)
    db.flush()  # Allocate primary key within the same transaction

    # Deduplicate and batch insert initial skills
    skills_list = []
    if req.skills:
        seen = set()
        skills_to_add = []
        for skill_name in req.skills:
            clean_skill = skill_name.strip()
            if clean_skill and clean_skill not in seen:
                seen.add(clean_skill)
                skills_list.append(clean_skill)
                skills_to_add.append(Skill(user_id=new_user.id, skill_name=clean_skill))
        if skills_to_add:
            db.add_all(skills_to_add)

    db.commit()

    token = create_access_token(data={"sub": str(new_user.id), "email": new_user.email})
    user_profile = UserProfileResponse(
        id=new_user.id,
        name=new_user.name,
        email=new_user.email,
        target_role=new_user.target_role,
        created_at=new_user.created_at or datetime.now(),
        skills=skills_list,
    )
    return TokenResponse(access_token=token, token_type="bearer", user=user_profile)


@router.post("/login", response_model=TokenResponse)
def login(req: UserLoginRequest, db: Session = Depends(get_db)):
    # Single query with joinedload to eliminate secondary DB roundtrips
    user = (
        db.query(User)
        .options(joinedload(User.skills))
        .filter(User.email == req.email.lower().strip())
        .first()
    )
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = create_access_token(data={"sub": str(user.id), "email": user.email})
    return TokenResponse(access_token=token, token_type="bearer", user=format_user_profile(user))


@router.get("/me", response_model=UserProfileResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return format_user_profile(current_user)
