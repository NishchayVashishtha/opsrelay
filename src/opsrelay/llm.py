"""Provider-agnostic LLM and Embedding factory with retry, token/cost tracking, and mock mode."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from opsrelay.config import Settings, get_settings
from opsrelay.schemas import Domain, TriageResult, UserRole

T = TypeVar("T", bound=BaseModel)

# Approximate USD per 1M tokens (input, output) for cost telemetry
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.5-flash": (0.15, 0.60),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-1.5-flash": (0.075, 0.30),
    "gemini-1.5-pro": (1.25, 5.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "mock": (0.0, 0.0),
}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate USD cost for a model call given token counts."""
    in_rate, out_rate = MODEL_PRICING_PER_1M.get(model, (0.20, 0.80))
    return round((input_tokens / 1_000_000) * in_rate + (output_tokens / 1_000_000) * out_rate, 6)


def approx_token_count(text: str) -> int:
    """Lightweight deterministic token estimator (~4 chars per token)."""
    if not text:
        return 0
    return max(1, len(text) // 4)


@dataclass
class LLMResponse:
    content: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    estimated_cost_usd: float
    provider: str
    model: str


class BaseEmbedder(ABC):
    """Abstract embedding interface for ChromaDB indexing and querying."""

    @abstractmethod
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of document texts."""

    @abstractmethod
    def embed_query(self, text: str) -> list[float]:
        """Embed a single query string."""


class DeterministicMockEmbedder(BaseEmbedder):
    """Offline deterministic 128-dim L2-normalized hash embedder for tests and CI.

    Uses word and character-ngram SHA-256 hashing so semantically overlapping
    enterprise terms produce meaningful cosine similarity without network calls.
    """

    def __init__(self, dims: int = 128) -> None:
        self.dims = dims

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dims
        tokens = re.findall(r"[a-z0-9_]+", text.lower())
        if not tokens:
            vec[0] = 1.0
            return vec

        features: list[tuple[str, float]] = []
        for tok in tokens:
            features.append((f"w:{tok}", 2.0))
            if len(tok) >= 4:
                for idx in range(len(tok) - 3):
                    features.append((f"g:{tok[idx : idx + 4]}", 0.5))

        for feat, weight in features:
            digest = hashlib.sha256(feat.encode("utf-8")).digest()
            bucket = int.from_bytes(digest[:4], "little") % self.dims
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[bucket] += sign * weight

        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed_one(text)


class LangChainEmbedderWrapper(BaseEmbedder):
    """Wraps a LangChain Embeddings instance with retry/backoff."""

    def __init__(self, lc_embedder: Any) -> None:
        self._embedder = lc_embedder

    def _fallback_embed(self, fn_name: str, arg: Any) -> Any:
        import logging

        logging.getLogger(__name__).warning(
            "Remote embedder failed in %s; falling back to DeterministicMockEmbedder.",
            fn_name,
        )
        fb = DeterministicMockEmbedder()
        return getattr(fb, fn_name)(arg)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        try:
            return self._call_embed_documents(texts)
        except Exception:
            return self._fallback_embed("embed_documents", texts)

    def embed_query(self, text: str) -> list[float]:
        try:
            return self._call_embed_query(text)
        except Exception:
            return self._fallback_embed("embed_query", text)

    @retry(
        stop=stop_after_attempt(2),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=2),
        retry=retry_if_exception_type(Exception),
        reraise=True,
    )
    def _call_embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embedder.embed_documents(texts)

    @retry(
        stop=stop_after_attempt(2),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=2),
        retry=retry_if_exception_type(Exception),
        reraise=True,
    )
    def _call_embed_query(self, text: str) -> list[float]:
        return self._embedder.embed_query(text)


class BaseLLMClient(ABC):
    """Abstract LLM interface supporting text generation and structured Pydantic output."""

    provider: str = "base"
    model: str = "base"

    @abstractmethod
    def generate(self, system_prompt: str, user_prompt: str) -> LLMResponse:
        """Generate a text response."""

    @abstractmethod
    def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
    ) -> tuple[T, LLMResponse]:
        """Generate a response conforming to a Pydantic schema."""


class MockLLMClient(BaseLLMClient):
    """Deterministic offline LLM for pytest, CI, and zero-key local demos."""

    provider = "mock"
    model = "mock-opsrelay-v1"

    def generate(self, system_prompt: str, user_prompt: str) -> LLMResponse:
        start = time.perf_counter()
        citation_tags = re.findall(
            r"\[[a-zA-Z0-9_-]+:[a-zA-Z0-9_.-]+:[a-zA-Z0-9_-]+\]", user_prompt
        )
        unique_tags = [
            t
            for t in dict.fromkeys(citation_tags)
            if t != "[doc_id:section:chunk_id]"
        ]

        if not unique_tags or "NO_RELEVANT_CHUNKS" in user_prompt:
            content = (
                "Insufficient policy evidence was found in Northbridge Systems internal "
                "documentation to answer this request reliably. Please escalate to the "
                "appropriate department owner for human review."
            )
        else:
            top_tags = " ".join(unique_tags[:3])
            content = (
                f"Based on Northbridge Systems internal policy {top_tags}, the request has "
                f"been evaluated against departmental governance, licensing, and compliance "
                f"standards. All recommended actions follow least-privilege and approval controls."
            )

        in_tok = approx_token_count(system_prompt + user_prompt)
        out_tok = approx_token_count(content)
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return LLMResponse(
            content=content,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=latency_ms,
            estimated_cost_usd=0.0,
            provider=self.provider,
            model=self.model,
        )

    def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
    ) -> tuple[T, LLMResponse]:
        start = time.perf_counter()
        if schema is TriageResult:
            parsed = self._deterministic_triage(user_prompt)
        else:
            parsed = schema.model_validate({})

        serialized = parsed.model_dump_json()
        in_tok = approx_token_count(system_prompt + user_prompt)
        out_tok = approx_token_count(serialized)
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return parsed, LLMResponse(
            content=serialized,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=latency_ms,
            estimated_cost_usd=0.0,
            provider=self.provider,
            model=self.model,
        )

    def _deterministic_triage(self, text: str) -> TriageResult:
        low = text.lower()
        domains: list[Domain] = []

        def _has_word(kw: str) -> bool:
            return re.search(rf"\b{re.escape(kw)}\b", low) is not None

        if any(
            k in low
            for k in (
                "onboard",
                "new hire",
                "newhire",
                "welcome",
                "checklist",
                "orientation",
                "training",
                "day 1",
                "start date",
            )
        ):
            domains.append(Domain.HR_ONBOARDING)

        if any(
            k in low
            for k in (
                "license",
                "m365",
                "github",
                "figma",
                "copilot",
                "power bi",
                "admin",
                "access",
                "laptop",
                "reclaim",
                "stale",
                "unused seat",
                "database",
            )
        ) or any(_has_word(k) for k in ("e3", "e5", "mfa", "sso", "vpn")):
            domains.append(Domain.IT_ACCESS_LICENSING)

        if any(
            k in low
            for k in (
                "budget",
                "procure",
                "purchase",
                "expense",
                "vendor",
                "invoice",
                "spend",
                "cost",
                "approval tier",
                "cfo",
                "shadowcloud",
                "quickdrop",
                "freevpn",
                "$",
            )
        ):
            domains.append(Domain.FINANCE_COMPLIANCE)

        if any(
            k in low
            for k in (
                "sev1",
                "breach",
                "emergency access",
                "break-glass",
                "incident",
                "global admin",
                "exfiltrat",
            )
        ):
            if Domain.SECURITY_ESCALATION not in domains:
                domains.append(Domain.SECURITY_ESCALATION)

        if not domains:
            domains = [Domain.GENERAL_POLICY]

        # Extract dollar amount if present
        cost = 0.0
        cost_matches = re.findall(r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)", text)
        if cost_matches:
            cost = max(float(m.replace(",", "")) for m in cost_matches)
        elif "m365 e5" in low or _has_word("e5"):
            cost = 57.0
        elif "figma" in low:
            cost = 45.0
        elif "m365 e3" in low or _has_word("e3"):
            cost = 36.0
        elif "copilot" in low:
            cost = 30.0
        elif "github" in low:
            cost = 21.0

        role = UserRole.EMPLOYEE
        if "contractor" in low:
            role = UserRole.CONTRACTOR
        elif "director" in low:
            role = UserRole.DIRECTOR
        elif "manager" in low:
            role = UserRole.MANAGER
        elif "it admin" in low or "it_admin" in low:
            role = UserRole.IT_ADMIN

        requires_write = any(
            _has_word(k)
            for k in (
                "onboard",
                "onboarding",
                "provision",
                "provisions",
                "assign",
                "assigns",
                "grant",
                "grants",
                "create",
                "creates",
                "approve",
                "approves",
                "purchase",
                "purchases",
                "buy",
                "buys",
                "reclaim",
                "reclaims",
                "request",
                "requests",
                "need",
                "needs",
                "setup",
            )
        ) or ("set up" in low)
        # Pure policy / audit questions are read-only
        if re.match(
            r"^\s*(what|how|when|where|who|which|explain|summarize|tell me|check for|find|list)\b",
            low,
        ):
            if not any(_has_word(k) for k in ("provision", "assign", "grant", "onboard", "reclaim", "approve")):
                requires_write = False

        urgency: str = "MEDIUM"
        if any(k in low for k in ("urgent", "sev1", "emergency", "immediately", "asap")):
            urgency = "HIGH"
        elif not requires_write:
            urgency = "LOW"

        req_type = "multi_department_workflow" if len(domains) > 1 else domains[0].value.lower()
        return TriageResult(
            domains=domains,
            request_type=req_type,
            urgency=urgency,  # type: ignore[arg-type]
            requester_role=role,
            estimated_cost_usd=cost,
            requires_write_action=requires_write,
            confidence=0.92,
            reasoning=f"Deterministic mock triage matched domains {[d.value for d in domains]}.",
        )


class LangChainLLMClient(BaseLLMClient):
    """Wraps LangChain chat models (Gemini, Azure OpenAI, OpenAI) with retry and telemetry."""

    def __init__(self, chat_model: Any, provider: str, model: str) -> None:
        self._chat = chat_model
        self.provider = provider
        self.model = model

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.8, min=1, max=8),
        retry=retry_if_exception_type(Exception),
        reraise=True,
    )
    def generate(self, system_prompt: str, user_prompt: str) -> LLMResponse:
        from langchain_core.messages import HumanMessage, SystemMessage

        start = time.perf_counter()
        msg = self._chat.invoke(
            [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
        )
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        if isinstance(msg.content, str):
            content = msg.content
        elif isinstance(msg.content, list):
            parts: list[str] = []
            for block in msg.content:
                if isinstance(block, dict):
                    if block.get("type") != "thinking" and isinstance(block.get("text"), str):
                        parts.append(block["text"])
                elif isinstance(block, str):
                    parts.append(block)
            content = "\n".join(parts) if parts else json.dumps(msg.content)
        else:
            content = json.dumps(msg.content)
        in_tok, out_tok = self._extract_tokens(msg, system_prompt + user_prompt, content)
        return LLMResponse(
            content=content,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=latency_ms,
            estimated_cost_usd=estimate_cost_usd(self.model, in_tok, out_tok),
            provider=self.provider,
            model=self.model,
        )

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.8, min=1, max=8),
        retry=retry_if_exception_type(Exception),
        reraise=True,
    )
    def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
    ) -> tuple[T, LLMResponse]:
        from langchain_core.messages import HumanMessage, SystemMessage

        start = time.perf_counter()
        structured = self._chat.with_structured_output(schema)
        result = structured.invoke(
            [SystemMessage(content=system_prompt), HumanMessage(content=user_prompt)]
        )
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        if not isinstance(result, schema):
            result = schema.model_validate(result)
        serialized = result.model_dump_json()
        in_tok = approx_token_count(system_prompt + user_prompt)
        out_tok = approx_token_count(serialized)
        return result, LLMResponse(
            content=serialized,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=latency_ms,
            estimated_cost_usd=estimate_cost_usd(self.model, in_tok, out_tok),
            provider=self.provider,
            model=self.model,
        )

    @staticmethod
    def _extract_tokens(msg: Any, prompt_text: str, output_text: str) -> tuple[int, int]:
        usage = getattr(msg, "usage_metadata", None) or {}
        if isinstance(usage, dict) and ("input_tokens" in usage or "output_tokens" in usage):
            return int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
        return approx_token_count(prompt_text), approx_token_count(output_text)


def get_llm_client(settings: Settings | None = None) -> BaseLLMClient:
    """Instantiate the configured LLM client (defaults to mock if key is missing)."""
    cfg = settings or get_settings()
    provider = cfg.llm_provider

    if provider == "gemini" and cfg.gemini_api_key:
        from langchain_google_genai import ChatGoogleGenerativeAI

        kwargs: dict[str, Any] = {
            "model": cfg.llm_model,
            "google_api_key": cfg.gemini_api_key,
        }
        if not cfg.llm_model.startswith("gemini-3"):
            kwargs["temperature"] = 0.1
        chat = ChatGoogleGenerativeAI(**kwargs)
        return LangChainLLMClient(chat, provider="gemini", model=cfg.llm_model)

    if provider == "azure_openai" and cfg.azure_openai_api_key and cfg.azure_openai_endpoint:
        from langchain_openai import AzureChatOpenAI

        chat = AzureChatOpenAI(
            azure_endpoint=cfg.azure_openai_endpoint,
            api_key=cfg.azure_openai_api_key,
            azure_deployment=cfg.azure_openai_deployment,
            api_version=cfg.azure_openai_api_version,
            temperature=0.1,
        )
        return LangChainLLMClient(
            chat,
            provider="azure_openai",
            model=cfg.azure_openai_deployment or "gpt-4o-mini",
        )

    if provider == "openai" and cfg.openai_api_key:
        from langchain_openai import ChatOpenAI

        chat = ChatOpenAI(
            model=cfg.openai_model,
            api_key=cfg.openai_api_key,
            temperature=0.1,
        )
        return LangChainLLMClient(chat, provider="openai", model=cfg.openai_model)

    return MockLLMClient()


def get_embedder(settings: Settings | None = None) -> BaseEmbedder:
    """Instantiate the configured embedder (deterministic offline fallback in mock mode)."""
    cfg = settings or get_settings()
    if cfg.embedding_model.strip().lower() in ("", "local", "mock", "deterministic"):
        return DeterministicMockEmbedder()
    provider = cfg.llm_provider

    if provider == "gemini" and cfg.gemini_api_key:
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        return LangChainEmbedderWrapper(
            GoogleGenerativeAIEmbeddings(
                model=cfg.embedding_model,
                google_api_key=cfg.gemini_api_key,
            )
        )

    if (
        provider == "azure_openai"
        and cfg.azure_openai_api_key
        and cfg.azure_openai_endpoint
        and cfg.azure_openai_embedding_deployment
    ):
        from langchain_openai import AzureOpenAIEmbeddings

        return LangChainEmbedderWrapper(
            AzureOpenAIEmbeddings(
                azure_endpoint=cfg.azure_openai_endpoint,
                api_key=cfg.azure_openai_api_key,
                azure_deployment=cfg.azure_openai_embedding_deployment,
                api_version=cfg.azure_openai_api_version,
            )
        )

    if provider == "openai" and cfg.openai_api_key:
        from langchain_openai import OpenAIEmbeddings

        return LangChainEmbedderWrapper(
            OpenAIEmbeddings(
                model=cfg.openai_embedding_model,
                api_key=cfg.openai_api_key,
            )
        )

    return DeterministicMockEmbedder()
