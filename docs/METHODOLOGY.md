# Methodology

What Index does, what it establishes, and what it does not.

This document exists because the interesting question about a language-model
extraction pipeline is never "does it work" — it is "what claim can I make in a
paper on the strength of it". The short answer is: Index turns an unverifiable
claim ("a model read the filings") into a verifiable one ("each value is a
transcription of a located passage, and the column's error rate against a
hand-coded sample is *x*, 95% CI [*a*, *b*]"). Everything below is the detail
behind that sentence.

---

## 1. The problem

A language model asked to read a filing will return a well-formed, plausible,
entirely invented number, and there is nothing about the output that
distinguishes it from a correct one. Three failure modes matter, and they need
different defences:

| Failure | What it looks like | Why it is dangerous |
|---|---|---|
| **Fabrication** | A value with no basis in the document | Obvious once checked, invisible otherwise |
| **Misreading** | The right passage, the wrong figure | Survives any check that only looks at the value |
| **Fabricated absence** | "Not stated" for a field that is stated | Correlated with document characteristics, so it biases coefficients rather than just adding noise |

The third is the worst and the least discussed. Missing values produced by an
extractor are not missing at random: they cluster in documents with unusual
layouts, older scans, or non-English text, which are exactly the documents that
differ on the variables of interest.

---

## 2. The pipeline

```
PDF ─▶ parse ─▶ retrieve ─▶ prompt ─▶ recover JSON ─▶ type ─▶ ground ─▶ check value ─▶ cell
                                                                │            │
                                                                └── fail ────┴──▶ withheld, with a reason
```

### 2.1 Parsing

`pdfplumber` (Python) and PDFKit (macOS) produce page text. Pages are joined
into one string, and every page records its character span, so any global
offset resolves to a page number. The file's SHA-256 is computed and carried
through everything: two files with identical contents are one document.

A PDF with no extractable text is rejected rather than silently returning
nothing. That is almost always a scan, and the fix is OCR, not a better prompt.

### 2.2 Retrieval

A long document does not fit in a context window, and sending as much as fits
biases extraction towards whatever appears early in the file. Segments are
scored with BM25 against the schema's own vocabulary — the field names,
descriptions, guidance and enum labels the researcher wrote — and the
highest-scoring segments are sent in document order, up to a character budget.

BM25 rather than embeddings, deliberately:

- it runs offline, so a replication package does not depend on an embedding
  endpoint still existing in three years;
- it is deterministic to the last decimal, so the same corpus produces the same
  prompts on any machine;
- it is inspectable — `index explain` prints the score and the matched terms for
  every segment, which a vector similarity cannot.

The idf uses the Lucene variant, `log(1 + (N − df + 0.5)/(df + 0.5))`. The
textbook form gives a *negative* weight to any term appearing in more than half
the segments, which on a single-document collection of a dozen segments means a
passage that mentions "assets" more often can rank below one that never
mentions it.

Page 1 is always included. Cover pages carry the entity name, the reporting date
and the currency and scale conventions — what most schemas need, and what BM25
is worst at finding.

### 2.3 The prompt

Two rules do the work.

**The model copies; it does not compute.** Every value is requested as a verbatim
string — `"EUR 1,284.6 million"`, not `1284.6`. Unit conversion, sign handling
and date normalisation happen afterwards in ordinary Python and Swift that is
unit tested. A model asked to convert billions to millions will occasionally get
it wrong and there is no way to tell from the output; a model asked to copy a
string either copied it or did not, and §2.5 can check which.

**Absence is a first-class answer.** The instructions spend as much space on when
to return nothing as on what to return, for the reason in §1.

The prompt text is hashed into the run manifest. Editing it changes the recorded
prompt version, so a reviewer can see that two runs are not comparable.

### 2.4 Grounding

The model must return the passage it read the value from. That passage is then
located in the source document.

Matching happens in a normalised space that folds the things PDF extraction
produces and models do not reproduce: ligatures, curly quotes, en and em dashes,
soft hyphens, non-breaking spaces, collapsed whitespace, and line-wrap
hyphenation (`signifi-\ncant` → `significant`). Every normalised character keeps
a pointer back to its source offset, so a match found in normalised space is
reported as an exact character range in the original file.

Exact substring match is tried first. Failing that, the quote's own rare word
trigrams are looked up in a position index, each hit is turned into a candidate
window *aligned to the quote* using the anchor's offset within it, the window is
trimmed to the region that actually matches, and the trimmed region is scored
with Ratcliff/Obershelp similarity (Python's `difflib`, ported faithfully to
Swift).

**The 0.82 threshold.** Calibrated on the fixture battery in `tests/` and
`IndexTests/`, which contains genuine quotes mangled in the ways models actually
mangle them (a word inserted, a word dropped, re-punctuated, spanning two
sentences, crossing a hyphenated line break) and fabricated quotes of four kinds
(invented outright, reworded past quoting, taken from a different document in
the same corpus, real words with an invented claim). On that battery the worst
genuine quote scores 0.970 and the best fabricated one 0.461. The threshold sits
in open space between them, and `test_separation_margin` fails the build if that
gap ever falls below 0.2.

Quotes shorter than 12 characters are refused outright, however well they match:
almost every filing contains "the Company", so matching it proves nothing.

A quote that matches in several places is grounded but flagged ambiguous; the
citation points at the first occurrence, which may not be the one the model
read.

### 2.5 Value support

Grounding proves the model quoted real text. It does not prove the model read
that text correctly. So the typed value is re-derived from the located passage
and compared.

Numeric fields: every number in the passage is offered as a candidate reading
and the reported value must match one within the field's tolerance. A figure
printed with a scale word beside it yields that reading; a bare figure yields
exactly one reading — the schema's declared `source_scale` if it has one,
otherwise face value. Offering several readings for a bare figure would defeat
the check: with ×1, ×10³, ×10⁶ and ×10⁹ all admissible, a value a thousand times
too large matches something and passes. Percentages are not offered as readings
for a level field, so "an increase of 5.0 per cent" in the same sentence cannot
support a reported value of 5. The default tolerance is 1e-6
relative — tight on purpose. It exists to absorb floating-point representation
error, not disagreement. A "reasonable" 0.5% tolerance accepts 48,126.4 where
the document says 48,216.4, which is exactly the transposition this stage is for.

Date fields: the ISO date must appear somewhere in the passage under some
supported format.

String fields: the value must appear in the passage, or share at least 70% of
its content tokens with it.

Boolean and enum fields are exempt. A boolean is a judgement *about* the
passage, and enum labels are the analyst's vocabulary rather than the document's
— neither is a literal that could be looked for. This is a real gap: those two
types get grounding but not value support, and a validation sample is the only
thing that measures them.

**Scale stated in a header.** Financial statements routinely declare their scale
once ("in thousands of pounds") and never again. A field can declare that
convention with `source_scale`, and an inline scale word always overrides it. A
value that matches only under the declared scale is accepted but flagged,
because a factor-of-a-thousand error is the single most common way a hand-built
financial dataset goes wrong. Where no `source_scale` is declared, a bare figure
is read at face value and carries no flag: a caveat on every ordinary number
would train users to ignore it.

### 2.6 Statuses

A cell ends in exactly one of:

| Status | Meaning | In `data.csv`? |
|---|---|---|
| `extracted` | Typed, grounded, supported | Yes |
| `absent` | The model reported the field is not stated | Empty, correctly |
| `ungrounded` | Value given, quote not in the document | Withheld |
| `unsupported` | Quote real, value not derivable from it | Withheld |
| `invalid` | Value did not parse as its declared type | Withheld |
| `missing` | The model omitted the field | Withheld |
| `error` | The request failed | Withheld |

Withheld values are not discarded. They are in `provenance.csv` and
`results.json` with their reason. **The distribution of these statuses is a
diagnostic, not an afterthought.** A field that is mostly `ungrounded` usually
means the retrieval budget is too small; mostly `unsupported` usually means the
field is ambiguous between two columns of a table; mostly `absent` usually means
the schema wording does not match the corpus vocabulary.

---

## 3. Validation

None of the above establishes an error rate. Only hand coding does.

### 3.1 Sampling

`index sample` draws a seeded random sample, stratified by field, uniformly over
**all** cells of that field — including ones the model reported absent. This is
the point on which most informal validations fail: a sample drawn only from
non-empty cells can measure precision but is structurally incapable of measuring
recall, and an extractor that quietly drops a third of the observations looks
excellent under it.

The sheet is a CSV with three blank columns. `true_value` is what the document
says, **copied as written**, and is parsed with exactly the same rules as the
model's answer — symmetry is what makes the comparison fair. `true_absent` is
`yes` when the document does not state the field. `coder_note` is free text.

Each row carries a content-derived `cell_id`, so a sheet cannot be silently
misaligned by re-ordering rows or renaming files.

### 3.2 What is reported

**Accuracy**, with a Wilson score interval. Wilson rather than the normal
approximation because validation samples are small and accuracy is usually near
1, exactly where the normal interval misbehaves — it can exceed 1 and it
collapses to zero width at 100%.

**Detection precision, recall and F1**, treating the coder as ground truth for
whether the document states the field at all. These separate the two ways an
extractor fails: reporting something that is not there, and missing something
that is.

**Cohen's κ, only where it is defined.** κ is a chance-corrected agreement
statistic for *categorical* ratings. Index reports it for the presence/absence
decision on every field, and for the label choice on enum and boolean fields.
It refuses to report a "κ" for a continuous variable, which extraction papers
sometimes do and which is not meaningful. Where every rating falls in one
category, expected agreement is 1, κ is 0/0, and the report says "undefined (no
label variation)" rather than printing a spurious 1.0.

**Cluster bootstrap confidence intervals, resampling documents.** Cells from the
same filing are not independent: a document with an unusual table layout breaks
several fields at once. A cell-level interval is therefore too narrow, and the
test suite asserts that the clustered interval is wider than the naive one on a
synthetic corpus where it must be.

Absent-vs-absent counts as agreement. Correctly reporting a non-disclosure is a
right answer, and a metric that ignored it would reward an extractor that always
guesses.

### 3.3 How large a sample

There is no universal answer, but the arithmetic is simple and worth doing
before coding rather than after. For a Wilson interval of half-width roughly
±0.05 at an accuracy near 0.90, you need on the order of 130–150 cells per
field. At 0.95 accuracy, ~82. Below 50 per field the interval is wide enough
that "the extractor is 92% accurate" and "the extractor is 80% accurate" are not
distinguishable, and you should say so.

Because the interval is clustered by document, what matters is the number of
*documents* sampled, not only the number of cells. Fifty cells drawn from five
documents carry far less information than fifty drawn from fifty.

### 3.4 The baseline

`--provider rule` runs a keyword-and-regex extractor over the same schema, with
no model and no network. It is not trying to be good; it is there so that a
claim about the language model is a *comparative* claim. A study reporting "the
model achieved 94% accuracy" without saying what a regex achieves has not
established that the model was necessary. On the bundled test fixtures the rule
baseline reaches roughly 67% of cells, and the suite fails if it ever exceeds
85% — a schema a regex can solve is a schema that does not need this tool.

---

## 4. Reproducibility

Every run writes `manifest.json`: input files by content hash, the schema by
content hash plus its full canonical form, the model identifier and sampling
parameters, the prompt version, the retrieval and verification settings, the
library version, and the resulting status distribution.

`index compare a/manifest.json b/manifest.json` diffs two runs and names the one
thing that changed.

**What the manifest does not claim.** It does not assert that re-running produces
identical output. Hosted models are not deterministic even at temperature 0 with
a fixed seed, and pretending otherwise would be worse than useless. The manifest
records enough to *detect* that output has changed and to say precisely what
differed — and if the configuration is identical, `compare` says so explicitly:
"this is model non-determinism, not a configuration change."

For bitwise reproducibility you need the raw model responses. `RunManifest`
accepts a path to them and hashes the file, but the CLI does not yet write one,
so `responses_hash` is currently always null: the manifest documents the
configuration rather than the output.

Temperature is fixed at 0 and is not adjustable in the app. Extraction is a
measurement, not a creative task.

---

## 5. Two implementations

Index exists twice: a Python package for batch work and replication packages,
and a native Swift engine inside the macOS app. Shipping a Python interpreter in
a sandboxed App Store build is a bad trade, so the engine was ported.

That creates an obvious hazard — two implementations of a measurement instrument
that are supposed to agree, with nothing checking that they do.
`scripts/generate_fixtures.py` closes it. It runs the Python reference over a
battery of awkward inputs and writes the answers into
`IndexTests/GoldenFixtures.swift`; the XCTest suite asserts the Swift engine
reproduces every one, including `difflib` similarity ratios to 1e-12. CI runs
`--check`, so the fixtures cannot drift.

---

## 6. Known limitations

Stated plainly, because a tool that claims to make extraction auditable should
be auditable about itself.

1. **Tables are read as text.** Neither engine reconstructs table structure. A
   figure in a wide table with several year columns is retrieved and quoted
   correctly, but choosing the right column rests on the model and on the
   field's `guidance`. §2.5 cannot help: every column of the row is in the
   quoted passage, so any of them "supports" the value. This is the single
   largest source of residual error, and it is what the validation sample is
   for.

2. **Boolean and enum fields get no value-support check** (§2.5). They are
   grounded but not verified against their passage.

3. **Scanned PDFs are rejected, not OCR'd.** Deliberate: OCR error would be
   silently attributed to the extractor.

4. **Grounding is monolingual in its normalisation rules.** The folding tables
   cover Latin-script European typography. A CJK or Arabic corpus would need
   them extended.

5. **The 0.82 threshold is calibrated on a synthetic battery**, not on a large
   labelled corpus of real filings. It separates cleanly on that battery with a
   wide margin, but it is a defensible default rather than an estimated optimum.

6. **`source_scale` is declared per field, not detected per document.** A corpus
   mixing conventions *without* inline scale words will be misread, and the
   flag on assumed-scale readings is the only warning.

7. **Retrieval can exclude the answer.** If the passage is never sent, the model
   correctly reports absence, and nothing in the output distinguishes that from a
   genuine non-disclosure. Raising `--max-excerpt-chars` and re-running is the
   check; a large gap between the two runs means the budget was binding.

8. **`occurrences` is a floor, not a count.** The exact matcher stops counting at
   64, and the fuzzy path always reports one occurrence — so the ambiguity flag
   never fires on a fuzzy match.

9. **The CLI does not yet store raw responses**, so `responses_hash` in the
   manifest is always null. See §4.

---

## 7. What to write in a paper

A defensible paragraph looks roughly like this, with your own numbers:

> Variables were extracted from *N* filings using Index v1.0 (schema hash
> `4a1000a809b8`), which requires each extracted value to be accompanied by a
> verbatim passage from the source; values whose passage could not be located in
> the document, or whose figure could not be derived from that passage, were
> withheld (*x*% of cells). Extraction used *model* at temperature 0. Two
> authors independently hand-coded a random sample of *n* cells per variable
> drawn uniformly from all documents; agreement with the extractor was *a*%
> (95% CI [*l*, *u*], bootstrap clustered by document), with detection recall
> *r* and Cohen's κ of *k* on the presence decision. The run manifest, the
> hand-coded sample and the extraction schema are in the replication package.

The parts that make it defensible are the withholding rate, the sampling being
uniform over all cells, the clustering, and the manifest being available. Report
all four.

---

## References

The design draws on standard practice rather than anything novel:

- Wilson, E. B. (1927). Probable inference, the law of succession, and
  statistical inference. *JASA* 22(158), 209–212.
- Cohen, J. (1960). A coefficient of agreement for nominal scales.
  *Educational and Psychological Measurement* 20(1), 37–46.
- Cameron, A. C., Gelbach, J. B., & Miller, D. L. (2008). Bootstrap-based
  improvements for inference with clustered errors. *Review of Economics and
  Statistics* 90(3), 414–427.
- Robertson, S., & Zaragoza, H. (2009). The probabilistic relevance framework:
  BM25 and beyond. *Foundations and Trends in Information Retrieval* 3(4).
- Ratcliff, J. W., & Metzener, D. (1988). Pattern matching: the gestalt
  approach. *Dr. Dobb's Journal* 13(7).
