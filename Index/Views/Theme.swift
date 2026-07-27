//
//  Theme.swift
//  Index
//
//  Shared colours and small view pieces.
//
//  Status colour is the one thing worth being careful about here. Six statuses
//  are too many to distinguish by hue alone, and roughly one in twelve men has
//  some form of colour vision deficiency, so every status pill carries a symbol
//  and a word as well as a colour. Colour is the fastest signal for people who
//  can use it and redundant for everyone else.
//

import SwiftUI

enum Theme {
    static let accent = Color(red: 0.91, green: 0.64, blue: 0.23)      // amber
    static let ink = Color(red: 0.10, green: 0.15, blue: 0.26)

    static func color(for status: CellStatus) -> Color {
        switch status {
        case .extracted: return .green
        case .absent: return .secondary
        case .ungrounded, .unsupported: return .orange
        case .invalid: return .yellow
        case .missing: return .purple
        case .error: return .red
        }
    }

    static func symbol(for status: CellStatus) -> String {
        switch status {
        case .extracted: return "checkmark.seal.fill"
        case .absent: return "minus.circle"
        case .ungrounded: return "questionmark.circle.fill"
        case .unsupported: return "exclamationmark.triangle.fill"
        case .invalid: return "number.circle.fill"
        case .missing: return "ellipsis.circle.fill"
        case .error: return "xmark.octagon.fill"
        }
    }
}

/// A compact status indicator: colour, symbol and word together.
struct StatusPill: View {
    let status: CellStatus
    var compact = false

    var body: some View {
        Label {
            if !compact { Text(status.label) }
        } icon: {
            Image(systemName: Theme.symbol(for: status))
        }
        .font(.caption)
        .foregroundStyle(Theme.color(for: status))
        .labelStyle(.titleAndIcon)
        .help(status.explanation)
    }
}

/// A single figure with a caption, used across the summary bar.
struct StatTile: View {
    let value: String
    let caption: String
    var tint: Color = .primary

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(value)
                .font(.system(.title2, design: .rounded, weight: .semibold))
                .foregroundStyle(tint)
                .monospacedDigit()
            Text(caption)
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .frame(minWidth: 84, alignment: .leading)
    }
}

/// Placeholder shown when a pane has nothing to display.
struct EmptyPane: View {
    let symbol: String
    let title: String
    let message: String
    var action: (title: String, perform: @MainActor () -> Void)?

    var body: some View {
        VStack(spacing: 12) {
            Image(systemName: symbol)
                .font(.system(size: 34, weight: .light))
                .foregroundStyle(.tertiary)
            Text(title).font(.headline)
            Text(message)
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 340)
            if let action {
                // Called inside the closure rather than passed as a function
                // value: a `@MainActor () -> Void` handed to `Button(action:)`
                // is a global-actor-losing conversion, which is a warning today
                // and an error under strict concurrency.
                Button(action.title) { action.perform() }
                    .buttonStyle(.borderedProminent)
                    .padding(.top, 4)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(40)
    }
}
