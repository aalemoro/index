//
//  SettingsView.swift
//  Index
//
//  Model, key, and the two pipeline settings worth exposing.
//
//  Most of the extraction settings are deliberately not here. Every one of them
//  changes the numbers the app produces and is recorded in the run manifest;
//  putting them behind a slider invites a user to nudge one until the output
//  looks better, which is the opposite of what this tool is for. The two that
//  are exposed -- excerpt size and fields per request -- affect cost and
//  reliability rather than what counts as a valid answer.
//

import AppKit
import SwiftUI

struct SettingsView: View {

    @Environment(AppState.self) private var state
    @State private var isRefreshing = false
    @State private var refreshError: String?

    var body: some View {
        TabView {
            modelTab
                .tabItem { Label("Model", systemImage: "cpu") }
            pipelineTab
                .tabItem { Label("Extraction", systemImage: "slider.horizontal.3") }
            aboutTab
                .tabItem { Label("About", systemImage: "info.circle") }
        }
        .frame(width: 560, height: 400)
        .onDisappear { state.savePreferences() }
    }

    // MARK: - Model

    private var modelTab: some View {
        @Bindable var state = state

        return Form {
            Section {
                Picker("Provider", selection: $state.providerID) {
                    ForEach(Provider.all) { provider in
                        Text(provider.label).tag(provider.id)
                    }
                }
                .onChange(of: state.providerID) { _, new in
                    state.model = Provider.all.first { $0.id == new }?.defaultModel ?? ""
                    state.apiKey = Keychain.read(account: new) ?? ""
                    state.availableModels = []
                }

                if state.provider.id == Provider.openAICompatible.id {
                    TextField("Endpoint", text: $state.customBaseURL,
                              prompt: Text("https://api.example.com/v1"))
                }

                SecureField("API key", text: $state.apiKey)
                Text(state.provider.keychainHint)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } header: {
                Text("Endpoint")
            } footer: {
                Label("The key is stored in your macOS keychain, not in preferences.",
                      systemImage: "lock.fill")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            Section("Model") {
                if state.availableModels.isEmpty {
                    TextField("Model identifier", text: $state.model,
                              prompt: Text(state.provider.defaultModel))
                        .font(.system(.body, design: .monospaced))
                } else {
                    Picker("Model", selection: $state.model) {
                        ForEach(state.availableModels, id: \.self) { model in
                            Text(model).tag(model)
                        }
                    }
                }

                if let note = RecommendedModels.notes[state.model] {
                    Text(note).font(.caption).foregroundStyle(.secondary)
                }

                HStack {
                    Button {
                        Task {
                            isRefreshing = true
                            refreshError = nil
                            await state.refreshModels()
                            if state.availableModels.isEmpty {
                                refreshError = "The endpoint returned no models. "
                                    + "Check the key and the endpoint URL."
                            }
                            isRefreshing = false
                        }
                    } label: {
                        if isRefreshing {
                            ProgressView().controlSize(.small)
                        } else {
                            Text("Load available models")
                        }
                    }
                    .disabled(state.apiKey.isEmpty || isRefreshing)

                    if !state.availableModels.isEmpty {
                        Text("\(state.availableModels.count) available")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }

                if let refreshError {
                    Label(refreshError, systemImage: "exclamationmark.triangle")
                        .font(.caption)
                        .foregroundStyle(.orange)
                }
            }

            Section {
                LabeledContent("Temperature", value: "0")
                LabeledContent("Seed", value: "0")
            } header: {
                Text("Sampling")
            } footer: {
                Text("Fixed, and not adjustable. Extraction is a measurement, not a creative "
                     + "task: a non-zero temperature makes a run irreproducible even with a "
                     + "fixed seed on most providers.")
                    .font(.caption)
            }
        }
        .formStyle(.grouped)
    }

    // MARK: - Pipeline

    private var pipelineTab: some View {
        @Bindable var state = state

        return Form {
            Section {
                LabeledContent("Excerpt size") {
                    HStack {
                        Slider(
                            value: Binding(
                                get: { Double(state.settings.maxExcerptCharacters) },
                                set: { state.settings.maxExcerptCharacters = Int($0) }
                            ),
                            in: 6_000...60_000,
                            step: 2_000
                        )
                        Text("\(state.settings.maxExcerptCharacters / 1000)k")
                            .monospacedDigit()
                            .frame(width: 42, alignment: .trailing)
                    }
                }
                Text("How much of each document is sent per request, in characters. Roughly "
                     + "four characters per token. Larger costs more and risks the model "
                     + "losing the thread; smaller risks the answer not being in the excerpt.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } header: {
                Text("Retrieval")
            }

            Section {
                Stepper(
                    "Fields per request: \(state.settings.fieldsPerCall)",
                    value: $state.settings.fieldsPerCall,
                    in: 1...24
                )
                Text("Retrieval runs once per batch, so a batch of related fields gets an "
                     + "excerpt aimed at them. One large batch is cheaper; several small ones "
                     + "are usually more accurate.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } header: {
                Text("Batching")
            }

            Section {
                LabeledContent("Grounding threshold",
                               value: String(format: "%.2f", state.settings.minimumGroundingRatio))
                LabeledContent("Withhold ungrounded values", value: "Always")
                LabeledContent("Withhold values not in their evidence", value: "Always")
            } header: {
                Text("Verification")
            } footer: {
                Text("Not adjustable here. These are what make the output auditable, and a "
                     + "run with them relaxed should be an explicit choice made at the command "
                     + "line, where it is recorded in the manifest.")
                    .font(.caption)
            }
        }
        .formStyle(.grouped)
    }

    // MARK: - About

    private var aboutTab: some View {
        VStack(spacing: 14) {
            Image(nsImage: NSApp.applicationIconImage)
                .resizable()
                .frame(width: 84, height: 84)
            Text("Index").font(.title.weight(.semibold))
            Text("Version \(Bundle.main.shortVersion) (\(Bundle.main.buildNumber))")
                .font(.caption)
                .foregroundStyle(.secondary)
            Text("Auditable data extraction from financial and regulatory PDFs.")
                .font(.callout)
                .multilineTextAlignment(.center)
                .foregroundStyle(.secondary)
                .frame(maxWidth: 380)

            HStack(spacing: 16) {
                Link("Methodology", destination: URL(string:
                    "https://github.com/alessandrogaudio03-wq/index/blob/main/docs/METHODOLOGY.md")!)
                Link("Source", destination: URL(string:
                    "https://github.com/alessandrogaudio03-wq/index")!)
            }
            .font(.callout)

            Spacer()
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

extension Bundle {
    var shortVersion: String {
        object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1.0"
    }
    var buildNumber: String {
        object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "1"
    }
}
