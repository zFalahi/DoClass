from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from docclass.config import load_policy, load_settings
from docclass.pipeline import ClassificationPipeline
from docclass.providers import MockProvider
from docclass.rules import RuleEngine
from docclass.samples import generate_samples


@pytest.fixture(scope="session")
def policy():
    return load_policy()


@pytest.fixture(scope="session")
def engine(policy):
    return RuleEngine(policy)


@pytest.fixture()
def settings(tmp_path):
    # env={} -> ignore the developer's .env / environment so tests are reproducible
    s = load_settings(env={})
    return replace(s, output_dir=tmp_path / "out", retry_backoff_seconds=0)


@pytest.fixture(scope="session")
def samples_dir(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("samples")
    generate_samples(d)
    return d


@pytest.fixture()
def make_pipeline(settings, policy):
    def _make(responses=None, **overrides):
        s = replace(settings, **overrides) if overrides else settings
        return ClassificationPipeline(s, policy, MockProvider(responses=responses), sleep=lambda _: None)

    return _make


def tree_fingerprint(folder: Path) -> dict[str, tuple[str, float]]:
    return {
        p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime)
        for p in sorted(folder.iterdir())
        if p.is_file()
    }


def llm_json(**overrides) -> str:
    """A valid model response; override fields per test."""
    base = {
        "document_type": "Test document",
        "document_purpose": "Testing",
        "classification": "INTERNAL",
        "model_confidence": 88,
        "sensitivity_uncertain": False,
        "reasoning_summary": "Routine internal content.",
        "policy_criteria": ["INT-1"],
        "evidence": [],
        "sensitive_data_categories": [],
        "conflicting_indicators": [],
        "disputed_rule_ids": [],
        "prompt_injection_detected": False,
    }
    base.update(overrides)
    if "checklist" not in overrides:
        base["checklist"] = consistent_checklist(str(base["classification"]))
    return json.dumps(base)


def consistent_checklist(level: str) -> dict[str, bool]:
    """Checklist answers that agree with `level` (yes to the first question of that level)."""
    from docclass.config import load_policy

    policy = load_policy()
    answers, answered = {}, False
    for q in policy.checklist.questions if policy.checklist else []:
        answers[q.id] = q.level == level.strip().upper() and not answered
        answered = answered or answers[q.id]
    return answers
