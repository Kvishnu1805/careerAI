import sys
import shutil
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from backend.main import app
from backend.database import Base, get_db, engine, SessionLocal
from backend.services.resume_service import VECTOR_STORE_DIR

TEST_EMAILS = [
    "jane@example.com",
    "alex@career.ai",
    "sam@career.ai",
    "dana@career.ai",
    "rachel@career.ai",
    "jordan@career.ai",
    "taylor@career.ai",
]

def _cleanup_test_records():
    """Clean up only test-generated accounts and FAISS test folders without touching real user data."""
    try:
        with engine.begin() as conn:
            email_list = ", ".join(f"'{e}'" for e in TEST_EMAILS)
            user_rows = conn.execute(text(f"SELECT id FROM users WHERE email IN ({email_list})")).fetchall()
            if user_rows:
                for r in user_rows:
                    shutil.rmtree(VECTOR_STORE_DIR / str(r[0]), ignore_errors=True)
                u_ids = ", ".join(str(r[0]) for r in user_rows)
                conn.execute(text(f"DELETE FROM skills WHERE user_id IN ({u_ids})"))
                conn.execute(text(f"DELETE FROM resumes WHERE user_id IN ({u_ids})"))
                conn.execute(text(f"DELETE FROM roadmaps WHERE user_id IN ({u_ids})"))
                conn.execute(text(f"DELETE FROM interview_questions WHERE interview_id IN (SELECT id FROM interviews WHERE user_id IN ({u_ids}))"))
                conn.execute(text(f"DELETE FROM interviews WHERE user_id IN ({u_ids})"))
                conn.execute(text(f"DELETE FROM users WHERE id IN ({u_ids})"))
    except Exception as e:
        print(f"Notice: cleanup_test_records: {e}")

@pytest.fixture(scope="session", autouse=True)
def setup_test_db():
    Base.metadata.create_all(bind=engine)
    _cleanup_test_records()
    yield
    _cleanup_test_records()

def override_get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

app.dependency_overrides[get_db] = override_get_db

@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c
