//
//  GoldenFixtures.swift
//  IndexTests
//
//  GENERATED FILE -- DO NOT EDIT BY HAND.
//
//  Produced by scripts/generate_fixtures.py from the Python reference
//  implementation. Every value below is what index/ returns for the input
//  beside it; EngineParityTests asserts the Swift engine returns the same.
//
//  To regenerate:  python scripts/generate_fixtures.py
//  To verify:      python scripts/generate_fixtures.py --check
//

import Foundation

enum GoldenFixtures {

    /// (input, normalised output)
    static let normalisation: [(input: String, expected: String)] = [
        ("The  Group\u{2019}s \u{201C}assets\u{201D} \u{2013} 2024", "the group's \"assets\" - 2024"),
        ("the \u{FB01}rm con\u{FB02}ict", "the firm conflict"),
        ("regu\u{00AD}lation\u{200B} test", "regulation test"),
        ("signifi-\ncant doubt", "significant doubt"),
        ("signifi- cant doubt", "significant doubt"),
        ("pre- and post-crisis", "pre- and post-crisis"),
        ("short- to medium-term", "short- to medium-term"),
        ("cost-to-income ratio", "cost-to-income ratio"),
        ("assets - liabilities", "assets - liabilities"),
        ("Total   consolidated\n\nassets   were   high", "total consolidated assets were high"),
        ("EUR 1.284,6 million", "eur 1.284,6 million"),
        ("KPMG S.p.A.", "kpmg s.p.a."),
        ("  leading and trailing  ", "leading and trailing"),
        ("", ""),
        ("   \n\t  ", ""),
        ("a\u{00A0}non\u{2011}breaking\u{00A0}line", "a non-breaking line"),
        ("ellipsis\u{2026} and prime\u{2032}", "ellipsis... and prime'"),
    ]

    /// (source, needle in normalised space, expected source substring)
    static let spans: [(source: String, needle: String, expected: String)] = [
        ("Total consolidated assets amounted to EUR 48.216,4 million at 31 December.", "eur 48.216,4 million", "EUR 48.216,4 million"),
        ("Total   consolidated\n\nassets   were   high", "consolidated assets", "consolidated\n\nassets"),
        ("the \u{FB01}rm reported", "firm", "\u{FB01}rm"),
        ("a signifi-\ncant doubt arises", "significant", "signifi-\ncant"),
        ("assets were high", "assets were high", "assets were high"),
    ]

    struct NumberCase {
        let raw: String
        let unit: String
        let defaultScale: String
        let isValid: Bool
        let value: Double
        let isAmbiguous: Bool
    }

    static let numbers: [NumberCase] = [
        NumberCase(raw: "1234", unit: "units", defaultScale: "", isValid: true, value: 1234.0, isAmbiguous: false),
        NumberCase(raw: "1,234.56", unit: "units", defaultScale: "", isValid: true, value: 1234.56, isAmbiguous: false),
        NumberCase(raw: "1.234,56", unit: "units", defaultScale: "", isValid: true, value: 1234.56, isAmbiguous: false),
        NumberCase(raw: "1 234 567", unit: "units", defaultScale: "", isValid: true, value: 1234567.0, isAmbiguous: false),
        NumberCase(raw: "1.234.567,89", unit: "units", defaultScale: "", isValid: true, value: 1234567.89, isAmbiguous: false),
        NumberCase(raw: "12,940,000", unit: "units", defaultScale: "", isValid: true, value: 12940000.0, isAmbiguous: false),
        NumberCase(raw: "-45.5", unit: "units", defaultScale: "", isValid: true, value: -45.5, isAmbiguous: false),
        NumberCase(raw: "\u{2212}45.5", unit: "units", defaultScale: "", isValid: true, value: -45.5, isAmbiguous: false),
        NumberCase(raw: "(1,234)", unit: "units", defaultScale: "", isValid: true, value: -1234.0, isAmbiguous: true),
        NumberCase(raw: "EUR 1,284.6", unit: "units", defaultScale: "", isValid: true, value: 1284.6, isAmbiguous: false),
        NumberCase(raw: "$1.2bn", unit: "units", defaultScale: "", isValid: true, value: 1200000000.0, isAmbiguous: false),
        NumberCase(raw: "1.2 billion", unit: "millions", defaultScale: "", isValid: true, value: 1200.0, isAmbiguous: false),
        NumberCase(raw: "3 million", unit: "units", defaultScale: "", isValid: true, value: 3000000.0, isAmbiguous: false),
        NumberCase(raw: "450k", unit: "units", defaultScale: "", isValid: true, value: 450000.0, isAmbiguous: false),
        NumberCase(raw: "1.284,6 milioni", unit: "units", defaultScale: "", isValid: true, value: 1284600000.0, isAmbiguous: false),
        NumberCase(raw: "EUR 48.216,4 million", unit: "millions", defaultScale: "", isValid: true, value: 48216.4, isAmbiguous: false),
        NumberCase(raw: "12,940,000", unit: "millions", defaultScale: "thousands", isValid: true, value: 12940.0, isAmbiguous: false),
        NumberCase(raw: "(318,200)", unit: "millions", defaultScale: "thousands", isValid: true, value: -318.2, isAmbiguous: true),
        NumberCase(raw: "1.2 billion", unit: "millions", defaultScale: "thousands", isValid: true, value: 1200.0, isAmbiguous: false),
        NumberCase(raw: "1,234 metres", unit: "units", defaultScale: "", isValid: true, value: 1234.0, isAmbiguous: true),
        NumberCase(raw: "15,4%", unit: "percent", defaultScale: "", isValid: true, value: 15.4, isAmbiguous: false),
        NumberCase(raw: "1,234", unit: "units", defaultScale: "", isValid: true, value: 1234.0, isAmbiguous: true),
        NumberCase(raw: "1,25", unit: "units", defaultScale: "", isValid: true, value: 1.25, isAmbiguous: false),
    ]

    struct DateCase {
        let raw: String
        let dayFirst: Bool
        let isValid: Bool
        let iso: String
        let isAmbiguous: Bool
    }

    static let dates: [DateCase] = [
        DateCase(raw: "2024-12-31", dayFirst: true, isValid: true, iso: "2024-12-31", isAmbiguous: false),
        DateCase(raw: "31 December 2024", dayFirst: true, isValid: true, iso: "2024-12-31", isAmbiguous: false),
        DateCase(raw: "31st December, 2024", dayFirst: true, isValid: true, iso: "2024-12-31", isAmbiguous: false),
        DateCase(raw: "December 31, 2024", dayFirst: true, isValid: true, iso: "2024-12-31", isAmbiguous: false),
        DateCase(raw: "30 June 2024", dayFirst: true, isValid: true, iso: "2024-06-30", isAmbiguous: false),
        DateCase(raw: "31 dicembre 2024", dayFirst: true, isValid: true, iso: "2024-12-31", isAmbiguous: false),
        DateCase(raw: "31/12/2024", dayFirst: true, isValid: true, iso: "2024-12-31", isAmbiguous: false),
        DateCase(raw: "25/03/24", dayFirst: true, isValid: true, iso: "2024-03-25", isAmbiguous: false),
        DateCase(raw: "05/03/2024", dayFirst: true, isValid: true, iso: "2024-03-05", isAmbiguous: true),
        DateCase(raw: "05/03/2024", dayFirst: false, isValid: true, iso: "2024-05-03", isAmbiguous: true),
        DateCase(raw: "31 February 2024", dayFirst: true, isValid: false, iso: "", isAmbiguous: false),
        DateCase(raw: "no date at all", dayFirst: true, isValid: false, iso: "", isAmbiguous: false),
    ]

    /// difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
    static let similarity: [(a: String, b: String, ratio: Double)] = [
        ("total assets of the group were 12,940,000 at the period end", "total assets of the group were 12,940,000 at the period end", 1.0),
        ("deloitte llp has been engaged as independent auditor of the group", "deloitte llp has been engaged as the independent auditor of the group", 0.9701492537313433),
        ("the group recorded a loss after tax for the period of (318,200), compared", "the group recorded a loss after tax for the period of (318,200) compared", 0.993103448275862),
        ("beta holdings plc is a diversified financial services group", "the bank operates a fleet of submarines in the baltic sea", 0.29310344827586204),
        ("abcdefghij", "abcdefghij", 1.0),
        ("abcdefghij", "abcdefXghij", 0.9523809523809523),
        ("", "abc", 0.0),
    ]

    struct SupportCase {
        let value: String
        let evidence: String
        let type: String
        let unit: String
        let sourceScale: String
        let supported: Bool
        let hasCaveat: Bool
    }

    static let support: [SupportCase] = [
        SupportCase(value: "EUR 48.216,4 million", evidence: "Total assets amounted to EUR 48.216,4 million at year end", type: "currency", unit: "millions", sourceScale: "", supported: true, hasCaveat: false),
        SupportCase(value: "EUR 48.126,4 million", evidence: "Total assets amounted to EUR 48.216,4 million at year end", type: "currency", unit: "millions", sourceScale: "", supported: false, hasCaveat: false),
        SupportCase(value: "12,940,000", evidence: "Total assets of the Group were 12,940,000 at the period end", type: "currency", unit: "millions", sourceScale: "thousands", supported: true, hasCaveat: true),
        SupportCase(value: "318,200", evidence: "a loss after tax for the period of (318,200)", type: "currency", unit: "millions", sourceScale: "thousands", supported: false, hasCaveat: false),
        SupportCase(value: "31 December 2024", evidence: "at 31 December 2024, compared with", type: "date", unit: "units", sourceScale: "", supported: true, hasCaveat: false),
        SupportCase(value: "31 December 2023", evidence: "at 31 December 2024, compared with", type: "date", unit: "units", sourceScale: "", supported: false, hasCaveat: false),
        SupportCase(value: "Alpha Meridian Bank", evidence: "The reporting entity is Alpha Meridian Bank", type: "string", unit: "units", sourceScale: "", supported: true, hasCaveat: false),
        SupportCase(value: "Alpha Meridian Bank", evidence: "A completely unrelated sentence", type: "string", unit: "units", sourceScale: "", supported: false, hasCaveat: false),
    ]

    /// The document the grounding fixtures are matched against.
    static let groundingDocument: String = "Beta Holdings PLC\n"
        + "\n"
        + "Interim Report and Financial Statements, 30 June 2024\n"
        + "\n"
        + "Beta Holdings PLC is a diversified financial services group registered in\n"
        + "England and Wales. These interim financial statements cover the six-month\n"
        + "period ended 30 June 2024.\n"
        + "\n"
        + "Statement of financial position (in thousands of pounds)\n"
        + "\n"
        + "Total assets of the Group were 12,940,000 at the period end, down from\n"
        + "13,410,500 at 31 December 2023.\n"
        + "\n"
        + "The Group recorded a loss after tax for the period of (318,200), compared with\n"
        + "a profit of 240,750 in the corresponding period of the prior year.\n"
        + "\n"
        + "The Directors draw attention to a material uncertainty related to going\n"
        + "concern. These conditions indicate the existence of a material uncertainty\n"
        + "which may cast signifi-\n"
        + "cant doubt upon the Group's ability to continue as a going concern.\n"
        + "\n"
        + "Deloitte LLP has been engaged as independent auditor of the Group and has\n"
        + "performed a review of these interim financial statements.\n"

    struct GroundingCase {
        let quote: String
        let grounded: Bool
        let method: String
        let ratio: Double
        let sourceText: String
    }

    static let grounding: [GroundingCase] = [
        GroundingCase(quote: "Total assets of the Group were 12,940,000 at the period end", grounded: true, method: "exact", ratio: 1.0, sourceText: "Total assets of the Group were 12,940,000 at the period end"),
        GroundingCase(quote: "may cast significant doubt upon the Group's ability to continue as a going concern", grounded: true, method: "exact", ratio: 1.0, sourceText: "may cast signifi-\ncant doubt upon the Group's ability to continue as a going concern"),
        GroundingCase(quote: "The Group\u{2019}s ability to continue as a going concern", grounded: true, method: "exact", ratio: 1.0, sourceText: "the Group's ability to continue as a going concern"),
        GroundingCase(quote: "Deloitte LLP has been engaged as the independent auditor of the Group", grounded: true, method: "fuzzy", ratio: 0.9701492537313433, sourceText: "Deloitte LLP has been engaged as independent auditor of the Group"),
        GroundingCase(quote: "Total assets of the Group were 12,940,000 at period end, down from 13,410,500", grounded: true, method: "fuzzy", ratio: 0.9746835443037974, sourceText: "Total assets of the Group were 12,940,000 at the period end, down from\n13,410,500"),
        GroundingCase(quote: "The Group reported record profits of 9,999,999 driven by its space division", grounded: false, method: "none", ratio: 0.0, sourceText: ""),
        GroundingCase(quote: "Total consolidated assets amounted to EUR 48.216,4 million at 31 December 2024", grounded: false, method: "none", ratio: 0.4606741573033708, sourceText: ""),
        GroundingCase(quote: "the Group", grounded: false, method: "tooShort", ratio: 0.0, sourceText: ""),
        GroundingCase(quote: "", grounded: false, method: "none", ratio: 0.0, sourceText: ""),
    ]

    /// BM25 parameters, so the two implementations cannot drift apart.
    static let bm25K1: Double = 1.2
    static let bm25B: Double = 0.75

    static let generatedAt = "2026-07-27"
}
