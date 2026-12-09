"""Second-opinion reviewer agent: independence, reconciliation (never lowers), escalation."""

from __future__ import annotations

import csv
import json

import pytest

from docclass.pipeline import ClassificationPipeline
from docclass.providers import MockProvider
from docclass.review import load_report
from docclass.reviewer import run_review

from .conftest import llm_json

TEXT = "Supplier quotes for 2027: Gulf Mills AED 1,640 per tonne, Emirates Grain AED 1,595.\n"


def first_agent(level, criteria):
    return llm_json(classification=level, model_confidence=95, policy_criteria=criteria,
                    reasoning_summary="FIRST-AGENT-REASONING marker text.",
                    evidence=[{"location": "lines 1-1", "criterion_id": criteria[0], "excerpt": "Supplier quotes for 2027", "description": "quotes"},
                              {"location": "lines 1-1", "criterion_id": criteria[0], "excerpt": "Gulf Mills AED 1,640 per tonne", "description": "price"}])


@pytest.fixture()
def classified(tmp_path, settings, policy):
    """Classify one document with a scripted first agent; return (json_path, doc_path)."""

    def _run(first_level, first_criteria, name="quotes.txt", text=TEXT):
        folder = tmp_path / "in"
        folder.mkdir(exist_ok=True)
        doc = folder / name
        doc.write_text(text, encoding="utf-8")
        pipe = ClassificationPipeline(settings, policy, MockProvider(responses={name: first_agent(first_level, first_criteria)}), sleep=lambda _: None)
        res = pipe.run(folder, output_dir=tmp_path / "out")
        return res.json_path, doc

    return _run


def reviewer_says(level, criteria, name="quotes.txt"):
    return MockProvider(responses={name: first_agent(level, criteria).replace("FIRST-AGENT-REASONING", "Reviewer reasoning")})


def test_reviewer_raises_a_lower_first_answer(classified, settings, policy):
    json_path, _ = classified("INTERNAL", ["INT-1"])
    before = load_report(json_path).documents[0]
    report, summary = run_review(json_path, settings, policy, reviewer_says("CONFIDENTIAL", ["CON-2"]), sleep=lambda _: None)
    rec = report.documents[0]
    assert rec.classification == "CONFIDENTIAL" and rec.first_classification == "INTERNAL"
    assert rec.classification_basis == "reviewer_raised"
    assert rec.reviewer_result.verdict == "dispute" and rec.reviewer_result.outcome == "raised"
    assert rec.confidence == before.confidence - 15 and rec.review.level != "none"
    assert summary.raised == 1
    # Reports on disk were updated too (JSON and CSV), and the summary counts follow the new level.
    on_disk = load_report(json_path)
    assert on_disk.documents[0].classification == "CONFIDENTIAL" and on_disk.summary.by_classification["CONFIDENTIAL"] == 1
    rows = list(csv.DictReader((json_path.parent / "classification_results.csv").open(encoding="utf-8-sig")))
    assert rows[0]["Classification"] == "CONFIDENTIAL"


def test_reviewer_never_lowers(classified, settings, policy):
    json_path, _ = classified("CONFIDENTIAL", ["CON-2"])
    report, summary = run_review(json_path, settings, policy, reviewer_says("INTERNAL", ["INT-1"]), sleep=lambda _: None)
    rec = report.documents[0]
    assert rec.classification == "CONFIDENTIAL"
    assert rec.reviewer_result.proposed_classification == "INTERNAL" and rec.reviewer_result.outcome == "higher_kept"
    assert rec.review.level in {"recommended", "required"} and summary.higher_kept == 1


def test_agreement_is_confirmed_without_penalty(classified, settings, policy):
    json_path, _ = classified("CONFIDENTIAL", ["CON-2"])
    before = load_report(json_path).documents[0]
    report, summary = run_review(json_path, settings, policy, reviewer_says("CONFIDENTIAL", ["CON-2"]), sleep=lambda _: None)
    rec = report.documents[0]
    assert rec.reviewer_result.outcome == "confirmed" and summary.confirmed == 1
    assert rec.confidence == before.confidence and rec.review.level == before.review.level


def test_reviewer_does_not_see_the_first_answer(classified, settings, policy):
    json_path, _ = classified("INTERNAL", ["INT-1"])
    provider = reviewer_says("INTERNAL", ["INT-1"])
    run_review(json_path, settings, policy, provider, sleep=lambda _: None)
    sent = json.dumps([c.messages for c in provider.calls]) + json.dumps([c.system for c in provider.calls])
    assert provider.calls and "FIRST-AGENT-REASONING" not in sent   # the first agent's answer never reaches the reviewer


def test_changed_file_is_escalated_not_rejudged(classified, settings, policy):
    json_path, doc = classified("INTERNAL", ["INT-1"])
    doc.write_text(TEXT + "Edited after classification.\n", encoding="utf-8")
    provider = reviewer_says("CLASSIFIED", ["CLS-1"])
    report, summary = run_review(json_path, settings, policy, provider, sleep=lambda _: None)
    rec = report.documents[0]
    assert rec.reviewer_result.verdict == "escalate" and rec.classification == "INTERNAL"
    assert rec.review.required and summary.not_reviewed == 1 and not provider.calls


def test_scope_skips_the_top_level_and_already_reviewed(classified, settings, policy):
    json_path, _ = classified("CLASSIFIED", ["CLS-1"])
    provider = reviewer_says("INTERNAL", ["INT-1"])
    _, summary = run_review(json_path, settings, policy, provider, scope="below_top", sleep=lambda _: None)
    assert summary.reviewed == 0 and summary.skipped == 1 and not provider.calls
    _, summary_all = run_review(json_path, settings, policy, provider, scope="all", sleep=lambda _: None)
    assert summary_all.reviewed == 1
    _, again = run_review(json_path, settings, policy, provider, scope="all", sleep=lambda _: None)
    assert again.reviewed == 0  # each document is reviewed once


def test_reviewer_settings_are_loaded(settings):
    assert settings.reviewer.provider in settings.providers
    assert settings.reviewer.scope in {"below_top", "all"}


def test_flag_mode_keeps_the_level_but_flags_a_higher_opinion(classified, settings, policy):
    json_path, _ = classified("CONFIDENTIAL", ["CON-2"])
    report, summary = run_review(json_path, settings, policy, reviewer_says("CLASSIFIED", ["CLS-1"]),
                                 on_disagreement="flag", sleep=lambda _: None)
    rec = report.documents[0]
    assert rec.classification == "CONFIDENTIAL" and rec.reviewer_result.outcome == "higher_flagged"
    assert rec.reviewer_result.proposed_classification == "CLASSIFIED" and rec.review.level != "none"
    assert summary.higher_flagged == 1 and summary.raised == 0
