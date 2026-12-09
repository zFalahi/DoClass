"""Output schema: one `DocumentRecord` per document, wrapped in a `RunReport`.

This schema is the contract between the classification agent and anything
downstream - report readers, enterprise labeling, and the future independent
reviewer agent (see review.py). Export it with `docclass schema`.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.0"


class ExtractionInfo(BaseModel):
    status: Literal["full", "partial", "unavailable"]
    truncated_for_analysis: bool = False
    characters_extracted: int = 0
    characters_analyzed_by_model: int = 0
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ReviewInfo(BaseModel):
    required: bool
    level: Literal["none", "recommended", "required"]
    reasons: list[str] = Field(default_factory=list)


class ModelInfo(BaseModel):
    provider: str | None = None
    provider_type: str | None = None
    model_id: str | None = None
    external_processing: bool = False
    attempts: int = 0


class EvidenceRef(BaseModel):
    source: Literal["model", "rule"]
    location: str
    criterion_id: str | None = None
    rule_id: str | None = None
    description: str = ""
    excerpt: str | None = None          # redacted
    verified: bool | None = None        # model evidence: excerpt found in the document text


class ReviewerResult(BaseModel):
    """Verdict of an independent reviewer agent (docclass/reviewer.py or an external one)."""

    verdict: Literal["accept", "dispute", "escalate"]
    proposed_classification: str | None = None
    reviewer_confidence: int | None = None
    outcome: str | None = None          # confirmed | raised | higher_kept | not_reviewed (set when reconciled)
    rationale: str
    reviewer_id: str
    reviewer_model: str | None = None
    reviewed_at: str
    policy_version: str


class DocumentRecord(BaseModel):
    document_id: str                       # stable: derived from the normalized path
    file_hash_sha256: str | None
    filename: str
    file_path: str
    relative_path: str
    file_size_bytes: int
    file_modified: str | None
    document_type: str
    document_purpose: str | None = None
    classification: str
    confidence: int = Field(ge=0, le=100)
    confidence_band: Literal["high", "moderate", "low"]
    confidence_factors: list[dict[str, Any]] = Field(default_factory=list)
    classification_basis: str
    first_classification: str | None = None   # the first agent's level, kept when a reviewer changes `classification`
    first_confidence: int | None = None
    model_classification: str | None = None              # the model's own label, before checklist/rule adjustments
    checklist: dict[str, bool] = Field(default_factory=dict)   # the model's yes/no answers to the policy checklist
    checklist_level: str | None = None                   # level implied by those answers
    reasoning_summary: str
    policy_rules_triggered: list[str] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)
    deterministic_findings: list[dict[str, Any]] = Field(default_factory=list)
    sensitive_data_categories: list[str] = Field(default_factory=list)
    prompt_injection_suspected: bool = False
    extraction: ExtractionInfo
    review: ReviewInfo
    processing_status: Literal["classified", "classified_with_errors", "not_classified", "unsupported"]
    processing_errors: list[str] = Field(default_factory=list)
    model: ModelInfo
    policy_version: str
    classified_at: str
    reviewer_result: ReviewerResult | None = None
    # Where the file came from when it was not found in a folder, e.g. an email attachment:
    # {"type": "email", "from": ..., "subject": ..., "received_at": ..., "message_id": ...}
    source: dict[str, Any] | None = None


class RunSummary(BaseModel):
    total_documents: int
    by_classification: dict[str, int]
    review_required: int
    review_recommended: int
    errors: int
    unsupported: int


class RunReport(BaseModel):
    schema_version: str = SCHEMA_VERSION
    run_id: str
    started_at: str
    completed_at: str
    input_folder: str
    recursive: bool
    provider: str
    model_id: str | None
    external_processing: bool
    policy: dict[str, str]
    limits: dict[str, Any]
    summary: RunSummary
    documents: list[DocumentRecord]
    source: dict[str, Any] | None = None   # e.g. {"type": "gmail", "account": ..., "emails": 2}
