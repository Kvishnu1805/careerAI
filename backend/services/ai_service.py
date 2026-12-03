import json
import re
import time
import logging
from typing import Any, Dict, List, Optional

from google import genai
from google.genai import types
from langchain_core.prompts import PromptTemplate
from langchain_core.output_parsers import StrOutputParser
from langchain_openai import ChatOpenAI

from backend.config import settings

logger = logging.getLogger(__name__)

# Fast, active Google Gemini models ordered by lowest latency
GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
]

# Circuit breaker timestamps to avoid stalling on repeated cloud outages or empty quotas
_gemini_open_until: float = 0.0
_openai_open_until: float = 0.0

# Cached cloud clients (reusing TCP/TLS connection pools)
_genai_client: Optional[genai.Client] = None
_openai_chain = None

_KNOWN_SKILLS = [
    "Python", "JavaScript", "TypeScript", "React", "Next.js", "Vue", "Angular",
    "Node.js", "FastAPI", "Django", "Flask", "Express", "Spring Boot", "Java",
    "C++", "C#", ".NET", "Go", "Rust", "PHP", "Ruby", "Swift", "Kotlin", "React Native",
    "SQL", "PostgreSQL", "MySQL", "MongoDB", "Redis", "DynamoDB",
    "AWS", "Azure", "GCP", "Docker", "Kubernetes", "CI/CD", "Terraform",
    "Git", "GitHub", "REST APIs", "GraphQL", "Microservices", "System Design",
    "Linux", "Tailwind CSS", "HTML5", "CSS3", "Machine Learning", "Data Science",
    "PyTorch", "TensorFlow", "Pandas", "NumPy", "Unit Testing", "Jest", "Pytest",
]

# Shared role knowledge table used by the dynamic offline fallback engine
_ROLE_PROFILES: Dict[str, Dict[str, Any]] = {
    "frontend": {
        "missing": ["TypeScript", "Next.js", "Web Vitals & Performance Optimization", "Automated UI Testing (Playwright/Jest)", "State Management"],
        "gaps": ["Next.js & SSR Architecture", "Automated End-to-End Testing (Playwright)", "Core Web Vitals & Bundle Optimization", "State Machine Architecture"],
        "projects": [
            "High-Performance {role} Dashboard with real-time WebSockets and optimistic UI caching.",
            "Accessible Multi-Theme Component Library with automated Storybook and visual regression tests.",
            "E-Commerce Web Application featuring server-side rendering, dynamic route caching, and Stripe payments.",
        ],
        "questions": [
            "In React and modern frontend development ({diff} level), how do you manage complex shared state between deeply nested components, and when do you choose Context API versus external state stores?",
            "Walk me through how you diagnose and fix UI rendering performance bottlenecks, jank, or excessive re-renders in a high-traffic {role} application.",
            "How do you handle client-side caching, optimistic UI updates, and graceful error handling when interacting with REST or GraphQL APIs using {tech1}?",
        ],
        "weeks": [
            {"week": 1, "topic": "Modern JavaScript & TypeScript Mastery", "subtopics": ["ESNext Features & Event Loop", "TypeScript Generics & Utility Types", "Clean Code & Modular Patterns"]},
            {"week": 2, "topic": "Component Architecture & Hooks Deep Dive", "subtopics": ["Custom Hooks & Reusability", "useMemo & useCallback Profiling", "State Management (Zustand/Redux)"]},
            {"week": 3, "topic": "Next.js, Server Components & Routing", "subtopics": ["App Router Architecture", "SSR vs SSG vs ISR", "Server Actions & Form Handling"]},
            {"week": 4, "topic": "Performance Optimization & Core Web Vitals", "subtopics": ["Code Splitting & Lazy Loading", "Image/Font Optimization", "Lighthouse & Profiler Benchmarking"]},
            {"week": 5, "topic": "Automated Testing, CI/CD & Security", "subtopics": ["Unit Testing with Vitest/Jest", "E2E Testing with Playwright", "XSS & CSRF Prevention in Web Apps"]},
            {"week": 6, "topic": "Capstone: High-Performance {role} Application", "subtopics": ["Full-Stack Capstone Build", "Real-Time Features with WebSockets", "Vercel Production Deployment & Portfolio"]},
        ],
    },
    "devops": {
        "missing": ["Terraform & IaC", "Kubernetes Cluster Orchestration", "Prometheus & Grafana Observability", "Zero-Downtime Deployment", "Security Scanning"],
        "gaps": ["Infrastructure as Code (Terraform)", "Kubernetes Cluster Management & Helm", "GitOps & CI/CD Pipeline Automation", "Distributed Telemetry (OpenTelemetry)"],
        "projects": [
            "Production Kubernetes Deployment on AWS/GCP with automated Helm releases and ArgoCD GitOps.",
            "Automated Multi-Region Terraform Infrastructure provisioning with state locking and security audits.",
            "Centralized Observability Stack integrating Prometheus metrics, Grafana dashboards, and Loki logs.",
        ],
        "questions": [
            "In your experience with {tech1} and cloud infrastructure ({diff} level), how do you design a zero-downtime deployment strategy for microservices?",
            "How do you handle secrets management, environment drift, and state locking when using Infrastructure as Code (like Terraform) in a multi-environment setup?",
            "Describe a real-world incident where a production container cluster or pipeline failed. How did you triage, resolve, and implement preventive automated safeguards?",
        ],
        "weeks": [
            {"week": 1, "topic": "Linux Systems, Shell & Networking Foundations", "subtopics": ["Linux Kernel & Process Management", "Bash Automation Scripting", "TCP/IP, DNS, and TLS Protocols"]},
            {"week": 2, "topic": "Containerization Deep Dive with Docker", "subtopics": ["Multi-Stage Dockerfiles", "Container Networking & Volumes", "Docker Compose Multi-Service Stacks"]},
            {"week": 3, "topic": "Kubernetes Architecture & Cluster Orchestration", "subtopics": ["Pods, Deployments & Services", "Ingress Controllers & ConfigMaps", "Helm Charts & Package Management"]},
            {"week": 4, "topic": "Infrastructure as Code (IaC) with Terraform", "subtopics": ["HCL Syntax & Modular State", "Cloud Provider Provisioning (AWS/GCP)", "Remote State Locking & Workspaces"]},
            {"week": 5, "topic": "CI/CD Pipelines, GitOps & Security", "subtopics": ["GitHub Actions & GitLab CI", "ArgoCD / Flux GitOps Deployment", "Trivy Vulnerability Scanning"]},
            {"week": 6, "topic": "Capstone: Production Cloud Infrastructure for {role}", "subtopics": ["Automated Cloud Pipeline Build", "Prometheus & Grafana Monitoring", "Production Runbook & Disaster Recovery"]},
        ],
    },
    "data": {
        "missing": ["PyTorch/TensorFlow", "MLOps & Model Serving", "Feature Engineering at Scale", "Distributed Data Pipelines (Spark)", "Model Monitoring"],
        "gaps": ["PyTorch Deep Learning & Transfer Learning", "MLOps & Fast Model Inference (Triton/FastAPI)", "Feature Stores & Pipeline Automation", "Model Drift Detection"],
        "projects": [
            "Real-Time Predictive Machine Learning Service deployed via FastAPI with Docker and automated testing.",
            "Distributed Data Processing Pipeline using PySpark and PostgreSQL with automated ETL schedules.",
            "LLM Fine-Tuning and RAG Pipeline integrating vector databases and LangChain evaluation benchmarks.",
        ],
        "questions": [
            "When building production ML pipelines with {tech1} ({diff} level), how do you handle data drift, class imbalance, and feature scaling?",
            "Walk me through how you optimize inference latency and memory footprints when deploying machine learning models to production APIs.",
            "Describe how you evaluate model performance trade-offs (e.g., precision vs. recall) for business-critical applications in a {role} environment.",
        ],
        "weeks": [
            {"week": 1, "topic": "Python Data Science Foundations & Vectorization", "subtopics": ["Advanced NumPy & Vector Ops", "Pandas Data Wrangling & Indexing", "SQL for Complex Analytical Queries"]},
            {"week": 2, "topic": "Exploratory Data Analysis & Feature Engineering", "subtopics": ["Statistical Hypothesis Testing", "Feature Encoding & Outlier Handling", "Data Pipeline Automation"]},
            {"week": 3, "topic": "Machine Learning Algorithms & Optimization", "subtopics": ["Supervised & Unsupervised Learning", "Tree Ensembles (XGBoost/LightGBM)", "Hyperparameter Tuning & Cross-Validation"]},
            {"week": 4, "topic": "Deep Learning & Neural Architectures", "subtopics": ["PyTorch Tensors & Autograd", "Convolutional & Recurrent Networks", "Transformer Architectures & Attention"]},
            {"week": 5, "topic": "MLOps, Model Serving & API Packaging", "subtopics": ["FastAPI Model Microservice", "Docker Containerization for ML", "MLflow Experiment Tracking & Registry"]},
            {"week": 6, "topic": "Capstone: Production End-to-End {role} Solution", "subtopics": ["Model Training & Evaluation Pipeline", "Cloud API Deployment with Docker", "Documentation & Portfolio Showcase"]},
        ],
    },
    "general": {
        "missing": ["Docker", "Kubernetes", "CI/CD Pipelines", "System Design & Architecture", "Cloud Infrastructure (AWS/GCP)", "Performance Optimization"],
        "gaps": ["High-Concurrency System Design", "Database Query Profiling & Sharding", "Asynchronous Event-Driven Microservices", "Docker & Kubernetes Deployment"],
        "projects": [
            "Scalable Distributed Microservices API for {role} with Redis caching and Kafka message queues.",
            "Real-Time Collaborative Platform utilizing WebSockets, PostgreSQL ACID transactions, and Docker.",
            "Enterprise Secure Gateway API with OAuth2/JWT authentication, rate limiting, and automated CI/CD.",
        ],
        "questions": [
            "Given your background in {tech1} and {tech2} ({diff} level), how do you structure a scalable, maintainable architecture for a high-concurrency {role} service?",
            "Walk me through how you diagnose and resolve database query bottlenecks, connection pool starvation, or cache invalidation issues under peak production load.",
            "Describe an architectural trade-off or difficult technical bug you solved in a past project. What alternatives did you evaluate and why did you choose your final solution?",
        ],
        "weeks": [
            {"week": 1, "topic": "Language Mastery & Clean Architecture Principles", "subtopics": ["Advanced Concurrency & Async/Await", "Object-Oriented & Functional Design", "Design Patterns & SOLID Principles"]},
            {"week": 2, "topic": "Database Architecture & Query Optimization", "subtopics": ["Relational Indexing & Explain Plans", "Transactions, Isolation Levels & ACID", "Connection Pooling & ORM Tuning"]},
            {"week": 3, "topic": "RESTful & Event-Driven API Architecture", "subtopics": ["FastAPI / Express Microservice Patterns", "JWT & OAuth2 Security Standards", "Rate Limiting & Request Validation"]},
            {"week": 4, "topic": "Caching, Message Queues & Distributed Systems", "subtopics": ["Redis Caching Strategies", "Asynchronous Tasks (Celery/Kafka)", "Microservices Service Mesh"]},
            {"week": 5, "topic": "Containerization, Automated Testing & CI/CD", "subtopics": ["Docker & Docker Compose", "Automated Pytest / Integration Testing", "GitHub Actions Deployment Pipelines"]},
            {"week": 6, "topic": "Capstone: Production-Grade {role} Platform", "subtopics": ["Full-Stack Distributed System Build", "Cloud Deployment on Render/AWS", "Technical Portfolio & Documentation"]},
        ],
    },
}


def _get_genai_client() -> Optional[genai.Client]:
    """Return a cached Google GenAI client configured with strict fast-fail timeouts."""
    global _genai_client
    if _genai_client is None and settings.GEMINI_API_KEY:
        _genai_client = genai.Client(
            api_key=settings.GEMINI_API_KEY,
            http_options=types.HttpOptions(
                timeout=10000,  # 10s minimum server deadline
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
    return _genai_client


def _get_openai_chain():
    """Return a cached LangChain LCEL chain for OpenAI fallback."""
    global _openai_chain
    if _openai_chain is None and settings.OPENAI_API_KEY:
        llm = ChatOpenAI(
            model="gpt-4o-mini",
            api_key=settings.OPENAI_API_KEY,
            temperature=0.2,
            max_retries=0,
            timeout=8.0,
        )
        _openai_chain = PromptTemplate.from_template("{input_prompt}") | llm | StrOutputParser()
    return _openai_chain


def _clean_json_string(raw: str) -> str:
    """Extract valid JSON from raw LLM output even if wrapped in markdown fences."""
    cleaned = raw.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned, re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    start_brace = cleaned.find("{")
    start_bracket = cleaned.find("[")
    if start_brace != -1 and (start_bracket == -1 or start_brace < start_bracket):
        end_brace = cleaned.rfind("}")
        if end_brace > start_brace:
            return cleaned[start_brace:end_brace + 1].strip()
    elif start_bracket != -1:
        end_bracket = cleaned.rfind("]")
        if end_bracket > start_bracket:
            return cleaned[start_bracket:end_bracket + 1].strip()

    return cleaned


def _extract_skills_from_text(text: str) -> List[str]:
    """Scan text for recognized technical skills."""
    text_lower = text.lower()
    return [
        skill
        for skill in _KNOWN_SKILLS
        if re.search(r"\b" + re.escape(skill.lower()) + r"\b", text_lower)
    ]


def _detect_role_track(role: str) -> str:
    """Map a target job title to its closest career engineering track."""
    r = role.lower()
    if "frontend" in r or "react" in r or "ui" in r:
        return "frontend"
    if "devops" in r or "cloud" in r or "sre" in r:
        return "devops"
    if "data" in r or "ml" in r or "machine learning" in r or "ai" in r:
        return "data"
    return "general"


def _heuristic_fallback_response(prompt: str) -> Dict[str, Any]:
    """
    Dynamic offline/fallback synthesis engine.
    Extracts target role, skills, and context from the prompt to return
    personalized JSON whenever cloud LLM providers are unavailable.
    """
    p_lower = prompt.lower()

    role_match = (
        re.search(r"target role:\s*([^\n\r,]+)", prompt, re.IGNORECASE)
        or re.search(r"role:\s*([^\n\r,]+)", prompt, re.IGNORECASE)
        or re.search(r"for the role of:\s*'([^']+)'", prompt, re.IGNORECASE)
    )
    role = role_match.group(1).strip() if role_match else "Software Engineer"
    track = _detect_role_track(role)
    profile = _ROLE_PROFILES[track]

    found_skills = _extract_skills_from_text(prompt) or [
        "Software Engineering",
        "Git",
        "Clean Architecture",
        "Problem Solving",
    ]

    # 1. RAG / Learn Q&A
    if "user question:" in p_lower or "context from knowledge base:" in p_lower:
        q_match = re.search(r"user question:\s*([^\n\r]+)", prompt, re.IGNORECASE)
        user_q = q_match.group(1).strip() if q_match else "Technical Preparation"
        topic_match = re.search(r"topic focus:\s*([^\n\r,]+)", prompt, re.IGNORECASE)
        topic = topic_match.group(1).strip() if topic_match else "Software Engineering"
        return {
            "answer": (
                f"When addressing '{user_q}' for the {role} track in {topic}: "
                "1) Ground your response in first principles and solid requirements scoping. "
                "2) Clearly articulate trade-offs (e.g. latency vs. throughput, consistency vs. availability). "
                "3) Follow structured frameworks like STAR for behavioral scenarios or the Google XYZ formula for technical impact."
            ),
            "sources": ["CareerAI Technical Interview Guide", "Behavioral STAR Interview Framework"],
        }

    # 2. Resume Analyzer
    if "resume" in p_lower and ("detected_skills" in p_lower or "missing_skills" in p_lower):
        score = min(95, max(60, 52 + len(found_skills) * 6))
        missing = [s for s in profile["missing"] if s not in found_skills][:4]
        if not missing:
            missing = ["Distributed Architecture", "Automated CI/CD Deployment", "High-Volume Performance Benchmarking"]
        return {
            "score": score,
            "detected_skills": found_skills[:8],
            "missing_skills": missing,
            "suggestions": [
                f"For the '{role}' target role, quantify achievements with measurable business impact (e.g., 'Reduced response latency by 35%').",
                f"Highlight hands-on project experience with {', '.join(missing[:2])}.",
                "Structure bullet points using the Google XYZ framework: 'Accomplished [X] measured by [Y] by doing [Z]'.",
                "Ensure your technical skills section categorizes Languages, Frameworks, Databases, and Cloud/DevOps tools prominently at the top.",
            ],
        }

    # 3. Career Gap Analysis
    if ("career" in p_lower or "skill-gap" in p_lower) and ("strengths" in p_lower or "skills_to_improve" in p_lower):
        skill_str = ", ".join(found_skills[:3])
        return {
            "target_role": role,
            "strengths": [
                f"Demonstrated solid competency in technical stack: {skill_str}.",
                f"Strong engineering problem-solving background aligned with {role} responsibilities.",
                "Practical capability to architect, develop, and deliver functional end-to-end applications.",
            ],
            "skills_to_improve": profile["gaps"],
            "recommended_projects": [p.format(role=role) for p in profile["projects"]],
        }

    # 4. Interview Start (Question Generation)
    if ("mock interview" in p_lower or ("interview" in p_lower and "questions" in p_lower)) and "candidate's answer" not in p_lower:
        diff_match = re.search(r"difficulty:\s*([^\n\r,]+)", prompt, re.IGNORECASE)
        diff = diff_match.group(1).strip() if diff_match else "Intermediate"
        tech1 = found_skills[0] if len(found_skills) > 0 else "System Architecture"
        tech2 = found_skills[1] if len(found_skills) > 1 else "Database Optimization"
        return {
            "questions": [q.format(role=role, diff=diff, tech1=tech1, tech2=tech2) for q in profile["questions"]]
        }

    # 5. Interview Answer Grading
    if "candidate's answer" in p_lower or ("interview" in p_lower and "grade the candidate" in p_lower):
        answer_match = re.search(r"Candidate's Answer:\s*([\s\S]+?)(?:\n\n|\Z)", prompt, re.IGNORECASE)
        answer_text = answer_match.group(1).strip() if answer_match else ""
        ans_len = len(answer_text)
        if ans_len < 30:
            return {
                "score": 50,
                "feedback": "The answer is too brief and lacks technical depth, concrete examples, or architectural rationale.",
                "strengths": ["Attempted to answer the core question"],
                "improvements": [
                    "Elaborate on the underlying technical mechanism and trade-offs.",
                    "Structure your response using the STAR (Situation, Task, Action, Result) method.",
                    "Include a concrete production example or metric.",
                ],
            }
        if ans_len < 100:
            return {
                "score": 72,
                "feedback": f"Good foundational response for a {role} candidate, but it would benefit from more technical specifics and real-world considerations.",
                "strengths": ["Identified the direct concept", "Concise communication"],
                "improvements": [
                    "Mention specific tools, libraries, or protocols used to implement the solution.",
                    "Discuss failure modes, edge cases, and performance implications.",
                ],
            }
        return {
            "score": min(94, 80 + min(14, ans_len // 50)),
            "feedback": f"Strong, well-structured answer! You clearly articulated the engineering thought process, demonstrated familiarity with {role} standards, and addressed practical trade-offs.",
            "strengths": [
                "Demonstrated thorough technical comprehension and clear reasoning",
                "Structured explanation with logical flow and practical implementation details",
                "Addressed trade-offs and performance considerations",
            ],
            "improvements": [
                "Quantify measurable outcomes where applicable (e.g. latency, throughput, error rate)",
                "Mention automated monitoring, alerts, and resilience practices",
            ],
        }

    # 6. Learning Roadmap
    if "roadmap" in p_lower or "curriculum" in p_lower or "week-by-week" in p_lower:
        weeks = [
            {
                "week": w["week"],
                "topic": w["topic"].format(role=role),
                "subtopics": w["subtopics"],
            }
            for w in profile["weeks"]
        ]
        return {"weeks": weeks}

    return {"status": "success", "message": "AI generation completed."}


def call_ai(prompt: str, response_format: str = "json") -> Dict[str, Any]:
    """
    Unified AI gateway with singleton client reuse, strict 10s timeouts,
    circuit breakers against dead quotas/outages, and dynamic heuristic fallback.
    """
    global _gemini_open_until, _openai_open_until

    prompt_with_instructions = (
        f"{prompt}\n\n"
        "IMPORTANT: Respond with valid JSON ONLY matching the requested schema. "
        "Do NOT include markdown fences or extra commentary."
    )
    now = time.time()

    # 1. Google Gemini primary gateway (with circuit breaker)
    client = _get_genai_client()
    if client is not None and now >= _gemini_open_until:
        all_transient = True
        for model_name in GEMINI_MODELS:
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=prompt_with_instructions,
                    config={
                        "response_mime_type": "application/json",
                        "temperature": 0.2,
                    },
                )
                if resp and resp.text:
                    parsed = json.loads(_clean_json_string(resp.text))
                    logger.info(f"Live Gemini model '{model_name}' generated AI output.")
                    return parsed
            except Exception as e:
                err_str = str(e)
                logger.warning(f"Gemini model '{model_name}' error: {err_str[:160]}")
                if any(code in err_str for code in ("401", "403", "API_KEY_INVALID")):
                    _gemini_open_until = time.time() + 3600
                    all_transient = False
                    break
        if all_transient:
            # Short 45s cooldown when Gemini is temporarily unavailable
            _gemini_open_until = time.time() + 45

    # 2. OpenAI secondary LangChain gateway (with quota circuit breaker)
    if settings.OPENAI_API_KEY and time.time() >= _openai_open_until:
        try:
            chain = _get_openai_chain()
            if chain is not None:
                raw_output = chain.invoke({"input_prompt": prompt_with_instructions})
                parsed = json.loads(_clean_json_string(raw_output))
                logger.info("OpenAI LangChain model generated AI output.")
                return parsed
        except Exception as e:
            err_str = str(e)
            logger.warning(f"OpenAI LangChain invocation failed: {err_str[:160]}")
            if any(code in err_str.lower() for code in ("429", "insufficient_quota", "no credits", "401", "invalid_api_key")):
                _openai_open_until = time.time() + 3600
            else:
                _openai_open_until = time.time() + 60

    # 3. Instant dynamic heuristic engine fallback
    logger.info("Using dynamic role-and-resume tailored heuristic engine.")
    return _heuristic_fallback_response(prompt)


def get_langchain_chat_model():
    """Return a configured LangChain ChatModel instance if OpenAI is enabled and healthy."""
    if settings.OPENAI_API_KEY and time.time() >= _openai_open_until:
        try:
            return ChatOpenAI(
                model="gpt-4o-mini",
                api_key=settings.OPENAI_API_KEY,
                temperature=0.2,
                max_retries=0,
                timeout=8.0,
            )
        except Exception:
            pass
    return None
