//
//  SequenceSimilarity.swift
//  Index
//
//  A faithful port of the parts of Python's `difflib.SequenceMatcher` that the
//  grounder depends on: `get_matching_blocks` and `ratio`.
//
//  Fidelity is the whole point. The similarity threshold that decides whether a
//  quote counts as grounded (0.82) was calibrated against the Python reference,
//  and the golden fixtures assert that this implementation returns the same
//  number for the same inputs. An approximate edit-distance ratio would be
//  cheaper to write and would silently move the threshold.
//
//  The algorithm is Ratcliff/Obershelp: find the longest matching block, then
//  recurse into the regions to its left and right. Python's `autojunk`
//  heuristic is deliberately not implemented -- the reference calls the matcher
//  with `autojunk=False`, because on long documents autojunk discards exactly
//  the common words that make a quote locatable.
//

import Foundation

enum SequenceSimilarity {

    /// One run of characters common to both sequences.
    struct Block {
        let a: Int
        let b: Int
        let size: Int
    }

    /// Similarity in `[0, 1]`, defined as `2 * M / T` where `M` is the total
    /// number of matched characters and `T` the combined length. Identical to
    /// `difflib.SequenceMatcher.ratio()`.
    static func ratio(_ a: [Character], _ b: [Character]) -> Double {
        let total = a.count + b.count
        guard total > 0 else { return 1.0 }
        let matches = matchingBlocks(a, b).reduce(0) { $0 + $1.size }
        return 2.0 * Double(matches) / Double(total)
    }

    /// Trim `a` down to the region that actually matches `b`.
    ///
    /// Spanning from the first matching block to the last is wrong in the
    /// common case: one incidental short block ("the", " of ") elsewhere in the
    /// window drags the region out to several times the length of the quote,
    /// and the similarity computed over it understates the match badly enough
    /// to reject a good one.
    ///
    /// The longest block anchors the region instead, which is then grown over
    /// neighbouring blocks only while the gap between them stays small relative
    /// to `b`. A genuine match with a couple of inserted words survives; a
    /// bridge across unrelated text does not.
    static func matchingBounds(_ a: [Character], _ b: [Character]) -> Range<Int> {
        let blocks = matchingBlocks(a, b).filter { $0.size > 0 }
        guard !blocks.isEmpty else { return 0..<0 }

        var anchor = 0
        for (index, block) in blocks.enumerated() where block.size > blocks[anchor].size {
            anchor = index
        }
        let maximumGap = max(20, Int(Double(b.count) * 0.35))

        var first = anchor
        while first > 0 {
            let previous = blocks[first - 1]
            if blocks[first].a - (previous.a + previous.size) > maximumGap { break }
            first -= 1
        }

        var last = anchor
        while last < blocks.count - 1 {
            let next = blocks[last + 1]
            if next.a - (blocks[last].a + blocks[last].size) > maximumGap { break }
            last += 1
        }

        return blocks[first].a..<(blocks[last].a + blocks[last].size)
    }

    // MARK: - Ratcliff/Obershelp

    /// All maximal matching blocks, in order, exactly as `difflib` returns them
    /// (without the trailing sentinel).
    static func matchingBlocks(_ a: [Character], _ b: [Character]) -> [Block] {
        guard !a.isEmpty, !b.isEmpty else { return [] }

        var b2j: [Character: [Int]] = [:]
        b2j.reserveCapacity(b.count)
        for (index, character) in b.enumerated() {
            b2j[character, default: []].append(index)
        }

        var queue: [(Int, Int, Int, Int)] = [(0, a.count, 0, b.count)]
        var found: [Block] = []

        while let (alo, ahi, blo, bhi) = queue.popLast() {
            let block = longestMatch(a, b, b2j, alo, ahi, blo, bhi)
            guard block.size > 0 else { continue }
            found.append(block)
            if alo < block.a && blo < block.b {
                queue.append((alo, block.a, blo, block.b))
            }
            if block.a + block.size < ahi && block.b + block.size < bhi {
                queue.append((block.a + block.size, ahi, block.b + block.size, bhi))
            }
        }

        found.sort { $0.a == $1.a ? $0.b < $1.b : $0.a < $1.a }

        // Merge blocks that are adjacent in both sequences, as difflib does.
        var merged: [Block] = []
        var currentA = 0, currentB = 0, currentSize = 0
        for block in found {
            if currentA + currentSize == block.a && currentB + currentSize == block.b {
                currentSize += block.size
            } else {
                if currentSize > 0 {
                    merged.append(Block(a: currentA, b: currentB, size: currentSize))
                }
                currentA = block.a
                currentB = block.b
                currentSize = block.size
            }
        }
        if currentSize > 0 {
            merged.append(Block(a: currentA, b: currentB, size: currentSize))
        }
        return merged
    }

    /// The longest block common to `a[alo..<ahi]` and `b[blo..<bhi]`.
    ///
    /// Ties are broken by the earliest position in `a`, then the earliest in
    /// `b`, matching difflib so that results are identical rather than merely
    /// equivalent.
    private static func longestMatch(
        _ a: [Character],
        _ b: [Character],
        _ b2j: [Character: [Int]],
        _ alo: Int, _ ahi: Int, _ blo: Int, _ bhi: Int
    ) -> Block {
        var bestI = alo, bestJ = blo, bestSize = 0
        var j2len: [Int: Int] = [:]

        for i in alo..<ahi {
            var newJ2Len: [Int: Int] = [:]
            for j in b2j[a[i]] ?? [] {
                if j < blo { continue }
                if j >= bhi { break }
                let length = (j2len[j - 1] ?? 0) + 1
                newJ2Len[j] = length
                if length > bestSize {
                    bestI = i - length + 1
                    bestJ = j - length + 1
                    bestSize = length
                }
            }
            j2len = newJ2Len
        }

        return Block(a: bestI, b: bestJ, size: bestSize)
    }
}
