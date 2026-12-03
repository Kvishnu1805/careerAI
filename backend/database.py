import os
import re
from pathlib import Path
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from backend.config import settings

db_url = settings.DATABASE_URL

# Auto-resolve ssl_ca certificate path across environments
if "ssl_ca=" in db_url:
    cert_file = Path(__file__).resolve().parent / "certs" / "isrgrootx1.pem"
    match = re.search(r"ssl_ca=([^&]+)", db_url)
    if match:
        existing_ca = match.group(1)
        if not os.path.exists(existing_ca) and cert_file.exists():
            db_url = db_url.replace(f"ssl_ca={existing_ca}", f"ssl_ca={cert_file.as_posix()}")

# Managed MySQL (TiDB Cloud / MySQL 8) engine with optimized connection pooling
engine = create_engine(
    db_url,
    pool_pre_ping=True,
    pool_recycle=280,
    pool_size=10,
    max_overflow=20,
    pool_timeout=15,
    connect_args={"connect_timeout": 10},
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
