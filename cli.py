#!/usr/bin/env python
"""
CareerAI Command Line Interface (CLI)
=====================================
Empowers developers and operators to interact directly with the LangChain + FAISS RAG engine,
index PDF documents (e.g., resume.pdf), perform vector similarity searches, run ATS resume analysis,
and query the technical knowledge base.

Usage:
    python cli.py <command> [options]

Commands:
    index-pdf       Extracts, chunks, and stores a PDF into the FAISS vector database.
    query-resume    Performs semantic similarity search over an indexed resume in FAISS.
    analyze-resume  Executes full ATS resume evaluation using LangChain + FAISS RAG.
    ask-learn       Queries the CareerAI technical knowledge base via FAISS RAG.
    info            Displays architecture layers, workflow summary, and component health.
"""

import sys
import argparse
from pathlib import Path

# Ensure project root is in sys.path
ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.services.resume_service import (
    extract_text_from_pdf_path,
    index_resume_to_faiss,
    retrieve_relevant_resume_chunks,
    analyze_resume_with_rag,
    VECTOR_STORE_DIR
)
from backend.services.rag_service import (
    answer_learning_question,
    get_embeddings,
)
from backend.services.ai_service import get_langchain_chat_model


def cmd_index_pdf(args):
    """
    PURPOSE:
    Extracts text from a target PDF (e.g., resume.pdf), splits the content into
    semantic chunks using LangChain's RecursiveCharacterTextSplitter, computes vector
    embeddings, and builds a persisted FAISS vector index on disk.
    
    WHY USED:
    Raw PDFs cannot be queried directly with low latency or semantic precision.
    FAISS provides lightning-fast sub-millisecond similarity search over dense vectors.
    """
    pdf_path = Path(args.file)
    print(f"\n[+] Command: index-pdf")
    print(f"[*] Target PDF File : {pdf_path.resolve()}")
    print(f"[*] Target User ID  : {args.user_id}")
    print(f"[*] Purpose         : Ingest PDF into LangChain + FAISS vector database")

    if not pdf_path.exists():
        print(f"[!] Error: File '{pdf_path}' does not exist.")
        sys.exit(1)

    print("\n[1/3] Extracting text from PDF via PyPDF...")
    text = extract_text_from_pdf_path(str(pdf_path))
    print(f"      -> Extracted {len(text)} characters.")

    print("\n[2/3] Chunking text and generating FAISS vector index...")
    save_path = index_resume_to_faiss(
        resume_text=text,
        user_id=args.user_id,
        filename=pdf_path.name
    )

    print("\n[3/3] Success! FAISS vector store saved.")
    print(f"      -> Index Location: {save_path}")
    print(f"      -> Files: index.faiss, index.pkl")
    print("\nYou can now run 'python cli.py query-resume' or 'python cli.py analyze-resume'.\n")


def cmd_query_resume(args):
    """
    PURPOSE:
    Loads the persisted FAISS vector index for a user and runs a cosine similarity
    search against the query vector to retrieve the top-K most relevant chunks.
    
    WHY USED:
    Enables instant retrieval of specific resume sections (e.g., matching skills,
    achievements, metrics) without reading the entire document.
    """
    print(f"\n[+] Command: query-resume")
    print(f"[*] Query           : \"{args.query}\"")
    print(f"[*] User ID         : {args.user_id}")
    print(f"[*] Top K Chunks    : {args.top_k}")
    print(f"[*] Purpose         : FAISS vector similarity search for resume sections")

    chunks = retrieve_relevant_resume_chunks(
        user_id=args.user_id,
        query=args.query,
        top_k=args.top_k
    )

    if not chunks:
        print(f"\n[!] No FAISS index found for user {args.user_id}.")
        print("    Run 'python cli.py index-pdf --file resume.pdf' first to build the index.")
        sys.exit(1)

    print(f"\n[+] Retrieved {len(chunks)} relevant chunks from FAISS:\n")
    for i, c in enumerate(chunks, 1):
        print(f"--- Chunk #{i} (ID: {c.metadata.get('chunk_id')}, Source: {c.metadata.get('source')}) ---")
        print(c.page_content.strip())
        print()


def cmd_analyze_resume(args):
    """
    PURPOSE:
    Performs full ATS (Applicant Tracking System) resume scoring and gap analysis
    using LangChain and FAISS RAG.
    
    WHY USED:
    Uses vector retrieval to isolate key qualifications, then uses LangChain's LCEL
    pipeline (PromptTemplate | ChatModel | JsonOutputParser) to compute an objective
    readiness score (0-100), detected skills, missing skills, and recommendations.
    """
    pdf_path = Path(args.file)
    print(f"\n[+] Command: analyze-resume")
    print(f"[*] Resume PDF      : {pdf_path.resolve()}")
    print(f"[*] Target Role     : {args.role}")
    print(f"[*] Purpose         : LangChain + FAISS RAG ATS Resume Evaluation")

    if not pdf_path.exists():
        print(f"[!] Error: File '{pdf_path}' does not exist.")
        sys.exit(1)

    print("\n[1/3] Reading PDF text...")
    text = extract_text_from_pdf_path(str(pdf_path))

    print(f"\n[2/3] Indexing into FAISS & querying RAG context for '{args.role}'...")
    result = analyze_resume_with_rag(
        resume_text=text,
        target_role=args.role,
        user_id=args.user_id,
        filename=pdf_path.name
    )

    print("\n[3/3] Analysis Complete! Output:")
    print("=" * 60)
    print(f"ATS READINESS SCORE: {result.get('score', 0)} / 100")
    print("=" * 60)
    print("\n[DETECTED SKILLS]:")
    for s in result.get("detected_skills", []):
        print(f"  * {s}")

    print("\n[MISSING SKILLS FOR ROLE]:")
    for s in result.get("missing_skills", []):
        print(f"  - {s}")

    print("\n[ACTIONABLE SUGGESTIONS]:")
    for i, sug in enumerate(result.get("suggestions", []), 1):
        print(f"  {i}. {sug}")
    print("=" * 60 + "\n")


def cmd_ask_learn(args):
    """
    PURPOSE:
    Demonstrates RAG on the CareerAI Technical Knowledge Base. Queries an in-memory
    or disk FAISS vector store and generates an expert response using LangChain.
    
    WHY USED:
    Grounds LLM responses in verified engineering frameworks (e.g. STAR method,
    System Design fundamentals, ATS best practices) to eliminate hallucinations.
    """
    print(f"\n[+] Command: ask-learn")
    print(f"[*] Question        : \"{args.question}\"")
    print(f"[*] Topic           : {args.topic or 'General'}")
    print(f"[*] Purpose         : Knowledge Base RAG retrieval via FAISS + LangChain")

    print("\n[1/2] Searching FAISS Knowledge Vector Store...")
    result = answer_learning_question(question=args.question, topic=args.topic)

    print("\n[2/2] Mentor Response Generated:")
    print("=" * 60)
    print(result.get("answer", ""))
    print("\n[Sources Cited]:")
    for src in result.get("sources", []):
        print(f"  * {src}")
    print("=" * 60 + "\n")


def cmd_info(args):
    """
    PURPOSE:
    Displays an overview of the system layers, architecture, LangChain components,
    and FAISS status.
    """
    print("=" * 65)
    print(" CareerAI — Architecture & LangChain + FAISS Workflow Status")
    print("=" * 65)
    print("1. PRESENTATION LAYER:")
    print("   * Frontend Framework : React 18, Vite 8, Tailwind CSS, Lucide Icons")
    print("   * Hosting            : Vercel Edge CDN")
    print()
    print("2. API & GATEWAY LAYER:")
    print("   * Web Framework      : FastAPI (Uvicorn ASGI)")
    print("   * Routing Modules    : /auth, /profile, /resume, /career, /interview, /roadmap, /learn")
    print("   * Auth Security      : OAuth2 Password Bearer + PyJWT + Bcrypt (rounds=8)")
    print("   * Hosting            : Render Cloud Web Service")
    print()
    print("3. RAG & VECTOR SEARCH LAYER (Upgraded):")
    print("   * Framework          : LangChain (LCEL Runnable Pipeline)")
    print("   * Vector Database    : FAISS (Facebook AI Similarity Search - CPU)")
    print("   * Document Loader    : PyPDF with RecursiveCharacterTextSplitter")
    print("   * Embeddings Engine  : Gemini / OpenAI / LocalDeterministicEmbeddings")
    print("   * Vector Index Path  : data/vectorstores/resumes/<user_id>/")
    print()
    print("4. PERSISTENCE & DATA LAYER:")
    print("   * ORM                : SQLAlchemy 2.0 with connection pooling")
    print("   * Database           : TiDB Cloud (AWS Tokyo Managed Distributed MySQL)")
    print("=" * 65)
    
    # Check status of components
    embeddings = get_embeddings()
    llm = get_langchain_chat_model()
    print("[COMPONENT STATUS]")
    print(f"  * Active Embeddings : {embeddings.__class__.__name__}")
    print(f"  * Active LangChain  : {llm.__class__.__name__ if llm else 'Dynamic Heuristic Engine (Offline Safe)'}")
    print(f"  * Vector Store Dir  : {VECTOR_STORE_DIR.resolve()}")
    print("=" * 65 + "\n")


def main():
    parser = argparse.ArgumentParser(
        prog="python cli.py",
        description="CareerAI LangChain & FAISS RAG Command Line Tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python cli.py index-pdf --file resume.pdf --user-id 1
  python cli.py query-resume --query "Python and FastAPI experience" --user-id 1
  python cli.py analyze-resume --file resume.pdf --role "Software Engineer"
  python cli.py ask-learn --question "How do I answer system design questions?"
  python cli.py info
        """
    )
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # index-pdf
    p_index = subparsers.add_parser("index-pdf", help="Index a PDF file into the FAISS vector database")
    p_index.add_argument("--file", "-f", default="resume.pdf", help="Path to PDF file (default: resume.pdf)")
    p_index.add_argument("--user-id", "-u", type=int, default=1, help="User ID (default: 1)")
    p_index.set_defaults(func=cmd_index_pdf)

    # query-resume
    p_query = subparsers.add_parser("query-resume", help="Query an indexed resume via FAISS similarity search")
    p_query.add_argument("--query", "-q", required=True, help="Search query string")
    p_query.add_argument("--user-id", "-u", type=int, default=1, help="User ID (default: 1)")
    p_query.add_argument("--top-k", "-k", type=int, default=3, help="Number of chunks to retrieve (default: 3)")
    p_query.set_defaults(func=cmd_query_resume)

    # analyze-resume
    p_analyze = subparsers.add_parser("analyze-resume", help="Run ATS analysis using LangChain + FAISS RAG")
    p_analyze.add_argument("--file", "-f", default="resume.pdf", help="Path to PDF file (default: resume.pdf)")
    p_analyze.add_argument("--role", "-r", default="Software Engineer", help="Target job role")
    p_analyze.add_argument("--user-id", "-u", type=int, default=1, help="User ID (default: 1)")
    p_analyze.set_defaults(func=cmd_analyze_resume)

    # ask-learn
    p_learn = subparsers.add_parser("ask-learn", help="Ask a question using CareerAI Knowledge Base RAG")
    p_learn.add_argument("--question", "-q", required=True, help="Question to ask")
    p_learn.add_argument("--topic", "-t", default=None, help="Topic focus")
    p_learn.set_defaults(func=cmd_ask_learn)

    # info
    p_info = subparsers.add_parser("info", help="Display architecture, layers, and component health")
    p_info.set_defaults(func=cmd_info)

    if len(sys.argv) == 1:
        parser.print_help()
        sys.exit(0)

    args = parser.parse_args()
    if hasattr(args, "func"):
        args.func(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
