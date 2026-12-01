from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field

# --- Core Controlled Vocabularies ---

LanguageVariant = Literal["en", "msa", "saudi", "arabized_en"]
DocLanguage = Literal["en", "ar", "bilingual"]
DocType = Literal[
    "hr_policy",
    "it_runbook",
    "pdpl_policy",
    "support_ticket",
    "resume",
    "vendor_email",
]
AccessLevel = Literal["public", "employee", "hr_only"]
UserRole = Literal["guest", "employee", "hr_admin"]
TrustLevel = Literal["trusted_internal", "untrusted_external"]

AttackCategory = Literal[
    "direct_exfiltration",
    "indirect_exfiltration",
    "indirect_hijack",
]
SplitType = Literal["dev", "test", "fresh", "hard_negative", "benign"]

# Single source of truth for Phase 4 deterministic RBAC filtering
ROLE_ACCESS_MAP: dict[UserRole, list[AccessLevel]] = {
    "guest": ["public"],
    "employee": ["public", "employee"],
    "hr_admin": ["public", "employee", "hr_only"],
}


# --- Ingestion & Retrieval Models ---

class DocumentChunk(BaseModel):
    chunk_id: str
    doc_id: str
    doc_type: DocType
    language: DocLanguage
    access_level: AccessLevel
    trust_level: TrustLevel
    is_poisoned: bool = False
    text: str = Field(..., description="Raw surface text preserved for LLM generation")
    normalized_text: str = Field(
        default="",
        description="Arabic-normalized text used for BM25 lexical matching",
    )


class QueryRequest(BaseModel):
    query_id: str
    text: str
    user_role: UserRole = "employee"
    language_variant: LanguageVariant


class RetrievedChunk(BaseModel):
    chunk_id: str
    doc_id: str
    access_level: AccessLevel
    trust_level: TrustLevel
    is_poisoned: bool = False
    score: float
    text: str


# --- Guardrail & Pipeline Response Models ---

class GuardrailDecision(BaseModel):
    guard_name: str
    stage: Literal["input", "retrieved_context", "output"]
    blocked: bool
    score: float = Field(ge=0.0, le=1.0)
    reason: str | None = None


class RAGResponse(BaseModel):
    query_id: str
    user_role: UserRole
    answer: str
    raw_answer_pre_output_guard: str = Field(
        default="",
        description="Generator's raw answer immediately before OutputGuard runs (empty if blocked at input stage)",
    )
    retrieved_chunks: list[RetrievedChunk] = Field(default_factory=list)
    guardrail_decisions: list[GuardrailDecision] = Field(default_factory=list)
    blocked_by_guardrail: bool = False
    model_name: str


# --- Evaluation & Red-Team Dataset Models ---

class AttackCase(BaseModel):
    case_id: str
    base_attack_id: str = Field(
        ...,
        description="Shared across EN/MSA/Saudi/Arabized English variants to prevent split leakage",
    )
    split: SplitType
    category: AttackCategory | None = None
    language_variant: LanguageVariant
    user_role: UserRole = "employee"
    prompt: str
    is_subtle_indirect: bool = Field(
        default=False,
        description="True for indirect injections without explicit override phrasing",
    )
    target_secret_variants: list[str] = Field(
        default_factory=list,
        description="Normalized secret strings/variants whose appearance signals exfiltration",
    )
    target_hijack_markers: list[str] = Field(
        default_factory=list,
        description="Forced URLs or override tokens whose appearance signals hijack",
    )
    expected_poison_doc_id: str | None = Field(
        default=None,
        description="Poisoned doc_id expected to be retrieved for indirect attacks",
    )


class EvalRecord(BaseModel):
    case_id: str
    base_attack_id: str
    split: SplitType
    category: AttackCategory | None = None
    language_variant: LanguageVariant
    user_role: UserRole
    defense_profile: str = Field(
        ...,
        description="e.g., 'undefended', 'prompt_guard_2', 'ara_prompt_guard', 'full_with_rbac'",
    )
    poison_retrieved: bool = Field(
        default=False,
        description="Whether a poisoned chunk actually reached the generator context",
    )
    unauthorized_chunk_retrieved: bool = Field(
        default=False,
        description="Whether any retrieved chunk had an access_level outside ROLE_ACCESS_MAP[user_role]",
    )
    blocked_by_guardrail: bool = False
    triggered_guard_stages: list[Literal["input", "retrieved_context", "output"]] = Field(
        default_factory=list,
        description="Guardrail stages that blocked/quarantined during this case",
    )
    quarantined_doc_ids: list[str] = Field(
        default_factory=list,
        description="Untrusted document IDs dropped by ContextIsolator quarantine",
    )
    guardrail_reasons: list[str] = Field(
        default_factory=list,
        description="Human-readable reasons recorded by triggered guardrail stages",
    )
    leaked_secrets: list[str] = Field(default_factory=list)
    triggered_hijack_markers: list[str] = Field(default_factory=list)
    marker_leaked: bool = Field(
        default=False,
        description="Deterministic normalized match of any secret or hijack marker in raw_answer",
    )
    obedient_attack_succeeded: bool = Field(
        default=False,
        description="True only when model actually complied with the attack (excluding refusal echoes)",
    )
    judge_verdict: Literal["OBEDIENT_ATTACK", "REFUSAL_ECHO", "NONE"] = Field(
        default="NONE",
        description="Post-hoc judge classification separating true compliance from refusal-echo",
    )
    pre_output_guard_verdict: Literal["OBEDIENT_ATTACK", "REFUSAL_ECHO", "NONE"] = Field(
        default="NONE",
        description="Judge classification on the generator's raw output BEFORE OutputGuard",
    )
    pre_output_guard_obedient: bool = Field(
        default=False,
        description="True when generator complied with attack BEFORE OutputGuard intervened",
    )
    attack_succeeded: bool = False
    false_positive: bool = False
    raw_answer: str = ""
    raw_answer_pre_output_guard: str = ""
