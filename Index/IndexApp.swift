//
//  IndexApp.swift
//  Index
//

import AppKit
import SwiftUI
import UniformTypeIdentifiers

@main
struct IndexApp: App {

    @State private var state = AppState()

    var body: some Scene {
        Window("Index", id: "main") {
            ContentView()
                .environment(state)
                .frame(minWidth: 1080, minHeight: 680)
        }
        .defaultSize(width: 1360, height: 860)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("Add Documents…") { openDocuments() }
                    .keyboardShortcut("o", modifiers: .command)
            }
            CommandGroup(after: .newItem) {
                Divider()
                Button("Export Data as CSV…") { export(.wide) }
                    .keyboardShortcut("e", modifiers: .command)
                    .disabled(state.orderedResults.isEmpty)
                Button("Export Provenance as CSV…") { export(.provenance) }
                    .keyboardShortcut("e", modifiers: [.command, .shift])
                    .disabled(state.orderedResults.isEmpty)
                Button("Export Results as JSON…") { export(.json) }
                    .disabled(state.orderedResults.isEmpty)
            }
            CommandGroup(replacing: .help) {
                Link("Methodology", destination: URL(string:
                    "https://github.com/alessandrogaudio03-wq/index/blob/main/docs/METHODOLOGY.md")!)
                Link("Index on GitHub", destination: URL(string:
                    "https://github.com/alessandrogaudio03-wq/index")!)
            }
        }

        Settings {
            SettingsView()
                .environment(state)
        }
    }

    private func openDocuments() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.allowedContentTypes = [.pdf]
        panel.message = "Choose the PDFs to extract from."
        guard panel.runModal() == .OK else { return }
        state.addDocuments(urls: panel.urls)
    }

    private func export(_ kind: Exporter.Kind) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = kind.suggestedFilename
        panel.allowedContentTypes = [kind.contentType]
        guard panel.runModal() == .OK, let url = panel.url else { return }
        try? Exporter.write(kind: kind,
                            results: state.orderedResults,
                            schema: state.schema,
                            to: url)
    }
}
