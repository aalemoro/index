"""Synthetic source documents for the test suite.

The tests need PDFs whose ground truth is known exactly -- including the awkward
cases that break naive extractors: European and US thousands separators in the
same corpus, parenthesised negatives, figures stated in a scale the header
declares rather than the sentence, ligatures, hyphenated line wraps, and a
prior-year comparative column sitting next to the number you actually want.

Generating them here rather than committing binary PDFs keeps the repository
text-only and lets a reader see precisely what the extractor is being asked to
handle.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Tuple

# Ground truth for the generated documents, keyed by filename stem. The tests
# assert against this, so it is the single definition of "correct" for the
# fixtures.
GROUND_TRUTH: Dict[str, Dict[str, object]] = {
    "alpha_bank": {
        "entity_name": "Alpha Meridian Bank S.p.A.",
        "reporting_date": "2024-12-31",
        "total_assets": 48_216.4,  # millions
        "net_profit": 1_284.6,     # millions
        "auditor": "KPMG",
        "going_concern_flag": False,
    },
    "beta_holdings": {
        "entity_name": "Beta Holdings PLC",
        "reporting_date": "2024-06-30",
        "total_assets": 12_940.0,   # stated in thousands in the document
        "net_profit": -318.2,       # parenthesised negative
        "auditor": "Deloitte",
        "going_concern_flag": True,
    },
}


def _paragraphs_alpha() -> List[Tuple[str, str]]:
    """(style, text) pairs for the first fixture: a European bank, EU separators."""
    return [
        ("title", "Alpha Meridian Bank S.p.A."),
        ("subtitle", "Consolidated Annual Report for the year ended 31 December 2024"),
        ("body",
         "This consolidated annual report has been prepared in accordance with "
         "International Financial Reporting Standards as adopted by the European "
         "Union. All amounts are presented in millions of euro unless otherwise "
         "stated. The reporting entity is Alpha Meridian Bank S.p.A., a credit "
         "institution incorporated in Italy and supervised directly by the European "
         "Central Bank."),
        ("heading", "1. Financial highlights"),
        ("body",
         "Total consolidated assets amounted to EUR 48.216,4 million at 31 December "
         "2024, compared with EUR 45.902,1 million at 31 December 2023. The increase "
         "of 5,0 per cent was driven principally by growth in the corporate lending "
         "portfolio and by the acquisition of a regional deposit book completed in "
         "the third quarter."),
        ("body",
         "Consolidated net profit attributable to shareholders of the parent was EUR "
         "1.284,6 million, against EUR 1.109,3 million in the prior year. Return on "
         "tangible equity reached 14,2%, and the cost-to-income ratio improved to "
         "51,8% from 54,1%."),
        ("heading", "2. Capital and liquidity"),
        ("body",
         "The Common Equity Tier 1 ratio stood at 15,4% on a fully loaded basis, "
         "well above the 9,75% requirement communicated by the supervisor following "
         "the Supervisory Review and Evaluation Process. The liquidity coverage "
         "ratio averaged 158% over the fourth quarter."),
        ("heading", "3. Regulatory framework"),
        ("body",
         "The Bank is subject to prudential supervision by the European Central Bank "
         "under the Single Supervisory Mechanism. Conduct of business and market "
         "abuse obligations fall within the competence of the national securities "
         "regulator. During the reporting period the Bank was not subject to any "
         "administrative sanction proceeding."),
        ("heading", "4. Going concern"),
        ("body",
         "The Directors have assessed the Group's ability to continue as a going "
         "concern over the twelve months following the date of approval of these "
         "financial statements. Having reviewed the capital and funding plans, the "
         "Directors confirm that the financial statements have been prepared on a "
         "going concern basis and that no material uncertainty exists."),
        ("heading", "5. Independent auditor"),
        ("body",
         "The consolidated financial statements have been audited by KPMG S.p.A., "
         "which issued an unqualified opinion on 12 March 2025. The audit engagement "
         "partner was appointed for the financial years 2022 to 2030 inclusive."),
    ]


def _paragraphs_beta() -> List[Tuple[str, str]]:
    """Second fixture: UK-style, US separators, thousands scale, a real negative."""
    return [
        ("title", "Beta Holdings PLC"),
        ("subtitle", "Interim Report and Financial Statements, 30 June 2024"),
        ("body",
         "Beta Holdings PLC is a diversified financial services group registered in "
         "England and Wales. These interim financial statements cover the six-month "
         "period ended 30 June 2024 and have not been audited, although they have "
         "been subject to review by the Group's independent auditor."),
        ("heading", "Statement of financial position (in thousands of pounds)"),
        ("body",
         "Total assets of the Group were 12,940,000 at the period end, down from "
         "13,410,500 at 31 December 2023. Cash and balances at central banks "
         "represented 1,205,300 of that total."),
        ("body",
         "The Group recorded a loss after tax for the period of (318,200), compared "
         "with a profit of 240,750 in the corresponding period of the prior year. "
         "The result reflects an impairment charge of 502,400 recognised against the "
         "commercial real estate portfolio."),
        ("heading", "Going concern"),
        ("body",
         "The Directors draw attention to a material uncertainty related to going "
         "concern. The Group's continued operation is dependent on the successful "
         "refinancing of a senior facility maturing in March 2025. These conditions "
         "indicate the existence of a material uncertainty which may cast signifi- "
         "cant doubt upon the Group's ability to continue as a going concern."),
        ("heading", "Auditor"),
        ("body",
         "Deloitte LLP has been engaged as independent auditor of the Group and has "
         "performed a review of these interim financial statements in accordance "
         "with International Standard on Review Engagements 2410."),
        ("heading", "Regulatory matters"),
        ("body",
         "The Group's principal operating subsidiary is authorised by the Prudential "
         "Regulation Authority and regulated by the Financial Conduct Authority. "
         "Two of the Group's smaller subsidiaries are separately supervised in "
         "Luxembourg and Ireland respectively."),
    ]


def build_pdf(path: Path, blocks: List[Tuple[str, str]]) -> Path:
    """Render a fixture to a real PDF using reportlab."""
    from reportlab.lib.enums import TA_JUSTIFY
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    base = getSampleStyleSheet()
    styles = {
        "title": ParagraphStyle("t", parent=base["Title"], fontSize=18, spaceAfter=6),
        "subtitle": ParagraphStyle(
            "s", parent=base["Normal"], fontSize=11, textColor="#444444", spaceAfter=18
        ),
        "heading": ParagraphStyle(
            "h", parent=base["Heading2"], fontSize=12, spaceBefore=14, spaceAfter=6
        ),
        "body": ParagraphStyle(
            "b", parent=base["Normal"], fontSize=10, leading=15, alignment=TA_JUSTIFY,
            spaceAfter=8,
        ),
    }

    path.parent.mkdir(parents=True, exist_ok=True)
    document = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=22 * mm,
        rightMargin=22 * mm,
        topMargin=22 * mm,
        bottomMargin=22 * mm,
        title=blocks[0][1] if blocks else "fixture",
    )
    flow = []
    for style, text in blocks:
        flow.append(Paragraph(text, styles[style]))
    flow.append(Spacer(1, 6))
    document.build(flow)
    return path


def build_all(directory: Path) -> Dict[str, Path]:
    """Generate every fixture PDF into ``directory``."""
    directory = Path(directory)
    return {
        "alpha_bank": build_pdf(directory / "alpha_bank.pdf", _paragraphs_alpha()),
        "beta_holdings": build_pdf(directory / "beta_holdings.pdf", _paragraphs_beta()),
    }


FIXTURE_SCHEMA = """\
name: test_bank_disclosures
version: 1
description: Fixture schema used by the Index test suite.
instructions: >
  These are bank annual and interim reports. Figures are consolidated unless
  stated otherwise.
fields:
  - name: entity_name
    type: string
    description: Legal name of the reporting entity as printed on the cover page.
    required: true
  - name: reporting_date
    type: date
    dayfirst: true
    description: Balance sheet date of the period being reported.
  - name: total_assets
    type: currency
    unit: millions
    source_scale: thousands
    description: Total consolidated assets at the reporting date.
    guidance: Use the current period, not the prior-year comparative.
  - name: net_profit
    type: currency
    unit: millions
    source_scale: thousands
    description: Net profit or loss after tax attributable to shareholders.
    guidance: A loss is negative. Parentheses in the document indicate a negative.
  - name: auditor
    type: enum
    choices: [Deloitte, EY, KPMG, PwC, BDO, other, not stated]
    description: Firm engaged as independent auditor.
  - name: going_concern_flag
    type: boolean
    description: >
      True if the report discloses a material uncertainty related to going
      concern; false if going concern is affirmed without qualification.
"""
