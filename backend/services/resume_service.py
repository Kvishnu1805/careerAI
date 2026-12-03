import io
import hashlib
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

from fastapi import UploadFile, HTTPException, status
from pypdf import PdfReader
from sqlalchemy.orm import Session

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.vectorstores import FAISS

from backend.models.resume import Resume
from backend.services.rag_service import get_embeddings
from backend.services.ai_service import call_ai

logger = logging.getLogger(__name__)

MAX_FILE_SIZE = 5 * 1024 * 1024  # 5MB
VECTOR_STORE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "vectorstores" / "resumes"

# In-memory cache: user_id -> (text_sha256, FAISS_index) to eliminate redundant re-indexing & disk loads
_resume_vectorstore_cache: Dict[int, Tuple[str, FAISS]] = {}

_TEXT_SPLITTER = RecursiveCharacterTextSplitter(
    chunk_size=500,
    chunk_overlap=50,
    separators=["\n\n", "\n", ". ", " "],
)


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def get_resume_context(db: Session, user_id: int, max_chars: int = 1200) -> str:
    """Shared helper to fetch a user's latest resume snippet for personalized AI prompts."""
    resume = (
        db.query(Resume.resume_text)
        .filter(Resume.user_id == user_id)
        .order_by(Resume.id.desc())
        .first()
    )
    if resume and resume[0]:
        return resume[0][:max_chars]
    return ""


def _parse_pdf_bytes(raw_bytes: bytes) -> str:
    """Extract readable plain text from raw PDF bytes."""
    reader = PdfReader(io.BytesIO(raw_bytes))
    extracted = [page.extract_text() for page in reader.pages]
    return "\n\n".join(t for t in extracted if t).strip()


def extract_text_from_pdf(file: UploadFile) -> str:
    """Validate uploaded PDF and extract plain text."""
    filename = (file.filename or "").lower()
    if file.content_type not in ("application/pdf", "application/x-pdf") and not filename.endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file format. Only PDF files are supported.",
        )

    content = file.file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File exceeds maximum allowed size of 5MB.",
        )

    try:
        full_text = _parse_pdf_bytes(content)
        if not full_text:
            return "Uploaded PDF had no extractable text. Please ensure the document is not an image-only scan."
        return full_text
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Failed to parse PDF document: {e}",
        )


def extract_text_from_pdf_path(pdf_path: str) -> str:
    """Extract plain text from a local PDF file path on disk."""
    path = Path(pdf_path)
    if not path.exists():
        raise FileNotFoundError(f"PDF file not found at: {pdf_path}")
    return _parse_pdf_bytes(path.read_bytes())


def index_resume_to_faiss(resume_text: str, user_id: int, filename: str = "resume.pdf") -> str:
    """
    Split resume text into semantic chunks, compute batched embeddings,
    persist the FAISS index to disk, and warm the in-memory cache.
    """
    text_hash = _hash_text(resume_text)
    user_store_dir = VECTOR_STORE_DIR / str(user_id)

    # Skip rebuilding if identical resume is already cached in memory
    cached = _resume_vectorstore_cache.get(user_id)
    if cached and cached[0] == text_hash:
        return str(user_store_dir)

    raw_chunks = _TEXT_SPLITTER.split_text(resume_text) or [resume_text]
    documents = [
        Document(
            page_content=chunk,
            metadata={
                "source": filename,
                "user_id": user_id,
                "chunk_id": idx,
                "char_length": len(chunk),
            },
        )
        for idx, chunk in enumerate(raw_chunks)
    ]

    vectorstore = FAISS.from_documents(documents, get_embeddings())
    user_store_dir.mkdir(parents=True, exist_ok=True)
    vectorstore.save_local(str(user_store_dir))

    _resume_vectorstore_cache[user_id] = (text_hash, vectorstore)
    logger.info(f"Indexed resume into FAISS for user {user_id} ({len(documents)} chunks).")
    return str(user_store_dir)


def get_user_resume_vectorstore(user_id: int, fallback_text: Optional[str] = None) -> Optional[FAISS]:
    """Retrieve user's FAISS vector store from memory cache, disk, or build on demand."""
    if fallback_text:
        text_hash = _hash_text(fallback_text)
        cached = _resume_vectorstore_cache.get(user_id)
        if cached and cached[0] == text_hash:
            return cached[1]
    elif user_id in _resume_vectorstore_cache:
        return _resume_vectorstore_cache[user_id][1]

    user_store_dir = VECTOR_STORE_DIR / str(user_id)
    faiss_file = user_store_dir / "index.faiss"
    embeddings = get_embeddings()

    if faiss_file.exists():
        try:
            vs = FAISS.load_local(
                str(user_store_dir),
                embeddings,
                allow_dangerous_deserialization=True,
            )
            if fallback_text:
                _resume_vectorstore_cache[user_id] = (_hash_text(fallback_text), vs)
            return vs
        except Exception as e:
            logger.warning(f"Could not load FAISS index for user {user_id}: {e}")

    if fallback_text:
        index_resume_to_faiss(fallback_text, user_id)
        return _resume_vectorstore_cache[user_id][1]

    return None


def retrieve_relevant_resume_chunks(
    user_id: int,
    query: str,
    top_k: int = 4,
    fallback_text: Optional[str] = None,
) -> List[Document]:
    """Retrieve top-k relevant chunks from FAISS vector store using similarity search."""
    vs = get_user_resume_vectorstore(user_id, fallback_text=fallback_text)
    if vs is None:
        return []
    return vs.similarity_search(query, k=top_k)


def analyze_resume_with_rag(
    resume_text: str,
    target_role: str,
    user_id: int = 1,
    filename: str = "resume.pdf",
) -> Dict[str, Any]:
    """
    High-speed ATS Resume Analysis powered by LangChain + FAISS RAG.
    Uses cached/batched FAISS indexing and a single combined semantic query
    to avoid redundant disk loads and sequential cloud roundtrips.
    """
    # Step 1: Ensure FAISS index exists (skips automatically if already cached for this text)
    index_resume_to_faiss(resume_text, user_id, filename)

    # Step 2: Single consolidated semantic query instead of 3 sequential disk/network passes
    combined_query = (
        f"{target_role} technical skills languages frameworks databases tools "
        "work experience achievements architecture education projects"
    )
    retrieved_chunks = retrieve_relevant_resume_chunks(
        user_id, combined_query, top_k=6, fallback_text=resume_text
    )

    if retrieved_chunks:
        rag_context = "\n---\n".join(
            f"[Chunk {c.metadata.get('chunk_id', 0)}]: {c.page_content}"
            for c in retrieved_chunks
        )
    else:
        rag_context = resume_text[:3000]

    # Step 3: Execute concise AI evaluation prompt
    prompt = (
        f"You are an expert technical recruiter evaluating a resume for '{target_role}'.\n\n"
        f"RAG Retrieved Resume Context:\n{rag_context}\n\n"
        f"Target Role: {target_role}\n"
        "Return JSON ONLY matching this exact schema:\n"
        "{\n"
        '  "score": <integer 0-100>,\n'
        '  "detected_skills": [<skills present in resume>],\n'
        '  "missing_skills": [<key missing skills for role>],\n'
        '  "suggestions": [<3-5 actionable bullet improvements>]\n'
        "}"
    )

    return call_ai(prompt, response_format="json")
