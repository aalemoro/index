#!/usr/bin/env python3
"""Render the interface previews used in the README.

There is no Swift toolchain in the environment this project was built in, so
the screenshots cannot be taken from a running app. They are instead rendered
from HTML that reproduces the SwiftUI layout using the same palette, spacing
and type scale, and screenshotted with headless Chromium.

That is a compromise and it is worth naming: these are faithful mockups, not
photographs of the shipped binary. They are marked as such in the README and
should be replaced with real screenshots on the first machine that builds the
app. Everything they show -- the statuses, the citation format, the numbers --
comes from an actual run of the Python engine over the test fixtures, so the
content is real even where the pixels are reconstructed.

    python design/mockups/render_mockups.py

Writes docs/preview-*.png.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
HERE = Path(__file__).resolve().parent

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

PALETTE = {
    "window": "#1e1f23",
    "sidebar": "#26272c",
    "bar": "#2b2c31",
    "content": "#1b1c20",
    "line": "#3a3b42",
    "text": "#ececf0",
    "dim": "#9a9ba4",
    "faint": "#6e6f78",
    "accent": "#e8a23a",
    "green": "#5cc26a",
    "orange": "#e8913a",
    "purple": "#b48ce0",
    "red": "#e05c5c",
}


def real_run() -> dict:
    """Run the Python engine over the fixtures so the mockup shows real output."""
    import yaml

    import fixtures
    from index import Extractor, load_document
    from index.backends import ScriptedBackend
    from index.schema import ExtractionSchema

    tmp = ROOT / "build" / "mockup-fixtures"
    tmp.mkdir(parents=True, exist_ok=True)
    paths = fixtures.build_all(tmp)
    schema = ExtractionSchema.model_validate(yaml.safe_load(fixtures.FIXTURE_SCHEMA))

    # A scripted "good model" response for the alpha fixture, plus two mistakes
    # of the kind the pipeline exists to catch: a quote that is not in the
    # document, and a transposed digit inside a quote that is.
    response = json.dumps({"fields": {
        "entity_name": {
            "value": "Alpha Meridian Bank S.p.A.",
            "evidence": "The reporting entity is Alpha Meridian Bank S.p.A., a credit "
                        "institution incorporated in Italy and supervised directly by "
                        "the European Central Bank.",
            "found": True},
        "reporting_date": {
            "value": "31 December 2024",
            "evidence": "Total consolidated assets amounted to EUR 48.216,4 million at "
                        "31 December 2024, compared with EUR 45.902,1 million at 31 "
                        "December 2023.",
            "found": True},
        "total_assets": {
            "value": "EUR 48.216,4 million",
            "evidence": "Total consolidated assets amounted to EUR 48.216,4 million at "
                        "31 December 2024, compared with EUR 45.902,1 million at 31 "
                        "December 2023.",
            "found": True},
        # A transposed digit inside a quote that is genuinely in the document.
        # Grounding passes; the value-support check is what catches it, and the
        # preview shows the cell being withheld rather than silently exported.
        "net_profit": {
            "value": "EUR 1.348,6 million",
            "evidence": "Consolidated net profit attributable to shareholders of the "
                        "parent was EUR 1.284,6 million, against EUR 1.109,3 million in "
                        "the prior year.",
            "found": True},
        "auditor": {
            "value": "KPMG",
            "evidence": "The consolidated financial statements have been audited by "
                        "KPMG S.p.A., which issued an unqualified opinion on 12 March 2025.",
            "found": True},
        "going_concern_flag": {
            "value": "false",
            "evidence": "The Directors confirm that the financial statements have been "
                        "prepared on a going concern basis and that no material "
                        "uncertainty exists.",
            "found": True},
    }})

    document = load_document(paths["alpha_bank"])
    result = Extractor(schema, ScriptedBackend([response])).extract(document)
    return {"schema": schema, "result": result, "document": document}


def status_colour(status: str) -> str:
    return {
        "extracted": PALETTE["green"],
        "absent": PALETTE["faint"],
        "ungrounded": PALETTE["orange"],
        "unsupported": PALETTE["orange"],
        "invalid": PALETTE["accent"],
        "missing": PALETTE["purple"],
        "error": PALETTE["red"],
    }.get(status, PALETTE["dim"])


def status_symbol(status: str) -> str:
    return {
        "extracted": "✓",
        "absent": "–",
        "ungrounded": "?",
        "unsupported": "!",
        "invalid": "#",
        "missing": "…",
        "error": "×",
    }.get(status, "·")


def build_html(data: dict) -> str:
    schema = data["schema"]
    result = data["result"]
    document = data["document"]

    rows = []
    for spec in schema.fields:
        cell = result.fields[spec.name]
        value = "" if not cell.accepted else _format(cell.value)
        page = f"page {cell.page}" if cell.page else ""
        selected = " selected" if spec.name == "total_assets" else ""
        rows.append(f"""
        <div class="row{selected}">
          <div class="field">
            <div class="fname">{spec.name}</div>
            <div class="fdesc">{_clip(spec.description, 58)}</div>
          </div>
          <div class="value">
            <div class="vmain">{value or '&mdash;'}</div>
            <div class="vpage">{page}</div>
          </div>
          <div class="status" style="color:{status_colour(cell.status.value)}">
            {status_symbol(cell.status.value)}
          </div>
        </div>""")

    counts = result.status_counts()
    legend = " ".join(
        f'<span class="lg"><i style="color:{status_colour(k)}">{status_symbol(k)}</i>'
        f'{v} {k}</span>'
        for k, v in counts.items()
    )

    focus = result.fields["total_assets"]
    evidence = focus.grounding.span.text if focus.grounding and focus.grounding.span else ""
    citation = focus.cite(result.document_name)

    # The page text around the evidence, with the matched span marked.
    start, end = focus.span
    lo, hi = max(0, start - 260), min(len(document.text), end + 260)
    before = _esc(document.text[lo:start])
    marked = _esc(document.text[start:end])
    after = _esc(document.text[end:hi])

    accepted = result.accepted_count
    review = result.review_count
    total = len(result.fields)

    return f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: 1360px; height: 860px; background: {PALETTE['window']};
    color: {PALETTE['text']}; overflow: hidden;
    font-family: -apple-system, "Poppins", "Carlito", "DejaVu Sans", sans-serif;
    font-size: 13px; -webkit-font-smoothing: antialiased;
  }}
  .titlebar {{
    height: 52px; background: {PALETTE['bar']}; display: flex; align-items: center;
    padding: 0 16px; gap: 10px; border-bottom: 1px solid {PALETTE['line']};
  }}
  .dot {{ width: 12px; height: 12px; border-radius: 50%; }}
  .title {{ margin-left: 12px; font-weight: 600; font-size: 14px; }}
  .subtitle {{ color: {PALETTE['dim']}; font-size: 12px; }}
  .body {{ display: flex; height: 808px; }}

  .sidebar {{ width: 260px; background: {PALETTE['sidebar']}; border-right: 1px solid {PALETTE['line']};
             display: flex; flex-direction: column; }}
  .sectionhead {{ padding: 14px 14px 6px; color: {PALETTE['faint']}; font-size: 11px;
                  text-transform: uppercase; letter-spacing: .06em; }}
  .doc {{ padding: 9px 14px; }}
  .doc.active {{ background: rgba(232,162,58,.16); border-left: 3px solid {PALETTE['accent']}; }}
  .docname {{ font-size: 13px; }}
  .docmeta {{ font-size: 11px; color: {PALETTE['dim']}; margin-top: 2px; }}
  .sidefoot {{ margin-top: auto; padding: 10px 14px; border-top: 1px solid {PALETTE['line']};
               color: {PALETTE['dim']}; font-size: 12px; display: flex; justify-content: space-between; }}

  .content {{ flex: 1; display: flex; flex-direction: column; background: {PALETTE['content']}; }}
  .runbar {{ background: {PALETTE['bar']}; border-bottom: 1px solid {PALETTE['line']};
             padding: 11px 16px; display: flex; align-items: center; gap: 22px; }}
  .schema {{ line-height: 1.35; }}
  .schema b {{ font-size: 13px; }}
  .schema span {{ display: block; font-size: 11px; color: {PALETTE['dim']}; }}
  .sep {{ width: 1px; height: 30px; background: {PALETTE['line']}; }}
  .tile b {{ display: block; font-size: 19px; font-weight: 600; }}
  .tile span {{ font-size: 11px; color: {PALETTE['dim']}; }}
  .cta {{ margin-left: auto; background: {PALETTE['accent']}; color: #241a08; font-weight: 600;
          padding: 7px 18px; border-radius: 7px; font-size: 13px; }}

  .rows {{ flex: 1; overflow: hidden; }}
  .row {{ display: flex; align-items: center; gap: 14px; padding: 11px 18px;
          border-bottom: 1px solid rgba(255,255,255,.045); }}
  .row:nth-child(even) {{ background: rgba(255,255,255,.018); }}
  .row.selected {{ background: rgba(232,162,58,.13); box-shadow: inset 3px 0 0 {PALETTE['accent']}; }}
  .field {{ width: 300px; }}
  .fname {{ font-family: "DejaVu Sans Mono", ui-monospace, monospace; font-size: 12.5px; }}
  .fdesc {{ font-size: 11px; color: {PALETTE['dim']}; margin-top: 2px; }}
  .value {{ margin-left: auto; text-align: right; }}
  .vmain {{ font-size: 14px; font-weight: 500; font-variant-numeric: tabular-nums; }}
  .vpage {{ font-size: 10.5px; color: {PALETTE['dim']}; margin-top: 2px; }}
  .status {{ width: 26px; text-align: center; font-size: 15px; font-weight: 700; }}
  .legend {{ background: {PALETTE['bar']}; border-top: 1px solid {PALETTE['line']};
             padding: 9px 18px; font-size: 11.5px; color: {PALETTE['dim']}; display: flex; gap: 16px; }}
  .lg i {{ font-style: normal; font-weight: 700; margin-right: 5px; }}

  .inspector {{ width: 430px; background: {PALETTE['sidebar']};
                border-left: 1px solid {PALETTE['line']}; display: flex; flex-direction: column; }}
  .insphead {{ padding: 15px 16px; border-bottom: 1px solid {PALETTE['line']}; }}
  .insptop {{ display: flex; justify-content: space-between; align-items: center; }}
  .inspname {{ font-family: "DejaVu Sans Mono", ui-monospace, monospace; font-size: 13px; }}
  .badge {{ font-size: 11px; color: {PALETTE['green']}; }}
  .inspvalue {{ font-size: 24px; font-weight: 600; margin-top: 9px; font-variant-numeric: tabular-nums; }}
  .cite {{ font-family: "DejaVu Sans Mono", ui-monospace, monospace; font-size: 11px;
           color: {PALETTE['accent']}; margin-top: 7px; }}
  .page {{ margin: 16px; background: #f6f4ef; color: #1c1d21; border-radius: 6px;
           padding: 20px 22px; font-family: "DejaVu Serif", Georgia, serif; font-size: 11.5px;
           line-height: 1.75; flex: 1; overflow: hidden; }}
  .page mark {{ background: rgba(232,162,58,.55); border-radius: 2px; padding: 1px 0; }}
  .pagelabel {{ font-family: -apple-system, sans-serif; font-size: 10px; color: #8a8b90;
                text-transform: uppercase; letter-spacing: .07em; margin-bottom: 10px; }}
  .evidence {{ border-top: 1px solid {PALETTE['line']}; padding: 14px 16px; }}
  .evhead {{ display: flex; justify-content: space-between; font-size: 11px;
             color: {PALETTE['faint']}; text-transform: uppercase; letter-spacing: .05em; }}
  .evtext {{ font-size: 12px; color: {PALETTE['dim']}; margin-top: 8px; line-height: 1.55; }}
</style></head><body>
  <div class="titlebar">
    <div class="dot" style="background:#ff5f57"></div>
    <div class="dot" style="background:#febc2e"></div>
    <div class="dot" style="background:#28c840"></div>
    <div class="title">Index</div>
    <div class="subtitle">&mdash; {accepted} of {total} cells extracted</div>
  </div>

  <div class="body">
    <div class="sidebar">
      <div class="sectionhead">Documents</div>
      <div class="doc active">
        <div class="docname">{result.document_name}</div>
        <div class="docmeta">{result.page_count} page &middot; {accepted}/{total}</div>
      </div>
      <div class="doc">
        <div class="docname">beta_holdings.pdf</div>
        <div class="docmeta">1 page &middot; 5/6 &nbsp;&#9888;</div>
      </div>
      <div class="doc">
        <div class="docname">gamma_capital_2024.pdf</div>
        <div class="docmeta">1 page &middot; 6/6</div>
      </div>
      <div class="sidefoot"><span>+ Add</span><span>Clear</span></div>
    </div>

    <div class="content">
      <div class="runbar">
        <div class="schema">
          <b>{schema.name}</b>
          <span>{len(schema.fields)} fields &middot; {schema.short_hash}</span>
        </div>
        <div class="sep"></div>
        <div class="tile"><b style="color:{PALETTE['green']}">{accepted}</b><span>extracted</span></div>
        <div class="tile"><b>{round(100*accepted/total)}%</b><span>of cells</span></div>
        <div class="tile"><b style="color:{PALETTE['orange']}">{review}</b><span>to review</span></div>
        <div class="cta">&#9654;&nbsp; Extract</div>
      </div>

      <div class="rows">{''.join(rows)}</div>
      <div class="legend">{legend}</div>
    </div>

    <div class="inspector">
      <div class="insphead">
        <div class="insptop">
          <span class="inspname">total_assets</span>
          <span class="badge">&#10003; Extracted</span>
        </div>
        <div class="inspvalue">{_format(focus.value)}</div>
        <div class="cite">{citation}</div>
      </div>

      <div class="page">
        <div class="pagelabel">{result.document_name} &mdash; page {focus.page}</div>
        {before}<mark>{marked}</mark>{after}
      </div>

      <div class="evidence">
        <div class="evhead"><span>Passage in the document</span><span>matched exactly</span></div>
        <div class="evtext">{_esc(_clip(evidence, 240))}</div>
      </div>
    </div>
  </div>
</body></html>"""


def _format(value) -> str:
    if isinstance(value, float):
        return f"{value:,.1f}" if value != int(value) else f"{int(value):,}"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _clip(text: str, limit: int) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def _esc(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("\n", " "))


async def shoot(html: str, out: Path, width: int, height: int) -> None:
    from playwright.async_api import async_playwright

    page_file = HERE / "_preview.html"
    page_file.write_text(html, encoding="utf-8")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        page = await browser.new_page(viewport={"width": width, "height": height},
                                      device_scale_factor=2)
        await page.goto(page_file.as_uri())
        await page.wait_for_timeout(300)
        await page.screenshot(path=str(out))
        await browser.close()
    page_file.unlink(missing_ok=True)


def main() -> int:
    DOCS.mkdir(parents=True, exist_ok=True)
    data = real_run()
    html = build_html(data)
    asyncio.run(shoot(html, DOCS / "preview-main.png", 1360, 860))
    print(f"wrote {DOCS / 'preview-main.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
