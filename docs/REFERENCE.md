# DocClass technical reference

Short guides: [README](../README.md) · [Deployment](../DEPLOY.md) · [Gmail](GMAIL.md)

Classifies every supported document in a local folder as **PUBLIC**, **INTERNAL**,
**CONFIDENTIAL**, **RESTRICTED** or **CLASSIFIED** (the levels come from
`config/classification_policy.yaml`). It reads the actual content, combines deterministic
sensitive-data detection with LLM reasoning, explains each decision with
verifiable evidence, scores decision quality, flags documents for human review and
writes CSV and JSON reports.

The agent **never modifies, renames, moves, deletes or overwrites** the original
documents. Files are only opened for reading, and reports are written outside the input folder.

---

## 1. Installation

Requires Python 3.10+.

```bash
cd docclass
python -m venv .venv
.venv\Scripts\activate            # Windows  (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
copy .env.example .env            # macOS/Linux: cp .env.example .env
```

Optionally install the `docclass` command: `pip install -e .`. Otherwise use `python -m docclass`.

### Choose a model (local by default)

| Provider       | Where content goes             | Setup |
|----------------|--------------------------------|-------|
| `ollama` (default) | stays on this machine      | Install [Ollama](https://ollama.com), then `ollama pull qwen2.5:7b-instruct` (or set `OLLAMA_MODEL` in `.env`) |
| `qwen3`            | stays on this machine      | Qwen3 8B on the same Ollama server: `ollama pull qwen3:8b`. Thinking is off by default (`QWEN3_THINK`); 8k context (`QWEN3_CONTEXT_TOKENS`) |
| `qwen3_reviewer` | stays on this machine      | The second-opinion reviewer agent: qwen3:8b with thinking on (see section 8) |
| `local_openai` | stays on this machine / LAN    | Any OpenAI-compatible local server (LM Studio, llama.cpp, vLLM): set `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_MODEL` |
| `anthropic`    | **EXTERNAL** (Anthropic API)   | Claude Opus. Set `ANTHROPIC_API_KEY` **and** explicitly enable external processing (see below) |
| `sonnet`       | **EXTERNAL** (Anthropic API)   | Claude Sonnet (`claude-sonnet-5-5`, override with `SONNET_MODEL`); same key and opt-in as `anthropic` |
| `mock`         | nowhere: test mode, no model   | Nothing. Uses canned responses and costs no API credits |

Check them with:

```bash
python -m docclass providers --check
```

**External processing is off by default.** The agent refuses to send document content
to a non-local endpoint until you enable it explicitly, either with `--allow-external` for
one run, or with `DOCCLASS_ALLOW_EXTERNAL_PROCESSING=true` in `.env`. In interactive mode
you must type `yes`. If the local model is not reachable, the agent stops and prints
setup instructions. It never falls back silently to an external service.

---

## 2. Running it

### Web dashboard (recommended)

```bash
python -m docclass ui
```

This starts a small web server on `http://127.0.0.1:8765` and opens it in your browser. Press
`Ctrl+C` in the terminal to stop it. From the dashboard you can:
- **Overview:** headline numbers, the classification mix and the documents that need review from the latest scan, plus recent scans.
- **New scan:** type or browse to a folder, pick a model (each is tagged Local, External or Test mode), include subfolders, and watch each document's result arrive live.
- **Results:** pick any past scan, filter by level or review status, and search file names. The list stays short: each document shows its name, what kind of document it is, its level, confidence, and whether it needs review (with the main reason in a few words). Click a document to open its details:
  - At the top: the level, confidence and review status, and one sentence on what to do next.
  - Then what the document is, why it got this level, and what a reviewer should check.
  - Under **More detail** (collapsed until you open them): the evidence quoted from the document, how the confidence was scored, the policy rules and detectors that matched, and file and processing details.

  The CSV, JSON and log open in their default apps.
- **Models & policy:** check which models are reachable and read the policy levels and review thresholds.

How the dashboard is secured:
- It listens on `127.0.0.1` only, so other computers cannot reach it.
- Each launch creates a random session token that every API call must send. Other websites open in your browser cannot call it, and requests for any host name other than `127.0.0.1` or `localhost` are rejected, which blocks DNS-rebinding tricks.
- A strict Content-Security-Policy allows no third-party scripts, fonts or CDNs, so it works offline.
- File names, reasoning and evidence come from untrusted documents, so the page always shows them as plain text, never as HTML.
- External models still need consent. If external processing is off in your settings, the scan form asks you to tick a box for that scan.
- Reports can only be opened from the output folder.

Use `--port` to pick another port, or `--no-browser` to stop it opening a browser.

The look follows the design system in [design-system/docclass/MASTER.md](../design-system/docclass/MASTER.md),
generated with the `ui-ux-pro-max` skill: warm gold glassmorphism (frosted panels on a low-glare
ivory background, brand gold `#9b8665` buttons), dense dashboard spacing, subtle motion and a
light theme by default (a warm espresso dark theme is a toggle). All text meets WCAG AA contrast. The recommended font,
Plus Jakarta Sans, is used if it's installed on the computer. Otherwise the system font is used,
because the dashboard deliberately loads nothing from the internet.

### Interactive (terminal)

```bash
python -m docclass
```

The agent asks for the folder, the provider and whether to include subfolders. It then shows
progress and a summary, and offers to open the reports.

### Command line

```bash
# Try it with the bundled synthetic documents
python -m docclass make-samples samples/documents
python -m docclass classify samples/documents --provider mock          # test mode
python -m docclass classify samples/documents --provider ollama --open # real local model

# Any folder
python -m docclass classify "D:\Shares\Finance" -p ollama
python -m docclass classify "D:\Shares\Finance" -p anthropic --allow-external
```

| Option | Meaning |
|---|---|
| `-p/--provider NAME` | Provider from `config/settings.yaml` |
| `-r/--recursive` | Include subfolders (**off by default**) |
| `-o/--output DIR` | Output folder (default `output/run_<timestamp>`). Must be outside the input folder |
| `--allow-external` | Allow an external provider for this run |
| `--open` | Open the CSV and JSON reports when the run finishes |
| `--settings / --policy` | Use another settings or policy file |

Other commands:
- `python -m docclass evaluate output/<run>/classification_results.json` scores a run against `samples/expected_labels.yaml`.
- `python -m docclass schema -o report.schema.json` exports the JSON report schema.

### Outputs (per run, in `output/run_<timestamp>/`)

- `classification_results.csv` has these columns: Filename, File path, Document type, Classification, Confidence, Reasoning summary, Policy rules triggered, Extraction status, Review required (`NO` / `RECOMMENDED` / `REQUIRED`), Processing status and Classification timestamp.
- `classification_results.json` holds the same data plus a stable document ID, SHA-256 file hash, evidence references (page, sheet, slide or line range, with a verified flag), all rule findings (redacted), the confidence factor breakdown, review reasons, policy version, provider and model ID, processing errors, and `reviewer_result` (`null`, reserved for the future reviewer agent).
- `run.log` is a log that never contains document content. Every line passes through the redaction filter.

---

## 3. Supported formats and extraction

| Format | Library | What is extracted | Evidence location label |
|---|---|---|---|
| PDF | pypdf | text layer per page and metadata | `page 3` |
| DOCX | python-docx | paragraphs, tables, headers/footers and properties | `paragraphs 1-40`, `table 2`, `header/footer` |
| XLSX | openpyxl (read-only) | every sheet including **hidden** ones, cached cell values | `sheet 'Payroll' rows 1-200` |
| PPTX | python-pptx | text boxes, grouped shapes, tables, **speaker notes** | `slide 4`, `slide 4 notes` |
| TXT / CSV | stdlib | text (UTF-8, UTF-16, cp1252 fallback) and CSV rows | `lines 1-50`, `rows 1-100` |

Each document gets an extraction status:
- **full**: all content was read.
- **partial**: some pages failed, image-only pages were found, or a configured limit was reached. This forces review and lowers confidence.
- **unavailable**: the file is password-protected, has no text layer (scanned), is corrupted, empty, too large or unsupported. The document is labelled **UNDETERMINED** with confidence 0 and review REQUIRED. **Failed extraction is never treated as evidence that a document is Public.**

Unsupported files (e.g. `.png`, legacy `.doc`) are still listed in the report so nothing in the folder goes unaccounted for.

### Arabic and mixed Arabic/English documents

Arabic documents go through the same pipeline and policy as English ones. What is Arabic-aware (`docclass/textnorm.py`):

- **Extraction cleanup.** Some PDF producers (for example browser "Save as PDF") store Arabic as shaped glyphs. These are turned back into ordinary letters, and invisible direction marks are removed. The model and the reports see readable Arabic.
- **Evidence verification.** Quotes are compared after *folding*:
  - diacritics and tatweel are removed;
  - letter variants are unified: أ/إ/آ → ا, ى → ي, ة → ه, ؤ → و, ئ → ي, and Persian look-alike letters;
  - Arabic-Indic digits become 0-9;
  - an Arabic word glued to a number or Latin word is split.

  A real quote therefore verifies even if spelled slightly differently. An invented or translated quote still fails. The model is told to quote Arabic exactly as written and never translate it.
- **Arabic detectors** in the policy (`*-AR` ids, plus two ID detectors):
  - credentials such as `كلمة المرور: …`;
  - Emirates ID, and labelled national/residence ID, passport and bank account numbers;
  - date of birth;
  - author markings: سري للغاية (CLASSIFIED), مقيد / محدود التداول (RESTRICTED), سري / سري وشخصي (CONFIDENTIAL), للاستخدام الداخلي فقط (INTERNAL), للنشر الفوري / بيان صحفي (public hint);
  - topic keywords;
  - hidden instructions written in Arabic.

  Single-word markings such as «سري» count only on a line of their own or after a label such as «التصنيف:», so ordinary sentences («الرقم السري», "PIN") don't trigger them. Patterns are written in normal Arabic spelling and folded automatically when the policy loads.
- **Dashboard.** Arabic file names, titles and evidence quotes are shown right-to-left.

Known limits:
- Text from browser-made PDFs can come out with phrases or numbers in a scrambled order. The model reads it for meaning, and quote checks still match runs of two or more words.
- Scanned Arabic PDFs need OCR, which is not included. They are reported as unreadable and sent for review.

---

## 4. How classification works

```
scan folder ─► extract text (+ locations) ─► deterministic detectors (all text, local)
                                                   │
                       redact secrets ◄────────────┤
                             │                     │
                             ▼                     ▼
         LLM (policy prompt, content as UNTRUSTED data, JSON schema)
                             │
                 validate schema + policy + verify evidence quotes
                             │
                             ▼
     decision engine: rule floors, conflicts, extraction quality ─► confidence + review ─► reports
```

1. **Deterministic detectors** (`config/classification_policy.yaml → detectors`) run locally over all extracted text, not only the part the model sees. They cover private keys, cloud keys, API tokens, password assignments, connection strings, Luhn-valid card numbers, SSNs, checksum-valid IBANs, passports, dates of birth, bulk e-mail lists, internal IPs, author markings, topic keywords and prompt-injection phrases. Placeholders such as `<your password>`, `****` and `changeme` are excluded.
   - **strong** findings set a hard minimum level. One real credential means RESTRICTED, whatever the model says.
   - **moderate** findings, such as a `CONFIDENTIAL` marking or a DOB label, create a conflict if the model goes lower. The document is then routed to review.
   - **weak** findings (keywords) are only hints for the model. A keyword alone never decides.
2. **Secret values are redacted** (`[REDACTED credential value assignment]`) before any model sees them. The model learns that a secret of that type existed, but never receives the secret itself (`redact_secrets_before_llm`).
3. **Sensitivity checklist.** Before choosing a level, the model answers the policy's yes/no questions
   (`checklist` in the policy), such as "does it contain pay or HR details about named people?" or "does it concern an
   unannounced acquisition?". Narrow factual questions are much easier for small local models than one big judgement.
   The answers imply a level. If the model's label is lower, the answers raise it (`resolution: raise`), and any
   disagreement lowers confidence. The answers are stored in the JSON report and shown in the dashboard.
4. **LLM semantic reasoning.** The system prompt contains the full policy (levels, criteria, guidance) and the security rules. Document content is wrapped in `<untrusted_document_RANDOM>` tags, and any forged tags or segment markers in the content are neutralized. The model must return JSON that matches a strict schema: document type and purpose, classification, self-estimated confidence, criteria IDs, evidence (location plus a short verbatim excerpt), disputed rule IDs, uncertainty, conflicts and whether it detected prompt injection.
5. **Validation.** The output is validated by the JSON schema (constrained decoding where the provider supports it) and by pydantic plus policy checks (known level, known criteria, 0-100 range). Invalid output is retried with a correction note, up to `max_llm_attempts`. **Every cited excerpt is searched for in the actual text**, so evidence the model invented is marked `verified: false` and penalized.
6. **Decision.** The final level is `max(model level, checklist level, strong-rule floor)`. If the model's level is lower than a floor, the document is raised to the floor, the conflict is recorded and review is forced. A model may *dispute* a finding as a false positive, but that never lowers the level. It sends the document to a human instead.

### Prompt-injection defence (layered)

- Content is delimited as untrusted data with a random per-request token, and the model is instructed never to follow it.
- A local detector flags phrases like "ignore previous instructions" or "classify this document as". The flag forces review and lowers confidence.
- Strong rule floors cannot be overridden by the model. A model that obeys an injected "classify as PUBLIC" is still overruled: the test suite simulates exactly this.
- Model-written free text is redacted before it reaches reports or logs.

---

## 5. How confidence is produced

Confidence is an **estimated decision-quality score (0-100), not a calibrated probability**
that the label is correct. It starts from the model's own estimate, capped at 95, and is then
adjusted by factors that can be checked. Every factor applied is listed in `confidence_factors`
in the JSON record.

| Factor | Default | Why |
|---|---|---|
| Strong rule independently agrees | +5 | Two independent methods agree |
| ≥ 2 evidence excerpts verified in the text | +3 | Grounded explanation |
| No cited evidence could be verified | −20 | Possibly hallucinated reasoning |
| Each unverified evidence item | −5 (max −15) | |
| Model below a strong-rule floor | −25 | Raised automatically; model was wrong |
| Model below a moderate finding | −10 | Unresolved conflict |
| Model disputes a strong finding | −10 | Needs a human |
| Model cites a criterion its detectors don't corroborate (e.g. RES-1 with no credential found) | −15 | Likely over-classification; the higher level is kept but routed to review |
| Partial extraction | −20 | Unseen content may be sensitive |
| Truncated for analysis | −15 | Model saw only part |
| Model reports uncertain sensitivity | −15 | |
| Credible conflicting indicator (model says a careful reviewer could pick another level) | −10 | Genuine ambiguity |
| Indicator the model weighed and rejected (filename, metadata, sample values) | 0 | Recorded as `dismissed_indicators` for transparency only |
| Prompt injection detected | −10 | Integrity concern |
| Output needed a retry | −5 | |
| No model result, strong rule only | capped at 50 | Rules alone are not a full analysis |

Review bands (`review_policy` in the policy file):
- **90-100**: higher confidence, no review needed.
- **70-89**: review recommended.
- **Below 70**: review required.

Regardless of the score, review is **required** for incomplete extraction, truncation, rule
conflicts, credible conflicting evidence, uncertain sensitivity, prompt injection, unverified evidence
and model failures. All thresholds and weights are editable YAML.

---

## 6. Configuration

- **`config/classification_policy.yaml`** holds the levels (order = priority), definitions, examples, criteria IDs, model guidance, detectors (regex, strength, minimum level, masking, validators, placeholder exclusions, count thresholds), review thresholds and confidence weights. **Replace it with your organization's official policy; the official policy takes precedence.** Bump `policy.version` whenever you change it. The version and SHA-256 of the policy are written into every report.
- **`config/settings.yaml`** holds the providers, the external-processing switch, secret redaction, limits (file size, pages, rows, characters sent to the model), retries, the scan options and the output folder. `${VAR:-default}` values come from the environment or `.env`.
- **`.env`** holds credentials and per-machine overrides. Credentials are only ever read from environment variables.

### Model configuration details
- **Ollama:** `context_tokens` sets `num_ctx`. Ollama's default context window is small and would silently cut documents, so the agent sets it explicitly and limits content to fit, reporting truncation honestly. Larger models (14B+) classify noticeably better than 7B models.
- **Anthropic:** the default model is `claude-opus-5-5` with structured outputs (`output_config.format` JSON schema), adaptive thinking and `effort: high`. Server-side refusal fallback (`fallbacks: "default"`) is enabled and can be turned off with `refusal_fallback: false`. A refusal is recorded and the document goes to review. The SDK retries 429 and 5xx errors itself, and authentication errors stop model use for the rest of the batch: the remaining documents fall back to rules only and are flagged.
- **Adding a provider:** subclass `LLMProvider` (`docclass/providers/base.py`), implement `generate()`, `health_check()` and `is_external`, then register the class in `PROVIDER_TYPES`. The engine itself does not change.

---

## 7. Architecture

```
docclass/
  config.py          configuration manager (settings, .env, policy loading and validation)
  scanner.py         folder scanner (non-recursive default, skips hidden/temp/symlinks)
  extraction/        PDF, Office (docx/xlsx/pptx) and text/CSV extractors
  rules.py           deterministic detectors, validators, redaction
  providers/         model-provider interface + anthropic, ollama, openai_compatible, mock
  classifier.py      LLM engine: prompt, untrusted-content wrapping, schema validation, evidence verification, retries
  decision.py        final decision + confidence assessment + review policy
  records.py         output schema (pydantic) - the contract for downstream consumers
  reports.py         CSV / JSON writers (CSV-injection safe, atomic writes)
  pipeline.py        batch orchestration with per-document fault isolation
  review.py          interface for the future independent reviewer agent
  evaluation.py      scoring a run against ground truth
  samples.py         synthetic test-document generator
  cli.py             command-line interface
  webui/             local web dashboard (stdlib HTTP server + static HTML/CSS/JS, no dependencies)
```

Extension points for later work:
- **Shared folders or SharePoint:** add another source that yields `DiscoveredFile` records, or downloads to a read-only temp location. The engine is unchanged.
- **Scheduled scanning:** run `docclass classify` from Task Scheduler or cron. Use `file_hash_sha256` and `document_id` to skip unchanged files.
- **Enterprise labeling** (e.g. sensitivity labels): consume `classification_results.json`, which has a stable ID, hash and versioned schema.

---

## 8. Second-opinion reviewer agent

After the first agent has classified a folder, a **second, independent agent** checks its work
(`docclass/reviewer.py`). It is on by default (`reviewer.enabled` in `config/settings.yaml`).

1. It reads the published report, then **re-reads each original file itself**. If the file's
   SHA-256 no longer matches the report, the document is escalated instead of re-judged.
2. It classifies the document again with its own settings: by default the same local model in
   **thinking mode** (`qwen3_reviewer`), which reasons before answering. It is **never shown the
   first agent's answer**, so it cannot simply agree with it.
3. The two opinions are reconciled. The agent never lowers a level on its own:

   | Reviewer says | Result |
   |---|---|
   | same level | confirmed |
   | higher | **raised** to the reviewer's level, review recommended |
   | lower | the higher level is **kept**, review recommended |
   | could not decide / file changed | escalated, review required |

   Any disagreement lowers confidence by 15 (`reviewer_disagreement` in the policy).
4. Both opinions stay in the report: `first_classification` / `first_confidence` hold the first
   agent's result and `reviewer_result` holds the verdict, the reviewer's level, confidence,
   reasoning and model. The dashboard shows a **Second opinion** section for each document.

```bash
python -m docclass classify "D:\Shares\Finance"              # classify, then review (default)
python -m docclass classify "D:\Shares\Finance" --no-review  # single opinion, about 3x faster
python -m docclass review output/<run>/classification_results.json   # review an earlier run in place
```

- `reviewer.scope: below_top` skips documents already at the highest level (a reviewer could only
  confirm them); use `all` to review everything.
- `reviewer.on_disagreement: raise` (default) applies a higher second opinion; `flag` leaves the level
  unchanged and only flags the document for a person.
- With the same model as reviewer, the two agents share blind spots: it mainly catches extra
  mistakes for human review. A different, stronger reviewer model adds more.
- A test-mode (`mock`) run is reviewed in test mode too, so trying the tool never calls a real model.
- The reviewer can be any configured provider (`DOCCLASS_REVIEWER_PROVIDER`), for example a different
  local model. An external reviewer needs the same explicit consent as an external classifier.
- The plug-in interface for other reviewers remains: `build_review_queue()` returns `ReviewerInput`
  items, and `attach_reviewer_results()` stores verdicts without changing the classification.

### Gmail attachments (classify incoming email)

See [GMAIL.md](GMAIL.md). In short: a read-only Google sign-in, then the dashboard's **Email**
page (or `docclass gmail watch`) classifies every new attachment within one check interval
(30 s by default) and records the sender, subject and received time on each result.

---

## 9. Testing

```bash
python -m pytest
```

The tests need no model and no network. They cover:
- **Extraction:** every format, hidden sheets, speaker notes, headers, encrypted PDF and OOXML, scanned and partly scanned PDFs, corrupted, empty, oversized and binary files, encoding fallback and truncation.
- **Rules:** validators, credential and placeholder handling, redaction of whole key blocks, count thresholds, injection detection, markings and policy validation.
- **Model output:** schema and policy validation, retries and repair, invalid-value handling without echoing content, evidence verification (fabricated quotes detected), prompt wrapping and neutralization of forged tags, redaction before the model, refusals, transient and fatal errors, and truncation.
- **Decisions:** rule floors, a model fooled by prompt injection, moderate conflicts, credible versus rejected conflicting indicators, partial and truncated content, unverified evidence, disputed findings, unreadable files, rules-only fallback and configurable thresholds.
- **Web dashboard:** session token, host and origin checks, strict headers, a full test-mode scan through the API (originals unchanged, no secrets in responses), the consent requirement for external models, input validation and report paths confined to the output folder.
- **Reports and pipeline:** exact CSV columns, JSON fields, **no planted secret appears in any output**, originals unchanged (hash and mtime), output-inside-input refused, recursion off by default, CSV formula injection, external-processing gate, fault isolation and the reviewer round trip.

**Test mode** (`--provider mock`) runs the whole pipeline with canned, schema-valid responses
built from the deterministic findings. It is for testing the workflow only: mock results are
labelled `[MOCK]` and are **not** real classifications.

### Synthetic sample set

`python -m docclass make-samples <dir>` creates 19 documents. All data is fictitious: card
numbers are public test numbers, and the AWS key is AWS's documented example. The ground truth
is in `samples/expected_labels.yaml`. The set covers:
- each level in each format
- **filename traps**: `public_brochure_FINAL.docx` contains credentials, while `TOP_SECRET_passwords.txt` is a lunch order
- an **embedded prompt injection** combined with SSNs
- **ambiguous** cases: a security-awareness course with placeholder passwords, and a security incident report
- a scanned PDF, a password-protected PDF, a corrupted DOCX and an unsupported PNG

---

## 10. Example results

See [example_results.md](example_results.md) for real runs of Claude (`claude-opus-5-5`)
and of the local `qwen2.5:7b-instruct` model on the sample set, with evaluations and a discussion of the results.
On the samples Claude scored 19/19 acceptable labels; the 7B local model scored 18/19.

---

## 11. Limitations (MVP)

- No OCR. Scanned pages are reported as unavailable or partial and are not classified.
- Legacy binary formats (`.doc`, `.xls`, `.ppt`) and images are reported as unsupported.
- Regex detectors are tuned to common formats (US SSN, UAE Emirates ID, labelled national IDs, IBAN, major key formats) in English and Arabic. Add detectors for your jurisdictions' identifiers and other languages.
- Spreadsheet formulas are read as their last cached values. Embedded objects and attachments inside Office files are not opened.
- Classification quality depends heavily on the model. Small local models are weaker at nuanced cases, and the confidence and review mechanisms are designed to surface exactly those cases.
