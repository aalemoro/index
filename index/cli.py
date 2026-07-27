"""Command-line interface.

Eight commands, each doing one thing:

===============  ==========================================================
``init``         write a starter schema to edit
``doctor``       check the environment before spending anything
``models``       list what the endpoint currently serves
``extract``      run a schema over PDFs, writing data + provenance + manifest
``explain``      show why a passage was retrieved and how a value was grounded
``sample``       draw a seeded sample for hand coding
``validate``     score hand labels and write the agreement report
``compare``      diff two run manifests
===============  ==========================================================

Every command that costs money prints what it is about to do and can be stopped
with ``--dry-run``.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from . import __version__

EPILOG = """\
examples:
  index init schemas/my_study.yaml
  index doctor
  index extract schemas/my_study.yaml filings/*.pdf --out runs/2026-07
  index explain schemas/my_study.yaml filings/report.pdf --field total_assets
  index sample runs/2026-07/results.json schemas/my_study.yaml -n 50 --out coding.csv
  index validate runs/2026-07/results.json schemas/my_study.yaml coding.csv --out runs/2026-07/validation
  index compare runs/2026-06/manifest.json runs/2026-07/manifest.json

Set NVIDIA_API_KEY for the default provider. Get a key at build.nvidia.com.
"""

STARTER_SCHEMA = """\
# An Index extraction schema.
#
# Edit the fields below, then run:
#   index extract this_file.yaml your_documents/*.pdf --out runs/first
#
# Every field becomes one column of the output dataset. Write `description`
# and `guidance` the way you would brief a research assistant: say which
# figure to prefer and what to ignore. Those words are both the prompt the
# model sees and the query used to find the right pages, so vague wording
# costs accuracy twice.

name: example_study
version: 1
description: A starter schema. Replace these fields with your own.

instructions: >
  These documents are annual reports filed by European banks. Figures are
  consolidated unless stated otherwise. Where a statement shows two years side
  by side, the current reporting period is the left-hand column.

fields:
  - name: entity_name
    type: string
    description: Legal name of the reporting entity, as printed on the cover.
    required: true

  - name: reporting_date
    type: date
    description: Balance sheet date of the period being reported.
    dayfirst: true
    required: true

  - name: total_assets
    type: currency
    unit: millions
    description: Total consolidated assets at the reporting date.
    guidance: >
      Take the consolidated balance sheet, not the parent-only one. Copy the
      figure exactly as printed, including its scale word; do not convert.
    examples: ["EUR 1,284.6 million", "1.284,6"]

  - name: auditor
    type: enum
    choices: [Deloitte, EY, KPMG, PwC, BDO, other, not stated]
    description: Firm signing the audit opinion.

  - name: going_concern_flag
    type: boolean
    description: >
      True if the report contains a material uncertainty related to going
      concern. False if going concern is affirmed without qualification.
"""


# =============================================================================
# helpers
# =============================================================================


def _eprint(message: str) -> None:
    print(message, file=sys.stderr)


def _expand(patterns: Sequence[str]) -> List[Path]:
    """Resolve file arguments, expanding globs and directories.

    Shells expand globs themselves, but Windows does not and neither does a
    quoted argument, so it is handled here too. Results are sorted, because run
    order must not depend on directory iteration order.
    """
    out: List[Path] = []
    for pattern in patterns:
        path = Path(pattern).expanduser()
        if path.is_dir():
            out.extend(sorted(path.rglob("*.pdf")))
        elif any(ch in pattern for ch in "*?["):
            base = path.parent if path.parent != Path("") else Path(".")
            out.extend(sorted(base.glob(path.name)))
        else:
            out.append(path)
    seen: set = set()
    unique: List[Path] = []
    for path in out:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return unique


def _fail(message: str, code: int = 1) -> int:
    _eprint(f"index: {message}")
    return code


# =============================================================================
# commands
# =============================================================================


def cmd_init(args: argparse.Namespace) -> int:
    path = Path(args.path)
    if path.exists() and not args.force:
        return _fail(f"{path} already exists (use --force to overwrite)")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(STARTER_SCHEMA, encoding="utf-8")
    print(f"wrote {path}")
    print("edit the fields, then run:")
    print(f"  index extract {path} your_documents/*.pdf --out runs/first")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """Check everything that can be checked without spending a token."""
    print(f"index {__version__}  (python {sys.version.split()[0]})")
    ok = True

    print("\ndependencies")
    for module, purpose in (
        ("pdfplumber", "PDF text and word boxes"),
        ("pydantic", "schema validation"),
        ("yaml", "schema files"),
        ("httpx", "HTTP client"),
        ("openpyxl", "XLSX export (optional)"),
    ):
        try:
            __import__(module)
            print(f"  ok      {module:12s} {purpose}")
        except ImportError:
            optional = "optional" in purpose
            print(f"  {'warn ' if optional else 'MISS '}   {module:12s} {purpose}")
            ok = ok and optional

    print("\ncredentials")
    found = False
    for variable in ("NVIDIA_API_KEY", "NGC_API_KEY", "OPENAI_API_KEY"):
        value = os.environ.get(variable)
        if value:
            print(f"  ok      {variable} is set ({value[:7]}...{value[-4:]})")
            found = True
        else:
            print(f"  --      {variable} not set")
    if not found:
        print("\n  No API key found. Offline commands still work, and you can run")
        print("  extraction against the `rule` provider with no key at all:")
        print("    index extract schema.yaml docs/*.pdf --provider rule --out runs/baseline")
        print("  For a model, get a key at https://build.nvidia.com and run:")
        print("    export NVIDIA_API_KEY=nvapi-...")

    if args.schema:
        print("\nschema")
        try:
            from .schema import load_schema

            schema = load_schema(args.schema)
            print(f"  ok      {schema.name} v{schema.version}, "
                  f"{len(schema.fields)} fields, hash {schema.short_hash}")
        except Exception as exc:
            print(f"  FAIL    {exc}")
            ok = False

    print("\n" + ("all good" if ok else "some checks failed"))
    return 0 if ok else 1


def cmd_models(args: argparse.Namespace) -> int:
    from .backends import RECOMMENDED_MODELS, BackendError, NIMBackend
    from .backends.openai_compat import OpenAICompatBackend

    try:
        if args.provider in {"nim", "nvidia"}:
            backend = NIMBackend("meta/llama-3.3-70b-instruct", api_key=args.api_key)
        else:
            if not args.base_url:
                return _fail("--base-url is required for this provider")
            backend = OpenAICompatBackend(
                "unused", api_key=args.api_key, base_url=args.base_url
            )
        models = backend.list_models()
    except BackendError as exc:
        return _fail(str(exc))

    print(f"{len(models)} models available:\n")
    for model in models:
        note = RECOMMENDED_MODELS.get(model, "")
        print(f"  {model}" + (f"\n      {note}" if note else ""))
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    from .backends import BackendError, build_backend
    from .document import load_document
    from .export import write_json, write_long_csv, write_wide_csv, write_xlsx
    from .extract import ExtractionSettings, Extractor
    from .manifest import RunManifest, write_manifest
    from .schema import load_schema

    try:
        schema = load_schema(args.schema)
    except (FileNotFoundError, ValueError) as exc:
        return _fail(str(exc))

    paths = _expand(args.documents)
    missing = [p for p in paths if not p.is_file()]
    if missing:
        return _fail(f"no such file: {missing[0]}")
    if not paths:
        return _fail("no documents matched")

    out_dir = Path(args.out)
    print(
        f"schema  {schema.name} v{schema.version} ({schema.short_hash}), "
        f"{len(schema.fields)} fields"
    )
    print(f"input   {len(paths)} document(s)")
    print(f"output  {out_dir}/")

    settings = ExtractionSettings(
        max_excerpt_chars=args.max_excerpt_chars,
        fields_per_call=args.fields_per_call,
        min_grounding_ratio=args.min_grounding_ratio,
        require_grounding=not args.allow_ungrounded,
        require_value_support=not args.allow_unsupported,
    )

    try:
        backend = build_backend(
            args.provider,
            args.model,
            api_key=args.api_key,
            base_url=args.base_url,
            temperature=args.temperature,
            seed=args.seed,
            max_tokens=args.max_tokens,
        )
    except BackendError as exc:
        return _fail(str(exc))

    calls = len(paths) * max(1, -(-len(schema.fields) // settings.fields_per_call))
    print(f"model   {backend.info.describe()}")
    print(f"plan    about {calls} model call(s)")

    if args.dry_run:
        print("\ndry run: nothing was sent. Drop --dry-run to execute.")
        return 0

    extractor = Extractor(
        schema, backend, settings=settings, on_progress=lambda m: print(f"  {m}")
    )

    print()
    results = []
    for path in paths:
        try:
            document = load_document(path)
        except Exception as exc:  # noqa: BLE001 - one bad file must not end the run
            # pdfplumber raises its own exception types for a corrupt or
            # non-PDF file. Letting those propagate would abort a 500-document
            # run over one bad file, with a traceback rather than a message.
            _eprint(f"  skipped {path.name}: {exc}")
            continue
        results.append(extractor.extract(document))

    if not results:
        return _fail("no documents could be parsed")

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = RunManifest.build(
        schema=schema,
        backend_info=backend.info,
        settings=settings,
        results=results,
        notes=args.notes,
    )

    write_wide_csv(results, schema, out_dir / "data.csv")
    write_long_csv(results, schema, out_dir / "provenance.csv")
    write_json(results, out_dir / "results.json", manifest=json.loads(manifest.to_json()))
    write_manifest(manifest, out_dir / "manifest.json")
    written = ["data.csv", "provenance.csv", "results.json", "manifest.json"]

    if args.xlsx:
        try:
            write_xlsx(results, schema, out_dir / "data.xlsx")
            written.append("data.xlsx")
        except ImportError:
            _eprint("  openpyxl not installed; skipped data.xlsx")

    print("\n" + manifest.summary())
    print("\nwrote " + ", ".join(f"{out_dir}/{name}" for name in written))

    if manifest.totals.get("accepted", 0) == 0:
        _eprint(
            "\nNothing was extracted. Every cell failed, which usually means the "
            "model, the key or the endpoint is misconfigured rather than that the "
            "documents are empty. See the errors in results.json."
        )
        return 2

    review = manifest.totals.get("needs_review", 0)
    if review:
        print(
            f"\n{review} cell(s) need review. They are in provenance.csv with a "
            f"status of ungrounded, unsupported or invalid, and are excluded "
            f"from data.csv."
        )
    print(
        f"\nnext: index sample {out_dir}/results.json {args.schema} "
        f"-n 50 --out coding.csv"
    )
    return 0


def cmd_explain(args: argparse.Namespace) -> int:
    """Show the retrieval ranking and grounding detail for one document."""
    from .document import load_document
    from .grounding import Grounder
    from .retrieval import SegmentRanker, field_terms, select_segments
    from .schema import load_schema

    try:
        schema = load_schema(args.schema)
        document = load_document(args.document)
    except (FileNotFoundError, ValueError) as exc:
        return _fail(str(exc))

    try:
        fields = [schema.field(args.field)] if args.field else list(schema.fields)
    except KeyError:
        return _fail(
            f"schema {schema.name!r} has no field {args.field!r}. "
            f"Available: {', '.join(schema.field_names)}"
        )

    print(f"{document.path.name}: {document.page_count} pages, "
          f"{len(document.text):,} chars, {len(document.segments)} segments")
    print(f"sha256 {document.sha256}\n")

    terms: List[str] = []
    for spec in fields:
        for term in field_terms(spec):
            if term not in terms:
                terms.append(term)
    print(f"query terms ({len(terms)}): {', '.join(terms[:24])}"
          + (" ..." if len(terms) > 24 else ""))

    ranker = SegmentRanker(document)
    ranking = ranker.score_query(terms)
    print(f"\ntop {min(args.top, len(ranking))} segments by BM25:\n")
    for scored in ranking[: args.top]:
        preview = " ".join(scored.segment.text.split())[:150]
        print(f"  {scored.score:7.3f}  {scored.segment.id:>10}  p.{scored.segment.page}"
              f"  [{', '.join(scored.matched[:6])}]")
        print(f"           {preview}...")

    selected, _ = select_segments(document, fields, max_chars=args.max_excerpt_chars)
    print(f"\nselected {len(selected)} segment(s), "
          f"{sum(len(s.text) for s in selected):,} chars, "
          f"pages {sorted({s.page for s in selected})}")
    print("  " + ", ".join(s.id for s in selected))

    if args.quote:
        grounder = Grounder(document, min_ratio=args.min_grounding_ratio)
        result = grounder.ground(args.quote)
        print(f"\ngrounding {args.quote!r}:")
        print(f"  grounded  {result.grounded}")
        print(f"  method    {result.method}")
        print(f"  ratio     {result.ratio:.4f}")
        if result.span:
            print(f"  page      {result.span.page}")
            print(f"  span      [{result.span.char_start}-{result.span.char_end}]")
            print(f"  source    {' '.join(result.span.text.split())[:200]}")
        if result.note:
            print(f"  note      {result.note}")
    return 0


def cmd_sample(args: argparse.Namespace) -> int:
    from .extract import load_results
    from .schema import load_schema
    from .validate import draw_sample, write_sample_csv

    try:
        schema = load_schema(args.schema)
        results = load_results(args.results)
    except (FileNotFoundError, ValueError) as exc:
        return _fail(str(exc))

    if not results:
        return _fail(f"{args.results} contains no results")

    cells = draw_sample(
        results, schema, per_field=args.n, seed=args.seed, fields=args.fields
    )
    if not cells:
        return _fail("nothing to sample")

    path = write_sample_csv(cells, args.out)
    per_field = len({c.field for c in cells})
    print(f"drew {len(cells)} cell(s) across {per_field} field(s) "
          f"from {len(results)} document(s), seed {args.seed}")
    print(f"wrote {path}\n")
    print("Now open it and fill in three columns for each row:")
    print("  true_value   what the document actually says, copied as written")
    print("  true_absent  yes, if the document does not state this field at all")
    print("  coder_note   anything worth a footnote later")
    print("\nLeave a row entirely blank to skip it; partial sheets still validate.")
    print(f"\nthen: index validate {args.results} {args.schema} {path} --out validation")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    from .extract import load_results
    from .schema import load_schema
    from .validate import read_labels, validate as run_validation

    try:
        schema = load_schema(args.schema)
        results = load_results(args.results)
        labels = read_labels(args.labels)
    except (FileNotFoundError, ValueError) as exc:
        return _fail(str(exc))

    if not labels:
        return _fail(
            f"{args.labels} has no completed rows. Fill in true_value or "
            f"true_absent for at least a few cells first."
        )

    run_id = ""
    manifest_path = Path(args.results).with_name("manifest.json")
    if manifest_path.is_file():
        try:
            run_id = json.loads(manifest_path.read_text(encoding="utf-8")).get("run_id", "")
        except (ValueError, OSError):
            pass

    report = run_validation(
        results,
        labels,
        schema,
        run_id=run_id,
        seed=args.seed,
        replications=args.replications,
    )

    if report.n_labelled == 0:
        return _fail(
            f"none of the {len(labels)} coded rows in {Path(args.labels).name} match a "
            f"cell in {Path(args.results).name}. The cell_id column ties a sheet to "
            f"the run it was drawn from, so this usually means the sheet came from a "
            f"different run. Re-draw it with `index sample`."
        )

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    markdown_path = out.with_suffix(".md")
    json_path = out.with_suffix(".json")
    markdown_path.write_text(report.to_markdown(), encoding="utf-8")
    json_path.write_text(report.to_json(), encoding="utf-8")

    print(report.to_markdown())
    print(f"wrote {markdown_path} and {json_path}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    from .manifest import compare, load_manifest

    try:
        left = load_manifest(args.left)
        right = load_manifest(args.right)
    except (FileNotFoundError, ValueError, TypeError) as exc:
        return _fail(str(exc))

    print(f"A  {left.run_id}  {left.created_at}")
    print(f"B  {right.run_id}  {right.created_at}\n")
    for line in compare(left, right):
        print(f"  {line}")
    return 0


# =============================================================================
# parser
# =============================================================================


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="index",
        description="Auditable data extraction from financial and regulatory PDFs.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"index {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")

    def add_backend_options(sub: argparse.ArgumentParser) -> None:
        group = sub.add_argument_group("model")
        group.add_argument(
            "--provider",
            default="nim",
            help="nim (default), openai-compatible, or rule for the offline baseline",
        )
        group.add_argument("--model", default=None, help="provider model identifier")
        group.add_argument("--api-key", default=None, help="overrides the environment")
        group.add_argument("--base-url", default=None, help="endpoint root including /v1")
        group.add_argument(
            "--temperature",
            type=float,
            default=0.0,
            help="keep at 0 for extraction (default: 0)",
        )
        group.add_argument("--seed", type=int, default=0, help="forwarded to the provider")
        group.add_argument("--max-tokens", type=int, default=1536)

    # init
    p = subparsers.add_parser("init", help="write a starter schema")
    p.add_argument("path", nargs="?", default="schema.yaml")
    p.add_argument("--force", action="store_true", help="overwrite an existing file")
    p.set_defaults(func=cmd_init)

    # doctor
    p = subparsers.add_parser("doctor", help="check dependencies, keys and a schema")
    p.add_argument("--schema", default=None, help="also validate this schema file")
    p.set_defaults(func=cmd_doctor)

    # models
    p = subparsers.add_parser("models", help="list models the endpoint serves")
    p.add_argument("--provider", default="nim")
    p.add_argument("--api-key", default=None)
    p.add_argument("--base-url", default=None)
    p.set_defaults(func=cmd_models)

    # extract
    p = subparsers.add_parser("extract", help="run a schema over documents")
    p.add_argument("schema")
    p.add_argument("documents", nargs="+", help="PDF files, globs or directories")
    p.add_argument("--out", "-o", default="run", help="output directory (default: run)")
    p.add_argument("--xlsx", action="store_true", help="also write data.xlsx")
    p.add_argument("--notes", default="", help="free text stored in the manifest")
    p.add_argument("--dry-run", action="store_true", help="plan the run without calling")
    add_backend_options(p)
    group = p.add_argument_group("pipeline")
    group.add_argument("--max-excerpt-chars", type=int, default=24_000)
    group.add_argument("--fields-per-call", type=int, default=8)
    group.add_argument("--min-grounding-ratio", type=float, default=0.82)
    group.add_argument(
        "--allow-ungrounded",
        action="store_true",
        help="accept values whose evidence is not in the source (not recommended)",
    )
    group.add_argument(
        "--allow-unsupported",
        action="store_true",
        help="skip the check that the value is derivable from its evidence",
    )
    p.set_defaults(func=cmd_extract)

    # explain
    p = subparsers.add_parser("explain", help="show retrieval and grounding detail")
    p.add_argument("schema")
    p.add_argument("document")
    p.add_argument("--field", default=None, help="restrict to one field")
    p.add_argument("--quote", default=None, help="try to ground this passage")
    p.add_argument("--top", type=int, default=8)
    p.add_argument("--max-excerpt-chars", type=int, default=24_000)
    p.add_argument("--min-grounding-ratio", type=float, default=0.82)
    p.set_defaults(func=cmd_explain)

    # sample
    p = subparsers.add_parser("sample", help="draw a sample for hand coding")
    p.add_argument("results", help="results.json from a run")
    p.add_argument("schema")
    p.add_argument("-n", type=int, default=50, help="cells per field (default: 50)")
    p.add_argument("--seed", type=int, default=20260727)
    p.add_argument("--fields", nargs="*", default=None, help="restrict to these fields")
    p.add_argument("--out", "-o", default="coding.csv")
    p.set_defaults(func=cmd_sample)

    # validate
    p = subparsers.add_parser("validate", help="score hand labels")
    p.add_argument("results")
    p.add_argument("schema")
    p.add_argument("labels", help="the completed coding CSV")
    p.add_argument("--out", "-o", default="validation")
    p.add_argument("--seed", type=int, default=20260727)
    p.add_argument("--replications", type=int, default=2000)
    p.set_defaults(func=cmd_validate)

    # compare
    p = subparsers.add_parser("compare", help="diff two run manifests")
    p.add_argument("left")
    p.add_argument("right")
    p.set_defaults(func=cmd_compare)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        _eprint("\ninterrupted")
        return 130
    except BrokenPipeError:  # pragma: no cover - piping into head
        return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
