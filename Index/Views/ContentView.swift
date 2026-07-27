//
//  ContentView.swift
//  Index
//
//  The main window: documents on the left, the extracted table in the middle,
//  and the source passage on the right.
//
//  The three-pane arrangement is the product argument in physical form. Select
//  a cell and the pane on the right shows the page it came from with the words
//  highlighted, so checking a number is one click rather than a search through
//  a PDF. If the value cannot be shown that way, it is not in the dataset.
//

import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct ContentView: View {

    @Environment(AppState.self) private var state
    @State private var isTargetedForDrop = false
    @State private var problems: [String] = []
    @State private var showSchemaEditor = false

    var body: some View {
        @Bindable var state = state

        NavigationSplitView {
            DocumentSidebar(problems: $problems)
                .navigationSplitViewColumnWidth(min: 220, ideal: 260, max: 340)
        } content: {
            VStack(spacing: 0) {
                RunBar(showSchemaEditor: $showSchemaEditor)
                Divider()
                ResultsTable()
            }
            .navigationSplitViewColumnWidth(min: 460, ideal: 640)
        } detail: {
            SourceInspector()
                .navigationSplitViewColumnWidth(min: 320, ideal: 420)
        }
        .navigationTitle("Index")
        .navigationSubtitle(subtitle)
        .onDrop(of: [.fileURL], isTargeted: $isTargetedForDrop) { providers in
            handleDrop(providers)
            return true
        }
        .overlay {
            if isTargetedForDrop {
                RoundedRectangle(cornerRadius: 12)
                    .strokeBorder(Theme.accent, style: StrokeStyle(lineWidth: 3, dash: [8]))
                    .padding(6)
                    .allowsHitTesting(false)
            }
        }
        .sheet(isPresented: $showSchemaEditor) {
            SchemaEditorView()
                .environment(state)
                .frame(minWidth: 720, minHeight: 560)
        }
        .alert("Some files could not be added", isPresented: Binding(
            get: { !problems.isEmpty },
            set: { if !$0 { problems = [] } }
        )) {
            Button("OK") { problems = [] }
        } message: {
            Text(problems.joined(separator: "\n"))
        }
    }

    private var subtitle: String {
        guard !state.results.isEmpty else {
            return "\(state.schema.name) v\(state.schema.version) · \(state.schema.shortHash)"
        }
        return "\(state.totalAccepted) of \(state.totalCells) cells extracted"
    }

    /// Resolve dropped items to file URLs, then hand them to the state.
    ///
    /// Awaited one at a time rather than collected from concurrent completion
    /// handlers: `loadObject` calls back on an arbitrary queue, so appending to
    /// a shared array from inside it is a data race, and `AppState` is
    /// main-actor isolated so the result has to land there anyway.
    private func handleDrop(_ providers: [NSItemProvider]) {
        Task { @MainActor in
            var urls: [URL] = []
            for provider in providers {
                let url: URL? = await withCheckedContinuation { continuation in
                    _ = provider.loadObject(ofClass: URL.self) { url, _ in
                        continuation.resume(returning: url)
                    }
                }
                if let url { urls.append(url) }
            }
            guard !urls.isEmpty else { return }
            problems = state.addDocuments(urls: urls)
        }
    }
}

// MARK: - Sidebar

struct DocumentSidebar: View {

    @Environment(AppState.self) private var state
    @Binding var problems: [String]

    var body: some View {
        @Bindable var state = state

        Group {
            if state.documents.isEmpty {
                EmptyPane(
                    symbol: "doc.badge.plus",
                    title: "No documents yet",
                    message: "Drop PDFs anywhere in this window, or add them below.",
                    action: ("Add Documents…", addDocuments)
                )
            } else {
                List(selection: $state.selectedDocumentID) {
                    Section("Documents") {
                        ForEach(state.documents) { document in
                            DocumentRow(document: document,
                                        result: state.results[document.sha256])
                                .tag(document.id)
                                .contextMenu {
                                    Button("Reveal in Finder") {
                                        NSWorkspace.shared.activateFileViewerSelecting([document.url])
                                    }
                                    Button("Remove", role: .destructive) {
                                        state.removeDocument(id: document.id)
                                    }
                                }
                        }
                    }
                }
                .listStyle(.sidebar)
            }
        }
        .safeAreaInset(edge: .bottom) {
            HStack {
                Button(action: addDocuments) {
                    Label("Add", systemImage: "plus")
                }
                Spacer()
                if !state.documents.isEmpty {
                    Button(role: .destructive) {
                        state.removeAllDocuments()
                    } label: {
                        Label("Clear", systemImage: "trash")
                    }
                }
            }
            .labelStyle(.titleAndIcon)
            .padding(10)
            .background(.bar)
        }
    }

    private func addDocuments() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.allowedContentTypes = [.pdf]
        guard panel.runModal() == .OK else { return }
        problems = state.addDocuments(urls: panel.urls)
    }
}

private struct DocumentRow: View {
    let document: SourceDocument
    let result: DocumentResult?

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(document.name)
                .lineLimit(1)
                .truncationMode(.middle)
            HStack(spacing: 6) {
                Text("\(document.pageCount) page\(document.pageCount == 1 ? "" : "s")")
                if let result {
                    Text("·")
                    Text("\(result.acceptedCount)/\(result.fields.count)")
                        .monospacedDigit()
                    if result.reviewCount > 0 {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .foregroundStyle(.orange)
                            .help("\(result.reviewCount) cell(s) need review")
                    }
                }
            }
            .font(.caption)
            .foregroundStyle(.secondary)
        }
        .padding(.vertical, 2)
    }
}

// MARK: - Run bar

struct RunBar: View {

    @Environment(AppState.self) private var state
    @Binding var showSchemaEditor: Bool

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 18) {
                Button {
                    showSchemaEditor = true
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "tablecells")
                        VStack(alignment: .leading, spacing: 1) {
                            Text(state.schema.name).font(.headline)
                            Text("\(state.schema.fields.count) fields · \(state.schema.shortHash)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    }
                }
                .buttonStyle(.plain)
                .help("Edit the extraction schema")

                Divider().frame(height: 30)

                if !state.results.isEmpty {
                    StatTile(value: "\(state.totalAccepted)", caption: "extracted", tint: .green)
                    StatTile(
                        value: String(format: "%.0f%%", state.acceptanceRate * 100),
                        caption: "of cells"
                    )
                    if state.totalReview > 0 {
                        StatTile(value: "\(state.totalReview)", caption: "to review", tint: .orange)
                    }
                }

                Spacer()

                if state.isRunning {
                    Button("Stop", role: .destructive) { state.cancelRun() }
                } else {
                    Button {
                        state.run()
                    } label: {
                        Label("Extract", systemImage: "play.fill")
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(Theme.accent)
                    .disabled(!state.canRun)
                    .help(state.runBlocker ?? "Run the schema over every open document")
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 10)

            if let status = statusLine {
                HStack(spacing: 8) {
                    if case .running = state.phase {
                        ProgressView().controlSize(.small)
                    }
                    Text(status)
                        .font(.caption)
                        .foregroundStyle(statusTint)
                    Spacer()
                }
                .padding(.horizontal, 16)
                .padding(.bottom, 8)
            }
        }
        .background(.bar)
    }

    private var statusLine: String? {
        switch state.phase {
        case .idle:
            return state.runBlocker
        case .running(let completed, let total, let message):
            return "\(completed) of \(total) documents · \(message)"
        case .finished(let accepted, let cells, let review):
            let base = "Finished: \(accepted) of \(cells) cells extracted"
            return review > 0 ? base + ", \(review) need review" : base
        case .failed(let message):
            return message
        }
    }

    private var statusTint: Color {
        if case .failed = state.phase { return .red }
        return .secondary
    }
}
