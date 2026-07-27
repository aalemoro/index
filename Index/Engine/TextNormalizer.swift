//
//  TextNormalizer.swift
//  Index
//
//  Deterministic text normalisation with a character-level offset map.
//
//  This is a direct port of `index/textnorm.py`. The two implementations are
//  held to byte-for-byte agreement by the golden fixtures in
//  IndexTests/GoldenFixtures.swift, which are generated from the Python
//  reference. If you change the rules here, regenerate them:
//
//      python scripts/generate_fixtures.py
//
//  Why the offset map matters: grounding finds a quote in normalised text, but
//  a citation has to name a position in the *original* document. Every
//  normalised character therefore remembers the source index it came from.
//

import Foundation

/// A normalised rendering of some source text, plus the map back to it.
struct NormalizedText {
    /// The normalised text, safe to search against.
    let text: String

    /// `offsets[i]` is the index in the original string of the character that
    /// produced `text[i]`. Always the same length as `text`.
    let offsets: [Int]

    /// Length of the original string, used to close a span that runs to the end.
    let sourceLength: Int

    /// Characters of `text` as an array, for O(1) indexing during matching.
    let characters: [Character]

    init(text: String, offsets: [Int], sourceLength: Int) {
        self.text = text
        self.offsets = offsets
        self.sourceLength = sourceLength
        self.characters = Array(text)
    }

    static let empty = NormalizedText(text: "", offsets: [], sourceLength: 0)

    /// Map a half-open span in normalised space to one in source space.
    ///
    /// The end offset closes just after the source glyph that produced the last
    /// matched character. Using the *next* normalised character's offset would
    /// be wrong: a collapsed whitespace run is one space whose offset points
    /// past the run, so every recovered quote would carry a trailing space.
    func toSourceSpan(start: Int, end: Int) -> Range<Int> {
        guard !characters.isEmpty else { return 0..<0 }
        let lo = max(0, min(start, characters.count - 1))
        let hi = max(lo + 1, min(end, characters.count))
        let sourceStart = offsets[lo]
        let sourceEnd = min(offsets[hi - 1] + 1, sourceLength)
        return sourceStart..<max(sourceEnd, sourceStart + 1)
    }
}

enum TextNormalizer {

    // MARK: - Folding tables

    /// Characters PDF producers emit that a language model never reproduces
    /// verbatim. Folded to their plain ASCII equivalent before comparison.
    private static let characterFolds: [Character: String] = [
        "\u{00A0}": " ",  // no-break space
        "\u{2007}": " ",  // figure space
        "\u{2009}": " ",  // thin space
        "\u{200A}": " ",  // hair space
        "\u{202F}": " ",  // narrow no-break space
        "\u{3000}": " ",  // ideographic space
        "\u{2010}": "-",  // hyphen
        "\u{2011}": "-",  // non-breaking hyphen
        "\u{2012}": "-",  // figure dash
        "\u{2013}": "-",  // en dash
        "\u{2014}": "-",  // em dash
        "\u{2015}": "-",  // horizontal bar
        "\u{2212}": "-",  // minus sign
        "\u{2018}": "'",  // left single quote
        "\u{2019}": "'",  // right single quote
        "\u{201A}": "'",
        "\u{201B}": "'",
        "\u{2032}": "'",  // prime
        "\u{201C}": "\"", // left double quote
        "\u{201D}": "\"", // right double quote
        "\u{201E}": "\"",
        "\u{2033}": "\"", // double prime
        "\u{2026}": "...", // ellipsis
        "\u{2044}": "/",  // fraction slash
        "\u{00AD}": "",   // soft hyphen: delete
        "\u{200B}": "",   // zero-width space
        "\u{200C}": "",   // zero-width non-joiner
        "\u{200D}": "",   // zero-width joiner
        "\u{FEFF}": "",   // byte order mark
    ]

    /// Ligatures expand to several characters, all mapped back to the single
    /// source glyph they came from.
    private static let ligatures: [Character: String] = [
        "\u{FB00}": "ff", "\u{FB01}": "fi", "\u{FB02}": "fl",
        "\u{FB03}": "ffi", "\u{FB04}": "ffl", "\u{FB05}": "st", "\u{FB06}": "st",
        "\u{0153}": "oe", "\u{0152}": "oe", "\u{00E6}": "ae", "\u{00C6}": "ae",
    ]

    /// Words which, after a hyphen and a space, mark suspended hyphenation
    /// ("pre- and post-crisis") rather than a word broken across a line.
    /// Rejoining those would produce "preand", which matches nothing.
    private static let suspendedFollowers: Set<String> = [
        "and", "or", "to", "but", "nor", "e", "o", "ed", "und", "oder", "et", "y",
    ]

    private static let hyphens: Set<Character> = ["-", "\u{2010}", "\u{2011}", "\u{00AD}"]
    private static let whitespace: Set<Character> = [" ", "\t", "\r", "\n", "\u{000B}", "\u{000C}"]

    // MARK: - Normalisation

    /// Normalise `source` for evidence matching.
    ///
    /// In order: character folding, removal of line-wrap hyphenation, collapse
    /// of whitespace runs, trimming, and case folding. Every surviving
    /// character keeps a pointer to the source offset it came from.
    static func normalize(_ source: String, casefold: Bool = true) -> NormalizedText {
        let scalars = Array(source)
        var out: [Character] = []
        var offsets: [Int] = []
        out.reserveCapacity(scalars.count)
        offsets.reserveCapacity(scalars.count)

        var index = 0
        var pendingSpace = false

        while index < scalars.count {
            let character = scalars[index]

            // Line-wrap hyphenation. A hyphen only breaks a word when it is
            // attached to the end of one: "assets - liabilities" is a dash,
            // "signifi- cant" is a line break. `pendingSpace` distinguishes them.
            if hyphens.contains(character), let last = out.last, last.isLetter, !pendingSpace {
                var lookahead = index + 1
                while lookahead < scalars.count, whitespace.contains(scalars[lookahead]) {
                    lookahead += 1
                }
                if lookahead > index + 1,
                   lookahead < scalars.count,
                   scalars[lookahead].isLetter,
                   scalars[lookahead].isLowercase,
                   !suspendedFollowers.contains(nextWord(scalars, from: lookahead)) {
                    index = lookahead
                    pendingSpace = false
                    continue
                }
            }

            if whitespace.contains(character) {
                if !out.isEmpty { pendingSpace = true }
                index += 1
                continue
            }

            if pendingSpace {
                out.append(" ")
                offsets.append(index)
                pendingSpace = false
            }

            for piece in expand(character) {
                if whitespace.contains(piece) {
                    if !out.isEmpty { pendingSpace = true }
                    continue
                }
                out.append(piece)
                offsets.append(index)
            }
            index += 1
        }

        var text = String(out)
        if casefold {
            let lowered = text.lowercased()
            // Guard the 1:1 assumption the offset map depends on. Every
            // character in the folded alphabet lowercases to a single
            // character, but a locale-specific expansion would silently
            // desynchronise the map, so it is checked rather than assumed.
            if lowered.count == text.count { text = lowered }
        }

        return NormalizedText(text: text, offsets: offsets, sourceLength: scalars.count)
    }

    /// Normalise a model-supplied quote. Same pipeline, no offset map.
    static func normalizeQuote(_ quote: String, casefold: Bool = true) -> String {
        normalize(quote, casefold: casefold).text
    }

    // MARK: - Helpers

    private static func expand(_ character: Character) -> [Character] {
        if let folded = characterFolds[character] { return Array(folded) }
        if let folded = ligatures[character] { return Array(folded) }

        let composed = String(character).precomposedStringWithCompatibilityMapping
        if composed.count == 1, composed.first == character { return [character] }

        var result: [Character] = []
        for piece in composed {
            if let folded = characterFolds[piece] {
                result.append(contentsOf: folded)
            } else if let folded = ligatures[piece] {
                result.append(contentsOf: folded)
            } else {
                result.append(piece)
            }
        }
        return result
    }

    private static func nextWord(_ scalars: [Character], from start: Int) -> String {
        var end = start
        while end < scalars.count, scalars[end].isLetter { end += 1 }
        return String(scalars[start..<end]).lowercased()
    }
}
