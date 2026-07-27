//
//  AppState.swift
//  Index
//
//  The single source of truth the views read from.
//
//  Deliberately thin. Everything that decides what a value *is* lives in
//  Engine/, which has no dependency on SwiftUI and is covered by the parity
//  tests. This type only holds what the user has open, kicks off work, and
//  reports progress.
//

import Foundation
import Observation
import SwiftUI

@Observable
@MainActor
final class AppState {

    // MARK: - Documents and schema

    private(set) var documents: [SourceDocument] = []
    private(set) var results: [String: DocumentResult] = [:]   // keyed by sha256

    /// The schema in force.
    ///
    /// Not persisted on every mutation. The schema editor binds directly into
    /// `schema.fields[i]`, so a `didSet` here would re-encode and rewrite the
    /// file on every keystroke -- and `@Observable` does not support property
    /// observers on stored properties in any case. `persistSchema()` is called
    /// when the editor closes and when the app is about to run.
    var schema: ExtractionSchema = .starter

    var selectedDocumentID: String?
    var selectedFieldName: String?

    var selectedDocument: SourceDocument? {
        documents.first { $0.id == selectedDocumentID } ?? documents.first
    }

    var selectedResult: DocumentResult? {
        selectedDocument.flatMap { results[$0.sha256] }
    }

    var selectedField: FieldResult? {
        guard let name = selectedFieldName else { return nil }
        return selectedResult?.fields[name]
    }

    // MARK: - Settings

    var settings = ExtractionSettings()
    var providerID: String = Provider.nim.id
    var model: String = Provider.nim.defaultModel
    var customBaseURL: String = ""
    var apiKey: String = ""
    var availableModels: [String] = []

    var provider: Provider {
        Provider.all.first { $0.id == providerID } ?? .nim
    }

    // MARK: - Run status

    enum RunPhase: Equatable {
        case idle
        case running(completed: Int, total: Int, message: String)
        case finished(accepted: Int, cells: Int, review: Int)
        case failed(String)
    }

    private(set) var phase: RunPhase = .idle
    private var runTask: Task<Void, Never>?

    var isRunning: Bool {
        if case .running = phase { return true }
        return false
    }

    var canRun: Bool {
        !documents.isEmpty && schema.isValid && !apiKey.isEmpty && !isRunning
    }

    /// Why the run button is disabled, phrased as the next thing to do.
    var runBlocker: String? {
        if isRunning { return nil }
        if documents.isEmpty { return "Add one or more PDFs to get started." }
        if apiKey.isEmpty { return "Add an API key in Settings to run an extraction." }
        if let problem = schema.problems.first { return problem }
        return nil
    }

    // MARK: - Lifecycle

    init() {
        loadSchema()
        loadPreferences()
    }

    // MARK: - Documents

    /// Add PDFs, skipping duplicates by content hash.
    ///
    /// Two files with the same contents under different names are one document:
    /// extracting from both would double-count them in any dataset built here.
    @discardableResult
    func addDocuments(urls: [URL]) -> [String] {
        var problems: [String] = []
        for url in urls.sorted(by: { $0.lastPathComponent < $1.lastPathComponent }) {
            guard url.pathExtension.lowercased() == "pdf" else { continue }
            do {
                let document = try SourceDocument(url: url)
                if documents.contains(where: { $0.sha256 == document.sha256 }) {
                    problems.append("\(document.name) is already open (identical contents).")
                    continue
                }
                documents.append(document)
                if selectedDocumentID == nil { selectedDocumentID = document.id }
            } catch {
                problems.append(error.localizedDescription)
            }
        }
        return problems
    }

    func removeDocument(id: String) {
        documents.removeAll { $0.id == id }
        results[id] = nil
        if selectedDocumentID == id {
            selectedDocumentID = documents.first?.id
            selectedFieldName = nil
        }
    }

    func removeAllDocuments() {
        documents.removeAll()
        results.removeAll()
        selectedDocumentID = nil
        phase = .idle
    }

    // MARK: - Running

    func run() {
        guard canRun else { return }
        persistSchema()
        let client: ModelClient
        do {
            client = try ModelClient(
                provider: provider,
                model: model,
                apiKey: apiKey,
                baseURL: customBaseURL.isEmpty ? nil : customBaseURL,
                temperature: 0,
                seed: 0,
                maxTokens: 1536
            )
        } catch {
            phase = .failed(error.localizedDescription)
            return
        }

        let extractor = Extractor(schema: schema, client: client, settings: settings)
        let queue = documents
        phase = .running(completed: 0, total: queue.count, message: "Starting")

        runTask = Task { [weak self] in
            let total = queue.count
            var completed = 0
            for document in queue {
                if Task.isCancelled { break }
                // Snapshot the counter: the progress closure and the Task it
                // spawns are both @Sendable, and a mutable local cannot be
                // captured by concurrently-executing code.
                let done = completed
                let result = await extractor.extract(document) { message in
                    Task { @MainActor [weak self] in
                        self?.phase = .running(completed: done,
                                               total: total,
                                               message: message)
                    }
                }
                completed += 1
                let finished = completed
                await MainActor.run { [weak self] in
                    guard let self else { return }
                    self.results[document.sha256] = result
                    self.phase = .running(completed: finished,
                                          total: total,
                                          message: "\(document.name) done")
                }
            }
            // Multi-statement so the closure infers Void rather than
            // Void?, which `MainActor.run` would report as an unused result.
            await MainActor.run { [weak self] in
                self?.finishRun()
            }
        }
    }

    func cancelRun() {
        runTask?.cancel()
        runTask = nil
        phase = .idle
    }

    private func finishRun() {
        runTask = nil
        let cells = results.values.reduce(0) { $0 + $1.fields.count }
        let accepted = results.values.reduce(0) { $0 + $1.acceptedCount }
        let review = results.values.reduce(0) { $0 + $1.reviewCount }
        phase = .finished(accepted: accepted, cells: cells, review: review)
    }

    // MARK: - Aggregates

    var totalAccepted: Int { results.values.reduce(0) { $0 + $1.acceptedCount } }
    var totalCells: Int { results.values.reduce(0) { $0 + $1.fields.count } }
    var totalReview: Int { results.values.reduce(0) { $0 + $1.reviewCount } }

    var acceptanceRate: Double {
        totalCells == 0 ? 0 : Double(totalAccepted) / Double(totalCells)
    }

    /// Results in the order documents were added, for stable export.
    var orderedResults: [DocumentResult] {
        documents.compactMap { results[$0.sha256] }
    }

    // MARK: - Persistence

    private var schemaURL: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory,
                                            in: .userDomainMask)[0]
            .appendingPathComponent("Index", isDirectory: true)
        try? FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
        return base.appendingPathComponent("schema.json")
    }

    /// Write the schema to Application Support. Called when the editor
    /// closes and before a run, not on every edit.
    func persistSchema() {
        guard let data = try? schema.jsonData() else { return }
        try? data.write(to: schemaURL, options: .atomic)
    }

    private func loadSchema() {
        guard let loaded = try? ExtractionSchema.load(from: schemaURL) else { return }
        schema = loaded
    }

    func loadSchema(from url: URL) throws {
        schema = try ExtractionSchema.load(from: url)
    }

    func exportSchema(to url: URL) throws {
        try schema.jsonData().write(to: url, options: .atomic)
    }

    /// Preferences live in `UserDefaults`; the API key lives in the keychain,
    /// because a key in a plist is a key in a backup, a sync and a support
    /// bundle.
    private func loadPreferences() {
        let defaults = UserDefaults.standard
        providerID = defaults.string(forKey: "providerID") ?? Provider.nim.id
        model = defaults.string(forKey: "model") ?? Provider.nim.defaultModel
        customBaseURL = defaults.string(forKey: "customBaseURL") ?? ""
        if let stored = defaults.object(forKey: "maxExcerptCharacters") as? Int {
            settings.maxExcerptCharacters = stored
        }
        if let stored = defaults.object(forKey: "fieldsPerCall") as? Int {
            settings.fieldsPerCall = stored
        }
        apiKey = Keychain.read(account: providerID) ?? ""
    }

    func savePreferences() {
        let defaults = UserDefaults.standard
        defaults.set(providerID, forKey: "providerID")
        defaults.set(model, forKey: "model")
        defaults.set(customBaseURL, forKey: "customBaseURL")
        defaults.set(settings.maxExcerptCharacters, forKey: "maxExcerptCharacters")
        defaults.set(settings.fieldsPerCall, forKey: "fieldsPerCall")
        Keychain.write(apiKey, account: providerID)
    }

    func refreshModels() async {
        guard !apiKey.isEmpty else { return }
        guard let client = try? ModelClient(provider: provider, model: model,
                                            apiKey: apiKey,
                                            baseURL: customBaseURL.isEmpty ? nil : customBaseURL)
        else { return }
        availableModels = (try? await client.availableModels()) ?? []
    }
}
