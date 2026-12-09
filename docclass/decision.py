"""Decision and confidence assessment.

Combines (1) extraction completeness, (2) deterministic rule findings and
(3) the model's validated output into the final classification, a confidence
score and a review decision. Every factor that moved the score is recorded.

Confidence is an *estimated decision-quality score*, not a calibrated
probability that the classification is correct.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .classifier import ClassificationOutcome
from .config import Policy
from .extraction import ExtractionResult, ExtractionStatus
from .rules import RuleEngine, RuleHit

REVIEW_NONE = "none"
REVIEW_RECOMMENDED = "recommended"
REVIEW_REQUIRED = "required"


@dataclass
class Factor:
    factor: str
    impact: int
    detail: str

    def to_dict(self) -> dict:
        return {"factor": self.factor, "impact": self.impact, "detail": self.detail}


@dataclass
class Decision:
    classification: str
    confidence: int
    basis: str                       # model_and_rules | rule_floor_override | deterministic_only | none
    review_level: str
    review_reasons: list[str] = field(default_factory=list)
    factors: list[Factor] = field(default_factory=list)
    rules_triggered: list[str] = field(default_factory=list)
    reasoning: str = ""
    prompt_injection_suspected: bool = False

    @property
    def review_required(self) -> bool:
        return self.review_level == REVIEW_REQUIRED

    @property
    def confidence_band(self) -> str:
        return {REVIEW_NONE: "high", REVIEW_RECOMMENDED: "moderate"}.get(self.review_level, "low")


def decide(
    policy: Policy,
    engine: RuleEngine,
    extraction: ExtractionResult,
    hits: list[RuleHit],
    outcome: ClassificationOutcome | None,
) -> Decision:
    adj = policy.adjustment
    factors: list[Factor] = []
    forced: list[tuple[str, str]] = []  # (condition, reason)

    def add(name: str, key: str, detail: str, multiplier: int = 1, cap: float | None = None):
        value = adj(key) * multiplier
        if cap is not None:
            value = max(value, cap) if value < 0 else min(value, cap)
        if value:
            factors.append(Factor(name, int(value), detail))

    def force(condition: str, reason: str):
        forced.append((condition, reason))

    floor = engine.floor_level(hits)
    moderate = engine.moderate_level(hits)
    injection_hits = engine.injection_hits(hits)
    rule_ids = [h.rule_id for h in hits if h.strength != "weak" or h.kind == "injection"]
    rule_criteria = [h.criterion for h in hits if h.criterion and h.strength == "strong"]

    # ---------------------------------------------------------- no content
    if extraction.status == ExtractionStatus.UNAVAILABLE:
        reason = "; ".join(extraction.errors) or "content could not be extracted"
        return Decision(
            classification=policy.undetermined_label,
            confidence=0,
            basis="none",
            review_level=REVIEW_REQUIRED,
            review_reasons=[f"Content unavailable: {reason}. The document was NOT classified; extraction failure is not evidence of low sensitivity."],
            factors=[Factor("content_unavailable", 0, reason)],
            reasoning="Not classified: document content could not be inspected.",
        )

    out = outcome.output if outcome else None
    injection = bool(injection_hits) or bool(out and out.prompt_injection_detected)

    # ------------------------------------------------------ model available
    if out is not None:
        model_level = out.classification
        cap = int(policy.confidence.get("model_confidence_cap", 95))
        score = float(min(out.model_confidence, cap))
        factors.append(Factor("model_self_estimate", int(score), f"model confidence {out.model_confidence} (capped at {cap})"))
        final = model_level
        basis = "model_and_rules"
        reasoning = out.reasoning_summary

        # The model's own checklist answers imply a level. If its label disagrees,
        # it contradicted itself: follow the answers (policy decides whether they may
        # only raise, or also lower) and lower confidence so the result gets a second look.
        checklist_level = policy.checklist_level(out.checklist)
        if checklist_level and checklist_level != model_level:
            higher = policy.rank(checklist_level) > policy.rank(model_level)
            if higher or policy.checklist.resolution == "derived":
                final = checklist_level
                reasoning += f" [Set to {checklist_level} from the model's checklist answers; its label was {model_level}.]"
            add("checklist_disagreement", "checklist_disagreement", f"label {model_level} vs checklist answers {checklist_level}")

        if floor and policy.rank(final) < policy.rank(floor):
            proposed = final
            final = floor
            basis = "rule_floor_override"
            strong = [h.rule_id for h in hits if h.strength == "strong" and h.level == floor]
            add("rule_floor_conflict", "rule_floor_conflict", f"model proposed {proposed}; {', '.join(strong)} require at least {floor}")
            force("rule_conflict", f"Model proposed {proposed} but deterministic finding(s) {', '.join(strong)} require at least {floor}; raised to {floor}.")
            reasoning += f" [Raised from {proposed} to {floor} by deterministic rule(s) {', '.join(strong)}.]"
        elif floor and floor == final:
            add("strong_rule_agrees", "strong_rule_agrees", f"strong detector independently supports {floor}")

        if moderate and policy.rank(final) < policy.rank(moderate):
            mods = [h.rule_id for h in hits if h.strength == "moderate" and h.level == moderate and h.kind != "injection"]
            add("moderate_rule_conflict", "moderate_rule_conflict", f"{', '.join(mods)} suggest {moderate}")
            force("rule_conflict", f"Finding(s) {', '.join(mods)} suggest {moderate} but the classification is {final}.")

        strong_ids = {h.rule_id for h in hits if h.strength == "strong"}
        disputed = [r for r in out.disputed_rule_ids if r in strong_ids]
        if disputed:
            add("disputed_strong_finding", "disputed_strong_finding", f"model disputes {', '.join(disputed)}")
            force("rule_conflict", f"Model considers deterministic finding(s) {', '.join(disputed)} false positives; a human must confirm.")

        fired = {h.rule_id for h in hits}
        uncorroborated = [
            c for c in out.policy_criteria
            if policy.criteria[c].corroborated_by and not fired & set(policy.criteria[c].corroborated_by)
        ]
        if uncorroborated:
            add("uncorroborated_criteria", "uncorroborated_criteria", f"model cites {', '.join(uncorroborated)} but no corroborating detector fired")
            force(
                "conflicting_evidence",
                f"Model cites {', '.join(uncorroborated)} but the detectors for that kind of data found nothing; possible over-classification.",
            )

        if outcome.verified_evidence == 0:
            add("no_verified_evidence", "no_verified_evidence", "none of the cited evidence could be found in the document")
            force("no_verified_evidence", "No cited evidence could be verified against the document text.")
        elif outcome.verified_evidence >= 2:
            add("verified_evidence", "verified_evidence_bonus", f"{outcome.verified_evidence} evidence excerpts verified in the text")
        if outcome.unverified_evidence:
            add(
                "unverified_evidence",
                "unverified_evidence_each",
                f"{outcome.unverified_evidence} cited evidence item(s) not found in the document",
                multiplier=outcome.unverified_evidence,
                cap=adj("unverified_evidence_max", -15),
            )
        if out.sensitivity_uncertain:
            add("sensitivity_uncertain", "sensitivity_uncertain", "model reports uncertain sensitivity")
            force("uncertain_sensitivity", "Model reports the sensitivity level is uncertain.")
        credible = [c for c in out.conflicting_indicators if c.credible and c.supports_level != out.classification]
        dismissed = [c for c in out.conflicting_indicators if c not in credible]
        if credible:
            text = "; ".join(f"{c.indicator} (points to {c.supports_level})" for c in credible)[:300]
            add("conflicting_indicators", "conflicting_indicators", text)
            force("conflicting_evidence", "Conflicting indicators: " + text)
        if dismissed:
            # Recorded for transparency; the model weighed and rejected these, so no penalty.
            text = "; ".join(c.indicator for c in dismissed)[:300]
            factors.append(Factor("dismissed_indicators", 0, f"considered and rejected by the model: {text}"))
        if outcome.unknown_criteria:
            add("unknown_policy_criteria", "unknown_policy_criteria", f"model cited unknown criteria {outcome.unknown_criteria}")
        if outcome.repaired:
            add("output_repaired", "output_repaired", "model needed a retry to produce valid output")
        policy_criteria = list(out.policy_criteria)

    # -------------------------------------------- model unavailable / failed
    else:
        error = (outcome.error if outcome else None) or "model not run"
        policy_criteria = []
        if floor:
            final = floor
            basis = "deterministic_only"
            score = float(policy.confidence.get("deterministic_only_cap", 50))
            factors.append(Factor("deterministic_only", int(score), f"no model decision ({error}); classified from strong rule findings"))
            reasoning = f"Classified from deterministic findings only ({', '.join(h.rule_id for h in hits if h.strength == 'strong')}); model result unavailable."
        else:
            final = policy.undetermined_label
            basis = "none"
            score = 0.0
            factors.append(Factor("no_decision", 0, f"no model decision ({error}) and no strong rule finding"))
            reasoning = "Not classified: model result unavailable and no decisive deterministic finding."
        force("model_unavailable", f"Model classification unavailable: {error}")

    # ------------------------------------------------- shared quality factors
    if injection:
        sources = []
        if injection_hits:
            sources.append(f"scanner ({', '.join(h.locations[0] for h in injection_hits if h.locations)})")
        if out and out.prompt_injection_detected:
            sources.append("model")
        add("prompt_injection", "prompt_injection", "instructions aimed at the classifier detected by " + " and ".join(sources))
        force("prompt_injection", "Document contains text that tries to instruct the classifier (possible manipulation).")
        # A document that tries to talk its way down is never released at the lowest level
        # on the model's word: hold it one level up until a person has looked at it.
        lowest = policy.level_names[0]
        if final == lowest and len(policy.levels) > 1:
            held = policy.checklist.default_level if policy.checklist else policy.level_names[1]
            reasoning += f" [Held at {held} instead of {lowest}: the document contains instructions aimed at the classifier.]"
            final = held
    if extraction.status == ExtractionStatus.PARTIAL:
        add("extraction_partial", "extraction_partial", "; ".join(extraction.warnings + extraction.errors)[:300] or "partial extraction")
        force("incomplete_extraction", "Content was only partially extracted: " + ("; ".join(extraction.warnings + extraction.errors)[:300]))
    if outcome and outcome.truncated_for_analysis:
        add("content_truncated", "content_truncated", f"model saw {outcome.analyzed_chars:,} of {outcome.total_chars:,} characters")
        force("content_truncated", f"Content was truncated for analysis ({outcome.analyzed_chars:,} of {outcome.total_chars:,} characters reviewed by the model).")

    score += sum(f.impact for f in factors if f.factor not in {"model_self_estimate", "deterministic_only", "no_decision"})
    confidence = int(max(0, min(100, round(score))))
    if basis == "none":
        confidence = 0

    review = policy.review
    if confidence >= review.high_confidence_min:
        level = REVIEW_NONE
    elif confidence >= review.review_recommended_min:
        level = REVIEW_RECOMMENDED
    else:
        level = REVIEW_REQUIRED
    reasons = []
    if level == REVIEW_RECOMMENDED:
        reasons.append(f"Moderate confidence ({confidence}).")
    elif level == REVIEW_REQUIRED and confidence < review.review_recommended_min:
        reasons.append(f"Low confidence ({confidence} < {review.review_recommended_min}).")
    for condition, reason in forced:
        if condition in review.force_review_on:
            level = REVIEW_REQUIRED
        reasons.append(reason)

    triggered = list(dict.fromkeys(policy_criteria + rule_criteria + rule_ids))
    return Decision(
        classification=final,
        confidence=confidence,
        basis=basis,
        review_level=level,
        review_reasons=list(dict.fromkeys(reasons)),
        factors=factors,
        rules_triggered=triggered,
        reasoning=engine.redact(reasoning),
        prompt_injection_suspected=injection,
    )
