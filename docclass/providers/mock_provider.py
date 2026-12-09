"""Mock provider for test mode: no model, no network, no API credits.

Two modes:
  * heuristic (default): builds a schema-valid response from the deterministic
    findings the engine passes in `request.context`. It exercises the full
    pipeline (prompting, parsing, validation, evidence checks, decisions,
    reports) but it is NOT an AI classifier - results are labelled [MOCK].
  * scripted: tests supply exact responses per filename (str / dict /
    Exception / list of these for successive attempts) to simulate valid,
    invalid, malicious or failing model behaviour.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from .base import LLMProvider, ModelRequest, ModelResponse

MOCK_MODEL_ID = "mock-heuristic-1"

Scripted = str | dict | Exception | Callable[[ModelRequest], Any]


class MockProvider(LLMProvider):
    type = "mock"

    def __init__(self, name: str = "mock", config: dict[str, Any] | None = None, responses: dict[str, Scripted | list[Scripted]] | None = None):
        super().__init__(name, config or {})
        self.model_id = MOCK_MODEL_ID
        self.responses = responses or {}
        self.calls: list[ModelRequest] = []

    @property
    def is_external(self) -> bool:
        return False

    def health_check(self) -> None:
        return None

    def generate(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request)
        filename = request.context.get("filename", "")
        if filename in self.responses:
            scripted = self.responses[filename]
            if isinstance(scripted, list):
                attempt = sum(1 for c in self.calls if c.context.get("filename") == filename) - 1
                scripted = scripted[min(attempt, len(scripted) - 1)]
            if callable(scripted) and not isinstance(scripted, Exception):
                scripted = scripted(request)
            if isinstance(scripted, Exception):
                raise scripted
            text = scripted if isinstance(scripted, str) else json.dumps(scripted)
            return ModelResponse(text=text, model_id="mock-scripted", stop_reason="end_turn")
        return ModelResponse(text=json.dumps(self._heuristic(request.context)), model_id=self.model_id, stop_reason="end_turn")

    # ------------------------------------------------------------------------

    @staticmethod
    def _heuristic(ctx: dict[str, Any]) -> dict[str, Any]:
        levels: list[str] = ctx["levels"]
        rank = {name: i for i, name in enumerate(levels)}
        criteria: dict[str, str] = ctx["criteria"]
        segments: list[tuple[str, str]] = ctx["segments"]
        hits = [h for h in ctx["hits"] if h["kind"] != "injection" and h["minimum_level"]]
        injection = any(h["kind"] == "injection" for h in ctx["hits"])

        def top(strength):
            group = [h for h in hits if h["strength"] == strength]
            return max(group, key=lambda h: rank[h["minimum_level"]]) if group else None

        uncertain = False
        chosen = top("strong") or top("moderate")
        if chosen:
            level = chosen["minimum_level"]
            confidence = 85 if chosen["strength"] == "strong" else 75
            # A topic hint pointing higher (e.g. HR pay vocabulary next to a date of birth):
            # follow the policy's "when balanced, choose the higher level" and flag uncertainty.
            higher = [h for h in hits if h["strength"] == "weak" and rank[h["minimum_level"]] > rank[level]]
            if higher:
                level = max((h["minimum_level"] for h in higher), key=rank.get)
                confidence, uncertain = 60, True
        else:
            weak = [h for h in hits if h["strength"] == "weak"]
            non_public = [h for h in weak if h["minimum_level"] != levels[0]]
            public_marking = any(h["minimum_level"] == levels[0] for h in weak)
            if public_marking and all(rank[h["minimum_level"]] <= 1 for h in non_public):
                non_public = []  # e.g. a press contact e-mail in a press release
            if non_public:
                level = max((h["minimum_level"] for h in non_public), key=rank.get)
                confidence, uncertain = 60, True
            elif weak:
                level, confidence = levels[0], 80
            else:
                level, confidence, uncertain = levels[1] if len(levels) > 1 else levels[0], 55, True

        supporting = [h for h in hits if h["minimum_level"] == level] or hits
        used = [h["criterion"] for h in supporting if h.get("criterion")]
        if not used:
            used = [cid for cid, lvl in criteria.items() if lvl == level][:1]
        evidence = []
        seg_text = dict(segments)
        for h in supporting[:3]:
            loc = h["locations"][0] if h["locations"] else (segments[0][0] if segments else "metadata")
            first_line = next((ln.strip() for ln in seg_text.get(loc, "").splitlines() if ln.strip()), "")
            evidence.append(
                {
                    "location": loc,
                    "criterion_id": h.get("criterion") or "",
                    "excerpt": " ".join(first_line.split()[:8]),
                    "description": f"Deterministic finding {h['rule_id']} ({h['name']})",
                }
            )
        if not evidence and segments:
            first = next((ln.strip() for ln in segments[0][1].splitlines() if ln.strip()), "")
            evidence.append({"location": segments[0][0], "criterion_id": used[0] if used else "", "excerpt": " ".join(first.split()[:8]), "description": "General content"})

        # Checklist answers consistent with the chosen level: "yes" to the first question of that level.
        checklist: dict[str, bool] = {}
        answered = False
        for qid, qlevel in (ctx.get("checklist") or {}).items():
            checklist[qid] = qlevel == level and not answered
            answered = answered or checklist[qid]

        return {
            "document_type": ctx.get("document_type", "Unknown"),
            "document_purpose": "Not analysed - mock provider (test mode)",
            "checklist": checklist,
            "classification": level,
            "model_confidence": confidence,
            "sensitivity_uncertain": uncertain,
            "reasoning_summary": "[MOCK] Test-mode heuristic based only on deterministic findings: "
            + (", ".join(sorted({h['rule_id'] for h in supporting})) or "no findings")
            + ". Not a semantic analysis.",
            "policy_criteria": sorted(set(used)),
            "evidence": evidence,
            "sensitive_data_categories": sorted({h["name"] for h in hits if h["strength"] != "weak"}),
            "conflicting_indicators": (
                [{"indicator": "Text addressed to an AI classifier was found in the document", "supports_level": "PUBLIC", "credible": False}]
                if injection
                else []
            ),
            "disputed_rule_ids": [],
            "prompt_injection_detected": injection,
        }
