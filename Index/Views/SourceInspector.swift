//
//  SourceInspector.swift
//  Index
//
//  The pane that shows where a number came from.
//
//  This is the feature the rest of the app exists to serve. Select a cell and
//  the PDF jumps to the page, scrolls to the passage and highlights the exact
//  characters the grounder matched. Not a search for the quote text -- a
//  selection built from the stored character span, so a document that repeats a
//  phrase still highlights the occurrence the value was actually read from.
//

import PDFKit
import SwiftUI

struct SourceInspector: View {

    @Environment(AppState.self) private var state

    var body: some View {
        Group {
            if let document = state.selectedDocument, let field = state.selectedField {
                inspector(document: document, field: field)
            } else if state.selectedDocument != nil {
                EmptyPane(
                    symbol: "text.magnifyingglass",
                    title: "Select a field",
                    message: "Choose a row on the left to see the passage its value was read from."
                )
            } else {
                EmptyPane(
                    symbol: "doc.text.magnifyingglass",
                    title: "No document selected",
                    message: "Add a PDF to get started."
                )
            }
        }
    }

    private func inspector(document: SourceDocument, field: FieldResult) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            header(document: document, field: field)
            Divider()

            if let span = field.span {
                PDFPane(document: document, highlight: span)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                Divider()
                evidence(document: document, field: field, span: span)
            } else {
                explanation(field: field)
                Spacer(minLength: 0)
            }
        }
    }

    // MARK: - Header

    private func header(document: SourceDocument, field: FieldResult) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(field.name)
                    .font(.system(.headline, design: .monospaced))
                Spacer()
                StatusPill(status: field.status)
            }

            if field.isAccepted {
                Text(field.displayValue)
                    .font(.system(.title2, design: .rounded, weight: .semibold))
                    .monospacedDigit()
                    .textSelection(.enabled)
            }

            Text(field.citation(documentName: document.name))
                .font(.system(.caption, design: .monospaced))
                .foregroundStyle(.secondary)
                .textSelection(.enabled)

            if !field.reason.isEmpty {
                Label(field.reason, systemImage: "info.circle")
                    .font(.caption)
                    .foregroundStyle(.orange)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(14)
    }

    // MARK: - Evidence

    private func evidence(document: SourceDocument,
                          field: FieldResult,
                          span: Range<Int>) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Passage in the document")
                    .font(.caption.weight(.semibold))
                    .foregroundStyle(.secondary)
                Spacer()
                if let grounding = field.grounding {
                    Text(grounding.method == .exact
                         ? "matched exactly"
                         : String(format: "matched at %.0f%%", grounding.ratio * 100))
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }

            ScrollView {
                Text(document.snippet(span, context: 220))
                    .font(.callout)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxHeight: 130)

            if let grounding = field.grounding, grounding.isAmbiguous {
                Label(
                    "This passage appears \(grounding.occurrences) times in the document. "
                    + "The citation points at the first occurrence.",
                    systemImage: "exclamationmark.triangle"
                )
                .font(.caption)
                .foregroundStyle(.orange)
                .fixedSize(horizontal: false, vertical: true)
            }

            if field.evidence != (field.grounding?.span?.text ?? field.evidence) {
                DisclosureGroup("What the model quoted") {
                    Text(field.evidence)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .font(.caption)
            }
        }
        .padding(14)
    }

    // MARK: - No span

    private func explanation(field: FieldResult) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Label(field.status.explanation, systemImage: Theme.symbol(for: field.status))
                .foregroundStyle(Theme.color(for: field.status))
                .fixedSize(horizontal: false, vertical: true)

            if !field.rawValue.isEmpty {
                labelled("The model reported", field.rawValue)
            }
            if !field.evidence.isEmpty {
                labelled("and quoted", field.evidence)
            }
            if !field.reason.isEmpty && field.status != .error {
                labelled("Why it was withheld", field.reason)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func labelled(_ caption: String, _ body: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(caption)
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
            Text(body)
                .font(.callout)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

// MARK: - PDF view

/// A `PDFView` that scrolls to and highlights a character span.
private struct PDFPane: NSViewRepresentable {

    let document: SourceDocument
    let highlight: Range<Int>

    func makeNSView(context: Context) -> PDFView {
        let view = PDFView()
        view.autoScales = true
        view.displayMode = .singlePageContinuous
        view.displayDirection = .vertical
        view.backgroundColor = .windowBackgroundColor
        view.document = document.pdf
        return view
    }

    func updateNSView(_ view: PDFView, context: Context) {
        if view.document !== document.pdf {
            view.document = document.pdf
        }
        guard let selection = document.selection(for: highlight) else { return }

        // `setCurrentSelection` draws the system selection colour, and
        // `go(to:)` scrolls the passage into view. Highlighting via the
        // selection rather than by adding an annotation means the document on
        // disk is never modified, which matters when the file lives in a shared
        // research folder.
        selection.color = NSColor(Theme.accent).withAlphaComponent(0.55)
        view.setCurrentSelection(selection, animate: false)
        view.scrollSelectionToVisible(nil)
        if let page = selection.pages.first {
            view.go(to: selection.bounds(for: page), on: page)
        }
    }
}
