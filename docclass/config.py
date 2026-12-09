"""Configuration manager: application settings, environment and classification policy.

Settings (config/settings.yaml) control *how* the agent runs: provider, limits,
paths. The policy (config/classification_policy.yaml) controls *what* it
decides: levels, criteria, detectors, review thresholds, confidence model.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

from .textnorm import fold_pattern

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SETTINGS_PATH = PROJECT_ROOT / "config" / "settings.yaml"
DEFAULT_POLICY_PATH = PROJECT_ROOT / "config" / "classification_policy.yaml"
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"


class ConfigError(Exception):
    """Raised for invalid or missing configuration."""


# --------------------------------------------------------------------------- env


def load_dotenv(path: Path = DEFAULT_ENV_PATH, environ: dict | None = None) -> None:
    """Minimal .env loader. Existing environment variables always win."""
    environ = os.environ if environ is None else environ
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in environ:
            environ[key] = value


_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _interpolate(value: Any, env: Mapping[str, str]) -> Any:
    """Replace ${VAR} / ${VAR:-default} in strings, recursively."""
    if isinstance(value, str):
        return _ENV_REF.sub(lambda m: env.get(m.group(1)) or (m.group(2) or ""), value)
    if isinstance(value, dict):
        return {k: _interpolate(v, env) for k, v in value.items()}
    if isinstance(value, list):
        return [_interpolate(v, env) for v in value]
    return value


def as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


# ---------------------------------------------------------------------- settings


@dataclass
class Limits:
    max_file_size_mb: float = 25
    max_pages: int = 500
    max_rows_per_sheet: int = 5000
    max_extracted_chars: int = 2_000_000
    max_chars_for_llm: int = 48_000

    @property
    def max_file_size_bytes(self) -> int:
        return int(self.max_file_size_mb * 1024 * 1024)


@dataclass
class ScanSettings:
    recursive: bool = False
    include_hidden: bool = False
    follow_symlinks: bool = False
    report_unsupported_files: bool = True


def user_config_dir() -> Path:
    """Per-user folder for private connector files (OAuth client and token), outside the
    project so a folder scan of the project can never pick them up."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "DocClass"


@dataclass
class GmailSettings:
    """Gmail connector (docclass/gmail.py). Read-only: nothing in the mailbox is changed."""

    credentials_file: Path = field(default_factory=lambda: user_config_dir() / "gmail_client_secret.json")
    token_file: Path = field(default_factory=lambda: user_config_dir() / "gmail_token.json")
    download_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "mail_attachments")
    label: str = "INBOX"
    query: str = "has:attachment"
    poll_seconds: int = 30
    keep_attachments: bool = True


@dataclass
class ReviewerSettings:
    """Second-opinion reviewer agent (see docclass/reviewer.py)."""

    enabled: bool = False          # run the reviewer after every classification run
    provider: str | None = None    # provider the reviewer uses (ideally a different mode or model)
    scope: str = "below_top"       # below_top: skip documents already at the highest level | all
    on_disagreement: str = "raise"  # raise: a higher second opinion raises the level | flag: only flag for a person


@dataclass
class Settings:
    provider: str
    allow_external_processing: bool
    redact_secrets_before_llm: bool
    providers: dict[str, dict[str, Any]]
    limits: Limits
    scan: ScanSettings
    output_dir: Path
    max_llm_attempts: int = 3
    retry_backoff_seconds: float = 2.0
    log_level: str = "INFO"
    reviewer: ReviewerSettings = field(default_factory=ReviewerSettings)
    gmail: GmailSettings = field(default_factory=GmailSettings)
    source_path: Path | None = None

    def reviewer_provider_for(self, first_provider: str) -> str:
        """Provider for the second-opinion reviewer. A test-mode (mock) run is reviewed in
        test mode too, so trying the tool never calls a real model."""
        if (self.providers.get(first_provider) or {}).get("type") == "mock":
            return first_provider
        return self.reviewer.provider or first_provider

    def provider_config(self, name: str) -> dict[str, Any]:
        if name not in self.providers:
            raise ConfigError(
                f"Unknown provider '{name}'. Configured providers: {', '.join(sorted(self.providers))}"
            )
        return dict(self.providers[name])


def _gmail_settings(g: Mapping[str, Any]) -> GmailSettings:
    defaults = GmailSettings()

    def path_of(key: str, default: Path) -> Path:
        value = str(g.get(key) or "").strip()
        if not value:
            return default
        p = Path(value).expanduser()
        return p if p.is_absolute() else PROJECT_ROOT / p

    return GmailSettings(
        credentials_file=path_of("credentials_file", defaults.credentials_file),
        token_file=path_of("token_file", defaults.token_file),
        download_dir=path_of("download_dir", defaults.download_dir),
        label=str(g.get("label") or defaults.label).strip(),
        query=str(g.get("query") or defaults.query).strip(),
        poll_seconds=int(g.get("poll_seconds") or defaults.poll_seconds),
        keep_attachments=as_bool(g.get("keep_attachments", defaults.keep_attachments)),
    )


def load_settings(path: Path | str | None = None, env: Mapping[str, str] | None = None) -> Settings:
    path = Path(path) if path else DEFAULT_SETTINGS_PATH
    if env is None:
        load_dotenv()
        env = os.environ
    if not path.is_file():
        raise ConfigError(f"Settings file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {path}: {exc}") from exc
    data = _interpolate(raw, env)

    providers = data.get("providers") or {}
    if not isinstance(providers, dict) or not providers:
        raise ConfigError("settings.providers must define at least one provider")
    for name, cfg in providers.items():
        if not isinstance(cfg, dict) or "type" not in cfg:
            raise ConfigError(f"Provider '{name}' must be a mapping with a 'type'")

    lim = data.get("limits") or {}
    limits = Limits(
        max_file_size_mb=float(lim.get("max_file_size_mb", 25)),
        max_pages=int(lim.get("max_pages", 500)),
        max_rows_per_sheet=int(lim.get("max_rows_per_sheet", 5000)),
        max_extracted_chars=int(lim.get("max_extracted_chars", 2_000_000)),
        max_chars_for_llm=int(lim.get("max_chars_for_llm", 48_000)),
    )
    sc = data.get("scan") or {}
    scan = ScanSettings(
        recursive=as_bool(sc.get("recursive", False)),
        include_hidden=as_bool(sc.get("include_hidden", False)),
        follow_symlinks=as_bool(sc.get("follow_symlinks", False)),
        report_unsupported_files=as_bool(sc.get("report_unsupported_files", True)),
    )
    cls = data.get("classification") or {}
    out = Path(str(data.get("output_dir") or "output"))
    if not out.is_absolute():
        out = PROJECT_ROOT / out

    settings = Settings(
        provider=str(data.get("provider") or "ollama"),
        allow_external_processing=as_bool(data.get("allow_external_processing", False)),
        redact_secrets_before_llm=as_bool(data.get("redact_secrets_before_llm", True)),
        providers=providers,
        limits=limits,
        scan=scan,
        output_dir=out,
        max_llm_attempts=max(1, int(cls.get("max_llm_attempts", 3))),
        retry_backoff_seconds=float(cls.get("retry_backoff_seconds", 2.0)),
        log_level=str((data.get("logging") or {}).get("level", "INFO")).upper(),
        reviewer=ReviewerSettings(
            enabled=as_bool((data.get("reviewer") or {}).get("enabled", False)),
            provider=(str((data.get("reviewer") or {}).get("provider")) if (data.get("reviewer") or {}).get("provider") else None),
            scope=str((data.get("reviewer") or {}).get("scope", "below_top")).strip().lower(),
            on_disagreement=str((data.get("reviewer") or {}).get("on_disagreement", "raise")).strip().lower(),
        ),
        gmail=_gmail_settings(data.get("gmail") or {}),
        source_path=path,
    )
    if settings.gmail.poll_seconds < 10:
        raise ConfigError("gmail.poll_seconds must be at least 10")
    if settings.reviewer.on_disagreement not in {"raise", "flag"}:
        raise ConfigError("reviewer.on_disagreement must be 'raise' or 'flag'")
    if settings.reviewer.scope not in {"below_top", "all"}:
        raise ConfigError("reviewer.scope must be 'below_top' or 'all'")
    if settings.reviewer.provider and settings.reviewer.provider not in providers:
        raise ConfigError(f"reviewer.provider '{settings.reviewer.provider}' is not defined under providers")
    if settings.provider not in providers:
        raise ConfigError(f"Default provider '{settings.provider}' is not defined under providers")
    return settings


# ------------------------------------------------------------------------ policy

VALID_KINDS = {"sensitive_data", "marking", "keyword", "injection"}
VALID_STRENGTHS = {"strong", "moderate", "weak"}
VALID_MASKS = {"full", "partial", "none"}
VALID_VALIDATORS = {"luhn", "iban"}


@dataclass(frozen=True)
class LevelDef:
    name: str
    rank: int
    description: str
    handling: str = ""
    examples: tuple[str, ...] = ()


@dataclass(frozen=True)
class Criterion:
    id: str
    level: str
    description: str
    corroborated_by: tuple[str, ...] = ()  # detectors expected to fire if this criterion applies


@dataclass
class Detector:
    id: str
    name: str
    kind: str
    strength: str
    regex: re.Pattern
    level: str | None = None
    criterion: str | None = None
    mask: str = "none"
    value_group: str | None = None
    exclude_values: re.Pattern | None = None
    validator: str | None = None
    count_threshold: int = 1

    @property
    def is_secret(self) -> bool:
        return self.mask in {"full", "partial"}


@dataclass(frozen=True)
class ChecklistQuestion:
    """A yes/no question the model answers before choosing a level.

    A 'yes' means the document contains something that requires at least `level`.
    For the lowest level the meaning is reversed: 'yes' is a positive signal that the
    document is meant for that level (e.g. written for the public).
    """

    id: str
    level: str
    question: str


@dataclass
class Checklist:
    questions: list[ChecklistQuestion]
    default_level: str          # level when no question is answered yes
    resolution: str = "raise"   # raise: answers can only raise the model's label | derived: answers decide
    examples: tuple[str, ...] = ()  # short worked cases shown to the model (illustrations only)

    @property
    def ids(self) -> list[str]:
        return [q.id for q in self.questions]


@dataclass
class ReviewPolicy:
    high_confidence_min: int = 90
    review_recommended_min: int = 70
    force_review_on: frozenset[str] = frozenset()


@dataclass
class Policy:
    name: str
    version: str
    effective_date: str
    owner: str
    levels: list[LevelDef]
    criteria: dict[str, Criterion]
    detectors: list[Detector]
    review: ReviewPolicy
    confidence: dict[str, Any]
    guidance: list[str] = field(default_factory=list)
    checklist: Checklist | None = None
    undetermined_label: str = "UNDETERMINED"
    source_path: Path | None = None
    sha256: str = ""

    @property
    def level_names(self) -> list[str]:
        return [lvl.name for lvl in self.levels]

    def rank(self, level: str | None) -> int:
        """Rank of a level; unknown/None -> -1 (below everything)."""
        for lvl in self.levels:
            if lvl.name == level:
                return lvl.rank
        return -1

    def highest(self, levels) -> str | None:
        valid = [lvl for lvl in levels if self.rank(lvl) >= 0]
        return max(valid, key=self.rank) if valid else None

    def checklist_level(self, answers: dict[str, bool]) -> str | None:
        """Level implied by checklist answers (None if the policy has no checklist).

        Highest level among 'yes' answers above the lowest level; otherwise the
        lowest level if one of its (positive) questions is 'yes'; otherwise the default.
        """
        if not self.checklist or not answers:
            return None
        lowest = self.levels[0].name
        yes = {q.level for q in self.checklist.questions if answers.get(q.id)}
        above = [lvl for lvl in yes if lvl != lowest]
        if above:
            return self.highest(above)
        if lowest in yes:
            return lowest
        return self.checklist.default_level

    def adjustment(self, key: str, default: float = 0) -> float:
        return float((self.confidence.get("adjustments") or {}).get(key, default))


def load_policy(path: Path | str | None = None) -> Policy:
    path = Path(path) if path else DEFAULT_POLICY_PATH
    if not path.is_file():
        raise ConfigError(f"Policy file not found: {path}")
    text = path.read_text(encoding="utf-8")
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {path}: {exc}") from exc

    meta = data.get("policy") or {}
    raw_levels = data.get("levels") or []
    if len(raw_levels) < 2:
        raise ConfigError("Policy must define at least two classification levels")
    levels: list[LevelDef] = []
    for i, lv in enumerate(raw_levels):
        name = str(lv.get("name", "")).strip().upper()
        if not name:
            raise ConfigError(f"Level #{i + 1} has no name")
        if any(existing.name == name for existing in levels):
            raise ConfigError(f"Duplicate level '{name}'")
        levels.append(
            LevelDef(
                name=name,
                rank=i,
                description=str(lv.get("description", "")).strip(),
                handling=str(lv.get("handling", "")).strip(),
                examples=tuple(str(e) for e in lv.get("examples") or []),
            )
        )
    names = {lvl.name for lvl in levels}

    criteria: dict[str, Criterion] = {}
    for c in data.get("criteria") or []:
        cid, lvl = str(c.get("id", "")).strip(), str(c.get("level", "")).strip().upper()
        if not cid or lvl not in names:
            raise ConfigError(f"Criterion {c!r} needs an id and a valid level")
        criteria[cid] = Criterion(
            cid, lvl, str(c.get("description", "")).strip(), tuple(str(x) for x in c.get("corroborated_by") or [])
        )

    detectors: list[Detector] = []
    for d in data.get("detectors") or []:
        did = str(d.get("id", "")).strip()
        if not did:
            raise ConfigError(f"Detector without id: {d!r}")
        kind = d.get("kind", "sensitive_data")
        strength = d.get("strength", "weak")
        mask = d.get("mask", "none")
        level = d.get("level")
        level = str(level).upper() if level else None
        if kind not in VALID_KINDS:
            raise ConfigError(f"Detector {did}: kind must be one of {sorted(VALID_KINDS)}")
        if strength not in VALID_STRENGTHS:
            raise ConfigError(f"Detector {did}: strength must be one of {sorted(VALID_STRENGTHS)}")
        if mask not in VALID_MASKS:
            raise ConfigError(f"Detector {did}: mask must be one of {sorted(VALID_MASKS)}")
        if level and level not in names:
            raise ConfigError(f"Detector {did}: unknown level '{level}'")
        if d.get("validator") and d["validator"] not in VALID_VALIDATORS:
            raise ConfigError(f"Detector {did}: unknown validator '{d['validator']}'")
        if d.get("criterion") and d["criterion"] not in criteria:
            raise ConfigError(f"Detector {did}: unknown criterion '{d['criterion']}'")
        flags = 0 if d.get("case_sensitive") else re.IGNORECASE
        try:
            # Detectors run on folded text (see textnorm.fold), so Arabic in patterns is folded the same way.
            regex = re.compile(fold_pattern(d["pattern"]), flags)
            exclude = re.compile(fold_pattern(d["exclude_values"])) if d.get("exclude_values") else None
        except (KeyError, re.error) as exc:
            raise ConfigError(f"Detector {did}: invalid pattern ({exc})") from exc
        vg = d.get("value_group")
        if vg and vg not in regex.groupindex:
            raise ConfigError(f"Detector {did}: value_group '{vg}' is not a named group")
        detectors.append(
            Detector(
                id=did,
                name=str(d.get("name", did)),
                kind=kind,
                strength=strength,
                regex=regex,
                level=level,
                criterion=d.get("criterion"),
                mask=mask,
                value_group=vg,
                exclude_values=exclude,
                validator=d.get("validator"),
                count_threshold=max(1, int(d.get("count_threshold", 1))),
            )
        )

    detector_ids = {d.id for d in detectors}
    for c in criteria.values():
        unknown = set(c.corroborated_by) - detector_ids
        if unknown:
            raise ConfigError(f"Criterion {c.id}: corroborated_by references unknown detector(s) {sorted(unknown)}")

    checklist = None
    raw_cl = data.get("checklist")
    if raw_cl:
        questions: list[ChecklistQuestion] = []
        for q in raw_cl.get("questions") or []:
            qid, lvl, text_q = str(q.get("id", "")).strip(), str(q.get("level", "")).strip().upper(), str(q.get("question", "")).strip()
            if not qid or lvl not in names or not text_q:
                raise ConfigError(f"Checklist question {q!r} needs an id, a valid level and a question")
            if any(x.id == qid for x in questions):
                raise ConfigError(f"Duplicate checklist question id '{qid}'")
            questions.append(ChecklistQuestion(qid, lvl, text_q))
        default_level = str(raw_cl.get("default_level", levels[1].name)).strip().upper()
        resolution = str(raw_cl.get("resolution", "raise")).strip().lower()
        if default_level not in names:
            raise ConfigError(f"checklist.default_level '{default_level}' is not a level")
        if resolution not in {"raise", "derived"}:
            raise ConfigError("checklist.resolution must be 'raise' or 'derived'")
        if questions:
            examples = tuple(str(x).strip() for x in raw_cl.get("examples") or [] if str(x).strip())
            checklist = Checklist(questions, default_level, resolution, examples)

    rp = data.get("review_policy") or {}
    review = ReviewPolicy(
        high_confidence_min=int(rp.get("high_confidence_min", 90)),
        review_recommended_min=int(rp.get("review_recommended_min", 70)),
        force_review_on=frozenset(rp.get("force_review_on") or []),
    )
    if not 0 <= review.review_recommended_min <= review.high_confidence_min <= 100:
        raise ConfigError("review_policy thresholds must satisfy 0 <= recommended <= high <= 100")

    return Policy(
        name=str(meta.get("name", "Unnamed policy")),
        version=str(meta.get("version", "0")),
        effective_date=str(meta.get("effective_date", "")),
        owner=str(meta.get("owner", "")),
        levels=levels,
        criteria=criteria,
        detectors=detectors,
        review=review,
        confidence=data.get("confidence_model") or {},
        guidance=[str(g) for g in data.get("guidance") or []],
        checklist=checklist,
        undetermined_label=str(data.get("undetermined_label", "UNDETERMINED")),
        source_path=path,
        sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )
