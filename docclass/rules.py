"""Deterministic policy/rule engine.

Runs the regex detectors defined in the policy over ALL extracted text (not
just the part sent to the model), validates matches (Luhn, IBAN checksum,
placeholder exclusion), and produces redacted findings. It also provides the
redaction used for reports, logs and - optionally - for content before it is
given to a model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .config import Detector, Policy
from .extraction import Segment
from .textnorm import fold, fold_with_map

MAX_MATCHES_PER_DETECTOR = 10_000
MAX_SAMPLES = 3


# ------------------------------------------------------------------ validators


def luhn_valid(number: str) -> bool:
    digits = [int(c) for c in number if c.isdigit()]
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def iban_valid(value: str) -> bool:
    iban = value.replace(" ", "").upper()
    if not 15 <= len(iban) <= 34 or not iban[:2].isalpha() or not iban[2:4].isdigit():
        return False
    rearranged = iban[4:] + iban[:4]
    try:
        numeric = "".join(str(int(ch, 36)) for ch in rearranged)
    except ValueError:
        return False
    return int(numeric) % 97 == 1


VALIDATORS = {"luhn": luhn_valid, "iban": iban_valid}


# --------------------------------------------------------------------- masking


def mask_value(value: str, style: str, label: str = "secret") -> str:
    if style == "none":
        return value
    if style == "full" or len(value) < 8:
        return f"[REDACTED {label}]"
    if "@" in value:  # e-mail
        local, _, domain = value.partition("@")
        return f"{local[:1]}***@{domain}"
    digits = re.sub(r"\D", "", value)
    tail = digits[-4:] if len(digits) >= 8 else value[-2:]
    return f"[REDACTED {label} ...{tail}]"


@dataclass
class RuleHit:
    rule_id: str
    name: str
    kind: str
    strength: str
    level: str | None
    criterion: str | None
    count: int
    locations: list[str] = field(default_factory=list)
    samples: list[str] = field(default_factory=list)  # always redacted

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "name": self.name,
            "kind": self.kind,
            "strength": self.strength,
            "minimum_level": self.level,
            "criterion": self.criterion,
            "match_count": self.count,
            "locations": self.locations,
            "redacted_samples": self.samples,
        }


class RuleEngine:
    def __init__(self, policy: Policy):
        self.policy = policy
        self._secret_detectors = [d for d in policy.detectors if d.is_secret]

    # ----------------------------------------------------------------- matching

    def _valid_matches(self, det: Detector, text: str):
        for n, m in enumerate(det.regex.finditer(text)):
            if n >= MAX_MATCHES_PER_DETECTOR:
                break
            value = m.group(det.value_group) if det.value_group else m.group(0)
            if value is None:
                continue
            if det.exclude_values and det.exclude_values.fullmatch(value.strip()):
                continue
            if det.validator and not VALIDATORS[det.validator](m.group(0)):
                continue
            yield m, value

    def _redact_match(self, det: Detector, m: re.Match, value: str) -> str:
        label = det.name.lower()
        if det.mask == "none":
            return m.group(0)[:120]
        if det.value_group:
            start, end = m.span(det.value_group)
            whole_start = m.start()
            prefix = m.string[whole_start:start]
            return (prefix + mask_value(value, det.mask, label) + m.string[end : m.end()])[:120]
        return mask_value(m.group(0), det.mask, label)

    def scan(self, segments: list[Segment]) -> list[RuleHit]:
        hits: list[RuleHit] = []
        # Detectors match folded text: Arabic diacritics, letter variants and digits are
        # normalised (textnorm.fold); text without Arabic is unchanged.
        texts = [fold(seg.text) for seg in segments]
        for det in self.policy.detectors:
            count, locations, samples = 0, [], []
            for seg, text in zip(segments, texts):
                found_here = False
                for m, value in self._valid_matches(det, text):
                    count += 1
                    found_here = True
                    if len(samples) < MAX_SAMPLES:
                        sample = self._redact_match(det, m, value)
                        if sample not in samples:
                            samples.append(sample)
                if found_here:
                    locations.append(seg.label)
            if count >= det.count_threshold:
                hits.append(
                    RuleHit(det.id, det.name, det.kind, det.strength, det.level, det.criterion, count, locations, samples)
                )
        return hits

    # ------------------------------------------------------------------ helpers

    def floor_level(self, hits: list[RuleHit]) -> str | None:
        """Hard minimum level implied by STRONG findings."""
        return self.policy.highest(h.level for h in hits if h.strength == "strong" and h.level)

    def moderate_level(self, hits: list[RuleHit]) -> str | None:
        return self.policy.highest(h.level for h in hits if h.strength == "moderate" and h.level and h.kind != "injection")

    @staticmethod
    def injection_hits(hits: list[RuleHit]) -> list[RuleHit]:
        return [h for h in hits if h.kind == "injection"]

    # ---------------------------------------------------------------- redaction

    def redact(self, text: str) -> str:
        """Mask every value matched by a secret detector (passwords, keys,
        card numbers, IDs, e-mails...). Used on anything that leaves the
        process: reports, logs, model input (if enabled), model output."""
        if not text:
            return text
        for det in self._secret_detectors:
            if det.count_threshold > 1:
                continue  # bulk variants duplicate a single-match detector
            text = self._redact_with(det, text)
        return text

    def _redact_with(self, det: Detector, text: str) -> str:
        # Match on the folded text, then cut the matching span out of the ORIGINAL text.
        folded, index = fold_with_map(text)
        pieces, last = [], 0
        for m, value in self._valid_matches(det, folded):
            if det.value_group:
                start, end = m.span(det.value_group)
            else:
                start, end = m.span()
            start, end = index[start], (index[end - 1] + 1 if end > start else index[start])
            if start < last:
                continue
            pieces.append(text[last:start])
            pieces.append(mask_value(value, det.mask, det.name.lower()))
            last = end
        pieces.append(text[last:])
        return "".join(pieces)
