import time
import hashlib
import logging
from functools import lru_cache
from typing import List, Dict, Any, Optional

import numpy as np
from google import genai
from google.genai import types
from langchain_core.embeddings import Embeddings
from langchain_core.documents import Document
from langchain_community.vectorstores import FAISS
from langchain_openai import OpenAIEmbeddings

from backend.config import settings
from backend.services.ai_service import call_ai

logger = logging.getLogger(__name__)


class LocalDeterministicEmbeddings(Embeddings):
    """
    Zero-latency offline deterministic embedding generator implementing LangChain's Embeddings interface.
    Generates normalized 384-dimensional vectors so FAISS indexing and similarity search work reliably
    even without external network access.
    """
    def __init__(self, dimension: int = 384):
        self.dimension = dimension

    def _embed_text(self, text: str) -> List[float]:
        vec = np.zeros(self.dimension, dtype=np.float32)
        words = text.lower().split()
        if not words:
            return vec.tolist()
        for word in words:
            h = int(hashlib.md5(word.encode("utf-8")).hexdigest(), 16)
            idx = h % self.dimension
            weight = 1.0 + ((h >> 8) % 100) / 100.0
            vec[idx] += weight
        norm = np.linalg.norm(vec)
        if norm > 0:
            vec = vec / norm
        return vec.tolist()

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return [self._embed_text(t) for t in texts]

    def embed_query(self, text: str) -> List[float]:
        return self._embed_text(text)


class GeminiCloudEmbeddings(Embeddings):
    """
    High-speed Gemini Vector Embeddings with single-request batching
    and strict timeout settings via the official google.genai SDK.
    """
    def __init__(self, api_key: str, model: str = "gemini-embedding-001"):
        self.client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=10000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        self.model = model

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        # Single batched HTTP call for all chunks instead of N sequential calls
        res = self.client.models.embed_content(model=self.model, contents=texts)
        return [emb.values for emb in res.embeddings]

    def embed_query(self, text: str) -> List[float]:
        res = self.client.models.embed_content(model=self.model, contents=text)
        return res.embeddings[0].values


class RobustEmbeddings(Embeddings):
    """
    Resilient singleton-ready embeddings adapter with circuit-breaker fallback
    and LRU query embedding cache to eliminate repeated network roundtrips.
    """
    def __init__(self, primary: Optional[Embeddings] = None):
        self.primary = primary
        self.fallback = LocalDeterministicEmbeddings()
        self._open_until: float = 0.0

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        if self.primary is not None and time.time() >= self._open_until:
            try:
                return self.primary.embed_documents(texts)
            except Exception as e:
                logger.warning(f"Cloud batch embedding failed ({e}); cooling down to local deterministic embeddings.")
                self._open_until = time.time() + 120
        return self.fallback.embed_documents(texts)

    @lru_cache(maxsize=256)
    def _cached_query_embed(self, text: str, use_cloud: bool) -> tuple[float, ...]:
        if use_cloud and self.primary is not None:
            return tuple(self.primary.embed_query(text))
        return tuple(self.fallback.embed_query(text))

    def embed_query(self, text: str) -> List[float]:
        if self.primary is not None and time.time() >= self._open_until:
            try:
                return list(self._cached_query_embed(text, True))
            except Exception as e:
                logger.warning(f"Cloud query embedding failed ({e}); cooling down to local deterministic embeddings.")
                self._open_until = time.time() + 120
        return list(self._cached_query_embed(text, False))


_embeddings_singleton: Optional[RobustEmbeddings] = None


def get_embeddings() -> RobustEmbeddings:
    """Return a cached singleton RobustEmbeddings instance across all RAG operations."""
    global _embeddings_singleton
    if _embeddings_singleton is not None:
        return _embeddings_singleton

    primary: Optional[Embeddings] = None
    if settings.GEMINI_API_KEY:
        try:
            primary = GeminiCloudEmbeddings(api_key=settings.GEMINI_API_KEY)
        except Exception as e:
            logger.warning(f"Could not initialize GeminiCloudEmbeddings: {e}")
    elif settings.OPENAI_API_KEY:
        try:
            primary = OpenAIEmbeddings(
                model="text-embedding-3-small",
                api_key=settings.OPENAI_API_KEY,
                max_retries=0,
                request_timeout=8.0,
            )
        except Exception as e:
            logger.warning(f"Could not initialize OpenAIEmbeddings: {e}")

    _embeddings_singleton = RobustEmbeddings(primary=primary)
    return _embeddings_singleton


KNOWLEDGE_BASE = [
    {
        "source": "CareerAI Technical Interview Guide",
        "content": (
            "In technical coding and architecture interviews, interviewers evaluate problem decomposition, "
            "communication of trade-offs, and edge case handling. When answering system design questions, "
            "always start with requirements gathering (functional and non-functional), proceed to high-level architecture, "
            "define the data model and API contracts, and address scaling bottlenecks (caching, load balancing, sharding)."
        ),
    },
    {
        "source": "Modern Web & Full-Stack Roadmap",
        "content": (
            "Modern web production applications require clean separation of concerns: stateless REST or GraphQL APIs, "
            "JWT/OAuth authentication with HTTP-only cookies or bearer tokens, relational schemas with proper index strategies, "
            "and reactive, mobile-responsive user interfaces with optimistic UI updates and robust error handling."
        ),
    },
    {
        "source": "Resume Optimization Best Practices",
        "content": (
            "Technical resumes must pass both Applicant Tracking Systems (ATS) and human engineering manager review. "
            "Structure experience using the Google XYZ formula: 'Accomplished [X] as measured by [Y], by doing [Z]'. "
            "Keep resumes to 1 page for junior to mid-level engineers, list technical skills by category (Languages, "
            "Frameworks, Databases, Tools), and link active GitHub repositories with well-documented READMEs."
        ),
    },
    {
        "source": "Behavioral STAR Interview Framework",
        "content": (
            "For behavioral questions, structure every response around the STAR method: Situation (set the context in 2 sentences), "
            "Task (what was your responsibility), Action (the specific technical or leadership steps you personally took), "
            "and Result (quantifiable impact, business metric improved, or technical lesson learned)."
        ),
    },
]

_knowledge_vectorstore: Optional[FAISS] = None


def get_knowledge_vectorstore() -> FAISS:
    """Initialize or return the cached in-memory FAISS vector store for CareerAI knowledge."""
    global _knowledge_vectorstore
    if _knowledge_vectorstore is None:
        docs = [
            Document(page_content=item["content"], metadata={"source": item["source"], "id": idx})
            for idx, item in enumerate(KNOWLEDGE_BASE)
        ]
        _knowledge_vectorstore = FAISS.from_documents(docs, get_embeddings())
        logger.info("Initialized FAISS vector store for knowledge base.")
    return _knowledge_vectorstore


def search_knowledge_base(query: str, top_k: int = 2) -> List[Dict[str, str]]:
    """Perform fast RAG similarity search over the cached FAISS knowledge index."""
    try:
        vs = get_knowledge_vectorstore()
        docs = vs.similarity_search(query, k=top_k)
        return [
            {
                "source": doc.metadata.get("source", "CareerAI Knowledge Base"),
                "content": doc.page_content,
            }
            for doc in docs
        ]
    except Exception as e:
        logger.error(f"FAISS search failed: {e}. Falling back to keyword search.")
        query_words = set(query.lower().split())
        scored = sorted(
            KNOWLEDGE_BASE,
            key=lambda item: len(query_words.intersection(item["content"].lower().split())),
            reverse=True,
        )
        return scored[:top_k]


def answer_learning_question(question: str, topic: Optional[str] = None) -> Dict[str, Any]:
    """Retrieve relevant context via FAISS vector store and query the AI gateway."""
    relevant_chunks = search_knowledge_base(question, top_k=2)
    context_str = "\n\n".join(f"Source: {c['source']}\nContent: {c['content']}" for c in relevant_chunks)

    prompt = (
        "You are an expert career and technical interview mentor.\n"
        f"Context:\n{context_str}\n\n"
        f"User Question: {question}\n"
        f"Topic Focus: {topic or 'General Software Engineering'}\n\n"
        "Provide concise, practical, actionable guidance.\n"
        'Return JSON: {"answer": "...", "sources": ["Source 1", "Source 2"]}'
    )

    result = call_ai(prompt, response_format="json")
    if "answer" not in result or "sources" not in result:
        return {
            "answer": result.get("answer", "Focus on practical problem solving and clean architectural fundamentals."),
            "sources": result.get("sources", [c["source"] for c in relevant_chunks]),
        }
    return result
