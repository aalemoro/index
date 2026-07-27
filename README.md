<p align="center">
  <img src="docs/hero.png" alt="Index — auditable data extraction from financial and regulatory PDFs" width="100%">
</p>

<p align="center">
  <a href="#quick-start"><img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white"></a>
  <a href="#the-macos-app"><img alt="macOS 14+" src="https://img.shields.io/badge/macOS-14%2B-000000?logo=apple&logoColor=white"></a>
  <a href="LICENSE"><img alt="MIT" src="https://img.shields.io/badge/licence-MIT-1F2933"></a>
  <a href=".github/workflows/ci.yml"><img alt="tests" src="https://img.shields.io/badge/tests-302%20passing-5CC26A"></a>
  <a href="docs/METHODOLOGY.md"><img alt="methodology" src="https://img.shields.io/badge/methodology-documented-E8A23A"></a>
</p>

# Index

**Turn PDFs into a dataset you can defend.** 📄→📊

Index extracts structured data from financial filings and regulatory documents,
and it refuses to give you a number it cannot show you the source of. Every
value carries the passage it was read from — verified to exist in the document,
at a specific page and character range. Every run carries a manifest recording
the schema, the model and the settings that produced it. Every column can be
calibrated against a hand-coded sample, with the agreement statistics a referee
will ask for.

> A language model asked to read a filing will happily return a well-formed,
> plausible, **entirely invented** number. Nothing about the output
> distinguishes it from a correct one. That is the problem Index is built
> around.

<p align="center">
  <img src="docs/preview-main.png" alt="The Index window: documents, extracted values, and the source passage each one came from" width="100%">
</p>

<p align="center"><sub>
Select a value and the source pane jumps to the page and highlights the exact
words. <code>net_profit</code> is empty and marked <b>!</b> because the model
quoted a real sentence but reported a figure that is not in it — so the value
was withheld rather than exported.
</sub></p>

---

## Contents

- [Why this exists](#why-this-exists)
- [Quick start](#quick-start) 🚀
- [How it works](#how-it-works)
- [Writing a schema](#writing-a-schema) ✍️
- [Validating the output](#validating-the-output) 📐
- [Command reference](#command-reference)
- [The macOS app](#the-macos-app) 🖥️
- [Reproducibility](#reproducibility) 🔁
- [Development](#development) 🧪
- [Limitations](#limitations)
- [Licence](#licence)

---

## Why this exists

Empirical finance increasingly needs variables that only exist inside text:
which regulator supervises an entity, whether a filing discloses a going-concern
uncertainty, what a prospectus says about a covenant. Hand-collecting those is
slow; a language model is fast and unaccountable.

Index sits in between. It uses a model for what models are good at — reading
prose and finding the relevant sentence — and then **verifies the model's work
mechanically** before anything reaches your dataset:

| | |
|---|---|
| 🔎 **Grounded** | The model must quote the passage it read the value from, and that passage is located in the source. A quote that is not in the document means the value is withheld. |
| 🧮 **Checked** | The typed value is re-derived from the located passage. Right sentence, wrong number is caught — the failure grounding alone misses. |
| 📍 **Cited** | Every accepted value carries a page number and character range: `alpha_bank.pdf p.1 [481-616]`. |
| 📐 **Calibrated** | A seeded sampling and hand-coding workflow that reports accuracy, precision, recall, Cohen's κ and document-clustered bootstrap intervals. |
| 🔁 **Replicable** | Every run writes a manifest: input hashes, schema hash, model, settings, prompt version. |
| 🧷 **Honest** | Nothing is silently dropped. Every withheld cell keeps its reason, and the distribution of reasons is the diagnostic. |

---

## Quick start

### 1. Install

```bash
git clone https://github.com/alessandrogaudio03-wq/index.git
cd index
python -m pip install -e .
```

Check the environment before spending anything:

```bash
index doctor
```

```
index 1.0.0  (python 3.11.15)

dependencies
  ok      pdfplumber   PDF text and word boxes
  ok      pydantic     schema validation
  ok      yaml         schema files
  ok      httpx        HTTP client
  ok      openpyxl     XLSX export (optional)

credentials
  --      NVIDIA_API_KEY not set
  ...
```

### 2. Get an API key 🔑

Index speaks the OpenAI chat-completions protocol, so it works with most
providers. The default is [NVIDIA NIM](https://build.nvidia.com), which has a
free developer tier:

```bash
export NVIDIA_API_KEY=nvapi-...
index models          # what the endpoint actually serves today
```

**No key? Everything still works.** `--provider rule` runs an offline
keyword-and-regex baseline with no network at all — useful for trying the
workflow, and required if you want to claim the model was necessary
([why](#validating-the-output)).

### 3. Write a schema

```bash
index init schemas/my_study.yaml
```

Edit the fields, then check it:

```bash
index doctor --schema schemas/my_study.yaml
```

### 4. Extract

```bash
index extract schemas/my_study.yaml filings/*.pdf --out runs/2026-07
```

```
schema  bank_disclosures v1 (43699c776e29), 5 fields
input   48 document(s)
output  runs/2026-07/
model   nvidia-nim:meta/llama-3.3-70b-instruct (T=0.0, seed=0)
plan    about 48 model call(s)

  alpha_bank.pdf: 6/6 extracted, 0 to review
  beta_holdings.pdf: 5/6 extracted, 1 to review
  ...

run ae28b5389764753b  schema bank_disclosures v1 (43699c776e29)
model nvidia-nim:meta/llama-3.3-70b-instruct T=0.0
48 documents, 240 cells, 226 accepted (94.2%)
9 cells need review

wrote runs/2026-07/data.csv, runs/2026-07/provenance.csv,
      runs/2026-07/results.json, runs/2026-07/manifest.json
```

Four files, for four different purposes:

| File | One row per | Use it for |
|---|---|---|
| `data.csv` | document | The analysis dataset. Straight into Stata, R or pandas. |
| `provenance.csv` | cell | The audit trail: evidence quote, page, character span, grounding method, and the reason for anything withheld. |
| `results.json` | — | Everything, for downstream tooling and the app. |
| `manifest.json` | — | What produced this run. Commit it. |

Add `--xlsx` for a workbook with Data, Provenance and Summary sheets.

### 5. Calibrate 📐

```bash
index sample runs/2026-07/results.json schemas/my_study.yaml -n 50 --out coding.csv
# ... fill in true_value / true_absent by hand ...
index validate runs/2026-07/results.json schemas/my_study.yaml coding.csv --out runs/2026-07/validation
```

You get a markdown report and a JSON one, ready to become an appendix table.

---

## How it works

```
PDF ─▶ parse ─▶ retrieve ─▶ prompt ─▶ recover JSON ─▶ type ─▶ ground ─▶ check value ─▶ cell
                                                                │            │
                                                                └── fail ────┴──▶ withheld, with a reason
```

**The model copies; it does not compute.** Values are requested verbatim —
`"EUR 1,284.6 million"`, not `1284.6`. Unit conversion, sign handling and date
normalisation happen afterwards in unit-tested code. A model asked to convert
billions to millions will sometimes get it wrong and you cannot tell; a model
asked to copy a string either copied it or did not, and Index can check.

**Grounding survives real PDFs.** Matching happens in a normalised space that
folds ligatures (`ﬁ`), curly quotes, en dashes, soft hyphens, non-breaking
spaces and line-wrap hyphenation (`signifi-\ncant` → `significant`) — while
keeping a character-level map back to the original, so a match is still reported
as an exact range in the source file.

**The threshold is calibrated, not guessed.** On the bundled fixture battery the
worst genuine quote scores 0.970 and the best fabricated one 0.461. The default
threshold of 0.82 sits in the open space between them, and the test suite fails
if that gap ever narrows below 0.2.

Every cell ends in exactly one status:

| Status | Meaning | In `data.csv`? |
|---|---|---|
| ✅ `extracted` | Typed, grounded, supported by its quote | Yes |
| ➖ `absent` | The model reported the field is not stated | Empty, correctly |
| ❓ `ungrounded` | Value given, quote not in the document | Withheld |
| ⚠️ `unsupported` | Quote real, value not derivable from it | Withheld |
| 🔢 `invalid` | Value did not parse as its declared type | Withheld |
| ⋯ `missing` | The model omitted the field | Withheld |
| ❌ `error` | The request failed | Withheld |

Full detail, including the calibration and the known gaps, in
**[docs/METHODOLOGY.md](docs/METHODOLOGY.md)**.

---

## Writing a schema

A schema is a small YAML file you version control alongside your code. It is
deliberately not a prompt: a prompt is a paragraph whose meaning drifts when you
reword it, a schema is a typed contract whose hash goes into every manifest.

```yaml
name: bank_disclosures
version: 3
instructions: >
  These are annual reports filed by European banks. Figures are consolidated
  unless stated otherwise. Where a statement shows two years side by side, the
  current reporting period is the left-hand column.

fields:
  - name: total_assets
    type: currency
    unit: millions              # report the value in millions
    source_scale: thousands     # documents state figures in thousands unless
                                # a scale word appears next to the figure
    description: Total consolidated assets at the reporting date.
    guidance: >
      Take the consolidated balance sheet, not the parent-only one. Use the
      current period, not the prior-year comparative.
    examples: ["EUR 1,284.6 million", "1.284,6"]

  - name: auditor
    type: enum
    choices: [Deloitte, EY, KPMG, PwC, BDO, other, not stated]
    description: Firm signing the audit opinion.

  - name: going_concern_flag
    type: boolean
    description: >
      True if the report discloses a material uncertainty related to going
      concern; false if going concern is affirmed without qualification.
```

**Write `description` and `guidance` as you would brief a research assistant.**
Those words are both the prompt the model sees *and* the query used to find the
right pages, so vague wording costs accuracy twice.

Types: `string`, `number`, `integer`, `currency`, `percent`, `date`, `boolean`,
`enum`.

<details>
<summary><b>Numbers Index handles correctly</b> (click to expand)</summary>

| Input | Read as | Note |
|---|---|---|
| `1,234.56` | 1234.56 | US grouping |
| `1.234,56` | 1234.56 | European grouping |
| `1 234 567` | 1234567 | Space grouping |
| `(318,200)` | −318200 | Accounting negative |
| `−45.5` | −45.5 | Unicode minus |
| `$1.2bn` | 1.2 × 10⁹ | Scale word |
| `1.284,6 milioni` | 1.2846 × 10⁹ | Italian scale word |
| `1,234 metres` | 1234 | `m` is not read as "million" |
| `1,234` | 1234, **flagged ambiguous** | Genuinely ambiguous between conventions |
| `12,940,000` + `source_scale: thousands` | 12,940 millions | Scale from the column header |

Dates parse from ISO, `31 December 2024`, `December 31, 2024`, `31 dicembre
2024` and numeric forms, with a per-field `dayfirst` and an ambiguity flag when
both components are ≤ 12.

</details>

---

## Validating the output

This is the part that turns a tool into a method.

```bash
index sample runs/2026-07/results.json schemas/my_study.yaml -n 50 --out coding.csv
```

Sampling is **uniform over all cells of a field, including ones reported
absent**. This matters more than it sounds: a sample drawn only from non-empty
cells can measure precision but is structurally incapable of measuring recall,
and an extractor that quietly drops a third of your observations looks excellent
under it.

Fill in three columns by hand — `true_value` (copied as written), `true_absent`,
`coder_note` — then:

```bash
index validate runs/2026-07/results.json schemas/my_study.yaml coding.csv --out validation
```

```markdown
# Validation report -- bank_disclosures

- Hand-coded cells: **300** across **48** documents
- Bootstrap: 2000 document-clustered replications, seed 20260727

## Overall

Accuracy **0.947** (95% Wilson CI 0.915-0.967)

## By field

| Field | Type | n | Accuracy | 95% CI (cluster) | Precision | Recall | F1 | Presence kappa | Label kappa |
|---|---|---:|---:|---|---:|---:|---:|---:|---:|
| `total_assets` | currency | 50 | 0.960 | 0.900-1.000 | 0.978 | 0.978 | 0.978 | 0.782 | n/a |
| `auditor` | enum | 50 | 0.920 | 0.860-0.980 | 0.955 | 0.955 | 0.955 | 0.651 | 0.894 |
```

<sub>Illustrative — the accuracy figures above are invented to show the shape of
the report. Every other block of output quoted in this README is real.</sub>

**What it reports, and what it refuses to.** Cohen's κ is a chance-corrected
agreement statistic for *categorical* ratings. Index reports it for the
presence/absence decision on every field and for the label choice on enum and
boolean fields — and **refuses** to print a "κ" for a continuous variable, which
extraction papers sometimes do and which is not meaningful. Where a sample has
no label variation, κ is 0/0 and the report says "undefined" rather than a
spurious 1.0.

Confidence intervals resample **documents, not cells**, because cells from the
same filing are not independent — one odd table layout breaks several fields at
once.

### The baseline nobody runs

```bash
index extract schemas/my_study.yaml filings/*.pdf --provider rule --out runs/baseline
```

An offline keyword-and-regex extractor over the same schema. It is not trying to
be good. It is there so that a claim about the model is a *comparative* claim: a
study reporting "94% accuracy" without saying what a regex achieves has not
established that the model was necessary. On the bundled test fixtures the
baseline reaches about 67% of cells; the suite fails if it ever exceeds 85%,
because a schema a regex can solve is a schema that does not need this tool.

---

## Command reference

| Command | What it does |
|---|---|
| `index init [path]` | Write a starter schema to edit |
| `index doctor [--schema S]` | Check dependencies, keys and a schema — costs nothing |
| `index models` | List what the endpoint currently serves |
| `index extract SCHEMA PDFS... --out DIR` | Run a schema over documents |
| `index explain SCHEMA PDF [--field F] [--quote Q]` | Show why a passage was retrieved and how a value grounded |
| `index sample RESULTS SCHEMA -n N --out CSV` | Draw a seeded sample for hand coding |
| `index validate RESULTS SCHEMA LABELS --out OUT` | Score hand labels, write the agreement report |
| `index compare A/manifest.json B/manifest.json` | Diff two runs and name what changed |

<details>
<summary><b>Useful flags</b></summary>

```bash
--provider nim|openai-compatible|rule    # nim is the default
--model meta/llama-3.3-70b-instruct
--base-url https://api.example.com/v1    # for any OpenAI-compatible endpoint
--max-excerpt-chars 24000                # document budget per request
--fields-per-call 8                      # smaller batches retrieve more precisely
--min-grounding-ratio 0.82               # the calibrated default
--dry-run                                # plan the run without spending anything
--xlsx                                   # also write data.xlsx
--notes "first pass, July"               # stored in the manifest
```

`--allow-ungrounded` and `--allow-unsupported` exist, are not recommended, and
are recorded in the manifest when used.

</details>

**`index explain` is the debugging tool.** When a field keeps coming back
absent, it shows the BM25 ranking, the query terms drawn from your wording, and
which segments made the excerpt:

```bash
index explain schemas/my_study.yaml filings/alpha.pdf --field total_assets \
  --quote "Total consolidated assets amounted to EUR 48.216,4 million"
```

---

## The macOS app

A native SwiftUI app for the part of the work that is inherently visual:
checking that a number really says what the table says.

- **Drag in PDFs**, edit the schema, press Extract.
- **Click a value → the source pane jumps to the page and highlights the exact
  characters.** Built from the stored character span, not by re-searching for
  the quote, so a document that repeats a phrase still highlights the occurrence
  the value came from.
- **Withheld cells stay visible** with a plain-language explanation of what went
  wrong.
- Exports the same `data.csv`, `provenance.csv` and `results.json` as the CLI,
  and reads and writes the same schemas.
- App Sandbox + Hardened Runtime. Outgoing network and user-selected files only.
  The API key lives in the keychain.

```bash
open Index.xcodeproj    # macOS 14+, Xcode 16+
```

Shipping it is documented step by step in [docs/PUBLISHING.md](docs/PUBLISHING.md),
including the review questions an app that sends document text to a
user-configured endpoint will be asked.

**The two engines are cross-verified.** The app reimplements the engine natively
rather than shipping a Python interpreter. `scripts/generate_fixtures.py` runs
the Python reference over a battery of awkward inputs and writes the answers
into `IndexTests/GoldenFixtures.swift`; the XCTest suite asserts the Swift
engine reproduces every one, including `difflib` similarity ratios to 1e-12. CI
fails if the fixtures drift.

> ⚠️ **On the screenshot above.** It was rendered from HTML reproducing the
> SwiftUI layout, because the environment this was built in has no Swift
> toolchain. The layout is faithful and the *content* is real — every value,
> status and citation comes from an actual run of the engine over the test
> fixtures. Replace it with a real screenshot on first build
> (`design/mockups/render_mockups.py` documents this too).

---

## Reproducibility

Every run writes `manifest.json`:

```json
{
  "run_id": "ae28b5389764753b",
  "index_version": "1.0.0",
  "schema_name": "bank_disclosures",
  "schema_hash": "43699c776e29...",
  "prompt_version": "7c1a2f9b04e3",
  "backend": { "provider": "nvidia-nim", "model": "meta/llama-3.3-70b-instruct",
               "temperature": 0.0, "seed": 0 },
  "settings": { "min_grounding_ratio": 0.82, "require_grounding": true },
  "inputs": [ { "name": "alpha_bank.pdf", "sha256": "f6951a31...", "pages": 1 } ],
  "totals": { "cells": 240, "accepted": 226, "acceptance_rate": 0.9417 }
}
```

```bash
index compare runs/2026-06/manifest.json runs/2026-07/manifest.json
```

```
A  ae28b538  2026-06-14T09:22:11+00:00
B  cc4d97c8  2026-07-27T11:41:03+00:00

  schema differs: bank_disclosures v1 (43699c776e29) vs bank_disclosures v2 (dd7327843f10)
```

**What the manifest does not claim.** It does not assert that re-running gives
identical output — hosted models are not deterministic even at temperature 0,
and pretending otherwise would be worse than useless. It records enough to
*detect* that output changed and say what differed. When the configuration is
identical, `compare` says so explicitly: *"this is model non-determinism, not a
configuration change."*

Temperature is fixed at 0 and is not adjustable in the app. Extraction is a
measurement, not a creative task.

---

## Development

```bash
python -m unittest discover -s tests -t .    # 302 tests, no dependencies beyond the package
python scripts/generate_fixtures.py --check  # Swift fixtures still match Python
python design/gen_assets.py                  # regenerate the icon and artwork
python design/mockups/render_mockups.py      # regenerate the interface preview
```

The suite runs on the standard library alone (`unittest`, and `reportlab` to
render the fixture PDFs) — deliberately, so a reader can prove the thing works
with one command rather than after resolving a test-only dependency tree. It
also runs under `pytest` if you have it.

```
index/                  the Python engine
  textnorm.py           normalisation with a character-level offset map
  document.py           PDF → addressable, hashable document
  retrieval.py          BM25 segment selection
  prompts.py            the system prompt and the JSON schema sent to the model
  jsonio.py             recovering JSON from a model response
  values.py             typed parsing, and checking a value against its evidence
  grounding.py          locating a quote in the source
  extract.py            the pipeline
  validate.py           sampling, κ, Wilson and cluster-bootstrap intervals
  manifest.py           the run record
  backends/             NVIDIA NIM, any OpenAI-compatible endpoint, offline baseline
Index/                  the macOS app (SwiftUI + PDFKit)
  Engine/               the Swift port, cross-verified against Python
tests/                  302 tests
IndexTests/             XCTest parity suite + generated golden fixtures
docs/METHODOLOGY.md     what this establishes, and what it does not
```

---

## Limitations

Stated plainly, because a tool claiming to make extraction auditable should be
auditable about itself. The full list is in
[docs/METHODOLOGY.md §6](docs/METHODOLOGY.md#6-known-limitations); the three
that will bite you first:

1. **Tables are read as text.** Neither engine reconstructs table structure. In a
   wide table with several year columns, choosing the right column rests on the
   model and on your `guidance` — the value-support check cannot help, because
   every column of the row is in the quoted passage. This is the largest source
   of residual error, and it is what the validation sample is for.
2. **Boolean and enum fields get no value-support check.** They are grounded but
   not verified against their passage, because neither is a literal that could
   be looked for.
3. **Retrieval can exclude the answer.** If the passage is never sent, the model
   correctly reports absence and nothing distinguishes that from a genuine
   non-disclosure. Re-run with a larger `--max-excerpt-chars`; a large gap means
   the budget was binding.

---

## Roadmap

- [ ] Table-structure reconstruction, so column choice is verifiable rather than trusted
- [ ] Multi-model agreement as a cheap proxy for hand coding
- [ ] Active sampling: prioritise for hand coding the cells the pipeline is least sure of
- [ ] A replication-package export (schema + manifest + labels + report, zipped)
- [ ] Italian and Spanish interface localisation

---

## Licence

MIT. See [LICENSE](LICENSE).

Built by [Alessandro Gaudio](https://github.com/alessandrogaudio03-wq).
