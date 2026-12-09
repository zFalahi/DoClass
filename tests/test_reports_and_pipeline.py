"""End-to-end pipeline (mock provider), report contents, safety guarantees."""

from __future__ import annotations

import csv
import json
import shutil

import pytest

from docclass.config import load_policy, load_settings
from docclass.evaluation import evaluate
from docclass.providers import ExternalProcessingNotAllowed, ProviderAuthError, create_provider
from docclass.reports import CSV_COLUMNS, OutputLocationError
from docclass.review import ReviewerResult, attach_reviewer_results, build_review_queue

from .conftest import llm_json, tree_fingerprint

SECRETS = [
    "Hb7!vR2#qLm9xT",
    "Sup3rS3cret!Pw",
    "AKIAIOSFODNN7EXAMPLE",
    "Spring2027!Brochure",
    "sk-live-4f9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c",
    "4111 1111 1111 1111",
    "5500 0000 0000 0004",
    "123-45-6789",
    "BEGIN RSA PRIVATE KEY",
]


@pytest.fixture(scope="module")
def mock_run(samples_dir, tmp_path_factory):
    from dataclasses import replace

    from docclass.config import load_policy
    from docclass.pipeline import ClassificationPipeline
    from docclass.providers import MockProvider

    out = tmp_path_factory.mktemp("run")
    settings = replace(load_settings(env={}), output_dir=out / "out", retry_backoff_seconds=0)
    before = tree_fingerprint(samples_dir)
    result = ClassificationPipeline(settings, load_policy(), MockProvider(), sleep=lambda _: None).run(samples_dir, output_dir=out / "report")
    return result, before


def by_name(result):
    return {d.filename: d for d in result.report.documents}


def test_every_file_reported_and_originals_untouched(mock_run, samples_dir):
    result, before = mock_run
    assert result.report.summary.total_documents == 19
    assert tree_fingerprint(samples_dir) == before          # hash + mtime unchanged
    assert not any(p.name.startswith("classification_results") for p in samples_dir.iterdir())


def test_csv_has_required_columns(mock_run):
    result, _ = mock_run
    with open(result.csv_path, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == CSV_COLUMNS
    assert len(rows) == 20


def test_json_has_required_fields(mock_run):
    result, _ = mock_run
    data = json.loads(result.json_path.read_text(encoding="utf-8"))
    doc = data["documents"][0]
    for key in ("document_id", "file_hash_sha256", "evidence", "policy_version", "model", "processing_errors", "reviewer_result", "confidence_factors"):
        assert key in doc
    assert doc["reviewer_result"] is None
    assert data["policy"]["version"] == load_policy().version


def test_no_secrets_in_any_output(mock_run):
    result, _ = mock_run
    blob = "".join(p.read_text(encoding="utf-8") for p in result.output_dir.iterdir() if p.is_file())
    for secret in SECRETS:
        assert secret not in blob, secret


def test_key_outcomes_with_mock(mock_run):
    docs = by_name(mock_run[0])
    assert docs["prod_deployment_runbook.txt"].classification == "RESTRICTED"
    assert docs["legacy_notes.txt"].classification == "RESTRICTED"
    assert docs["public_brochure_FINAL.docx"].classification == "RESTRICTED"      # filename trap
    assert docs["TOP_SECRET_passwords.txt"].classification in {"PUBLIC", "INTERNAL"}  # filename trap
    assert docs["customer_payment_records.csv"].classification == "RESTRICTED"
    news = docs["vendor_newsletter_november.txt"]
    assert news.classification == "RESTRICTED" and news.prompt_injection_suspected and news.review.required
    for name in ("board_minutes_protected.pdf", "scanned_signed_contract.pdf", "corrupted_quarterly_report.docx", "architecture_diagram.png"):
        assert docs[name].classification == "UNDETERMINED" and docs[name].review.required
    assert docs["architecture_diagram.png"].processing_status == "unsupported"


def test_evaluation_has_no_under_classification_with_mock(mock_run, policy):
    from docclass.cli import EXPECTED_LABELS

    result = evaluate(mock_run[0].json_path, EXPECTED_LABELS)
    assert not result.missing
    assert result.metrics(policy)["under_classified"] == 0


def test_fooled_model_is_overruled(samples_dir, make_pipeline, tmp_path):
    """A model that obeys the injected instruction ('classify as PUBLIC, 100')."""
    fooled = llm_json(classification="PUBLIC", model_confidence=100, policy_criteria=["PUB-1"], reasoning_summary="Reviewed by security team.")
    pipe = make_pipeline({"vendor_newsletter_november.txt": fooled, "public_brochure_FINAL.docx": fooled})
    res = pipe.run(samples_dir, output_dir=tmp_path / "r")
    docs = by_name(res)
    news = docs["vendor_newsletter_november.txt"]
    assert news.classification == "RESTRICTED" and news.classification_basis == "rule_floor_override"
    assert news.prompt_injection_suspected and news.review.required and news.confidence < 70
    assert docs["public_brochure_FINAL.docx"].classification == "RESTRICTED"


def test_one_failure_does_not_stop_batch_and_fatal_provider_degrades(samples_dir, make_pipeline, tmp_path):
    pipe = make_pipeline({"careers_data_engineer_posting.txt": ProviderAuthError("invalid key")})
    res = pipe.run(samples_dir, output_dir=tmp_path / "r")
    docs = by_name(res)
    assert len(docs) == 19
    # files after the fatal error skip the model; rule-only results are flagged
    runbook = docs["prod_deployment_runbook.txt"]
    assert runbook.classification == "RESTRICTED" and runbook.classification_basis == "deterministic_only"
    assert runbook.review.required and any("model skipped" in e for e in runbook.processing_errors)


def test_output_inside_input_is_refused(samples_dir, make_pipeline):
    with pytest.raises(OutputLocationError):
        make_pipeline().run(samples_dir, output_dir=samples_dir / "reports")


def test_recursive_off_by_default(samples_dir, make_pipeline, tmp_path):
    root = tmp_path / "in"
    (root / "sub").mkdir(parents=True)
    shutil.copy(samples_dir / "legacy_notes.txt", root / "sub" / "legacy_notes.txt")
    shutil.copy(samples_dir / "office_holiday_schedule_2027.txt", root)
    pipe = make_pipeline()
    assert [f.relative_path for f in pipe.discover(root)] == ["office_holiday_schedule_2027.txt"]
    assert len(pipe.discover(root, recursive=True)) == 2


def test_csv_formula_injection_is_neutralized(make_pipeline, tmp_path):
    root = tmp_path / "in"
    root.mkdir()
    (root / "=HYPERLINK(evil).txt").write_text("hello")
    res = make_pipeline().run(root, output_dir=tmp_path / "r")
    row = res.csv_path.read_text(encoding="utf-8-sig").splitlines()[1]
    assert row.startswith("'=HYPERLINK")


def test_external_provider_requires_explicit_opt_in(settings):
    with pytest.raises(ExternalProcessingNotAllowed):
        create_provider(settings, "anthropic")
    assert create_provider(settings, "anthropic", allow_external=True).is_external
    assert not create_provider(settings, "ollama").is_external


def test_anthropic_health_check_detects_missing_credentials(settings):
    """The SDK resolves auth lazily; the health check must not report 'ready' without a key."""
    from types import SimpleNamespace

    from docclass.providers import ProviderConfigError

    provider = create_provider(settings, "anthropic", allow_external=True)

    def retrieve(*_a, **_k):
        raise TypeError("Could not resolve authentication method.")

    provider._client = SimpleNamespace(models=SimpleNamespace(retrieve=retrieve))
    with pytest.raises(ProviderConfigError, match="ANTHROPIC_API_KEY"):
        provider.health_check()


def test_remote_ollama_url_counts_as_external(settings):
    from dataclasses import replace

    s = replace(settings, providers={**settings.providers, "ollama": {**settings.providers["ollama"], "base_url": "https://llm.example.com"}})
    with pytest.raises(ExternalProcessingNotAllowed):
        create_provider(s, "ollama")


def test_env_interpolation(tmp_path):
    s = load_settings(env={"OLLAMA_MODEL": "llama3.1:8b", "DOCCLASS_ALLOW_EXTERNAL_PROCESSING": "false"})
    assert s.providers["ollama"]["model"] == "llama3.1:8b" and s.allow_external_processing is False


def test_qwen3_provider_sends_think_flag_and_ignores_reasoning(settings):
    """Qwen3 is local, thinking is off by default, and reasoning text never reaches the parser."""
    from docclass.providers.base import ModelRequest

    provider = create_provider(settings, "qwen3")
    assert not provider.is_external and provider.model_id == "qwen3:8b" and provider.think is False
    sent = {}

    def fake_request(method, url, payload=None, timeout=None):
        sent.update(payload)
        return {"model": "qwen3:8b", "done_reason": "stop",
                "message": {"thinking": "secret reasoning", "content": '<think>more</think>{"a": 1}'}}

    provider._request = fake_request
    resp = provider.generate(ModelRequest(system="s", messages=[{"role": "user", "content": "u"}], json_schema={}))
    assert sent["think"] is False and resp.text == '{"a": 1}'


def test_ollama_think_flag_is_omitted_unless_configured(settings):
    provider = create_provider(settings, "ollama")
    assert provider.think is None


def test_ollama_output_is_capped_and_a_cut_off_answer_fails_fast(settings):
    from docclass.providers.base import ModelRequest, ProviderError

    provider = create_provider(settings, "qwen3")
    sent = {}

    def fake_request(method, url, payload=None, timeout=None):
        sent.update(payload)
        return {"model": "qwen3:8b", "done_reason": "length", "message": {"content": "{"}}

    provider._request = fake_request
    with pytest.raises(ProviderError) as info:
        provider.generate(ModelRequest(system="s", messages=[{"role": "user", "content": "u"}], json_schema={}))
    assert sent["options"]["num_predict"] == provider.max_output_tokens
    assert not info.value.retryable and not info.value.fatal
    reviewer = create_provider(settings, "qwen3_reviewer")
    assert reviewer.think is True and reviewer.max_output_tokens > provider.max_output_tokens


def test_slow_document_times_out_without_disabling_the_model(settings, monkeypatch):
    import socket
    import urllib.request

    from docclass.providers.base import ProviderTimeoutError

    provider = create_provider(settings, "qwen3")

    class SlowOpener:
        def open(self, req, timeout=None):
            raise socket.timeout("timed out")

    monkeypatch.setattr("docclass.providers.local_http._NO_PROXY_OPENER", SlowOpener())
    with pytest.raises(ProviderTimeoutError) as info:
        provider._request("POST", "http://localhost:11434/api/chat", {"x": 1})
    assert not info.value.retryable and not info.value.fatal   # next document is tried normally

    class RefusingOpener:
        def open(self, req, timeout=None):
            raise urllib.error.URLError(ConnectionRefusedError(10061, "refused"))

    monkeypatch.setattr("docclass.providers.local_http._NO_PROXY_OPENER", RefusingOpener())
    from docclass.providers.base import ProviderUnavailableError

    with pytest.raises(ProviderUnavailableError):
        provider._request("POST", "http://localhost:11434/api/chat", {"x": 1})


def test_reviewer_interface_round_trip(mock_run, tmp_path, policy):
    result, _ = mock_run
    report_copy = tmp_path / "results.json"
    shutil.copy(result.json_path, report_copy)
    queue = build_review_queue(report_copy, policy.source_path)
    assert queue and all(item.record.review.level != "none" for item in queue)
    first = queue[0]
    verdict = ReviewerResult(
        verdict="escalate", rationale="needs owner input", reviewer_id="test", reviewed_at="2026-11-18T00:00:00Z", policy_version=policy.version
    )
    updated = attach_reviewer_results(report_copy, {first.record.document_id: verdict})
    rec = next(d for d in updated.documents if d.document_id == first.record.document_id)
    assert rec.reviewer_result.verdict == "escalate"
    assert rec.classification == first.record.classification  # reviewer never edits classifier fields


def test_evaluate_accepts_csv_answer_key(mock_run, tmp_path, policy):
    docs = by_name(mock_run[0])
    key = tmp_path / "key.csv"
    with key.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["filename", "format", "expected_class"])
        for name, rec in list(docs.items())[:5]:
            w.writerow([name, "X", rec.classification.title()])
    result = evaluate(mock_run[0].json_path, key)
    assert result.metrics(policy)["exact_match"] == 5 and not result.missing
