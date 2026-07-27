//
//  SchemaEditorView.swift
//  Index
//
//  Editing the schema: the fields to extract and how to read them.
//
//  The description and guidance boxes are the important controls, and the
//  layout says so. They are both the prompt the model sees and the query used
//  to find the right pages, so vague wording costs accuracy twice -- which is
//  why the placeholders are written as examples of the right level of detail
//  rather than as "Enter a description".
//

import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct SchemaEditorView: View {

    @Environment(AppState.self) private var state
    @Environment(\.dismiss) private var dismiss
    @State private var selection: String?

    var body: some View {
        @Bindable var state = state

        VStack(spacing: 0) {
            HSplitView {
                fieldList
                    .frame(minWidth: 220, idealWidth: 250, maxWidth: 320)
                detail
                    .frame(minWidth: 420)
            }
            Divider()
            footer
        }
        .onAppear { selection = selection ?? state.schema.fields.first?.name }
    }

    // MARK: - List

    private var fieldList: some View {
        @Bindable var state = state

        return VStack(spacing: 0) {
            List(selection: $selection) {
                Section {
                    ForEach(state.schema.fields) { field in
                        HStack(spacing: 8) {
                            Image(systemName: field.type.symbolName)
                                .foregroundStyle(.secondary)
                                .frame(width: 16)
                            VStack(alignment: .leading, spacing: 1) {
                                Text(field.name)
                                    .font(.system(.body, design: .monospaced))
                                Text(field.type.label)
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            if !field.problems.isEmpty {
                                Image(systemName: "exclamationmark.triangle.fill")
                                    .foregroundStyle(.orange)
                                    .help(field.problems.joined(separator: "\n"))
                            }
                        }
                        .tag(field.name)
                    }
                    .onMove { indices, destination in
                        state.schema.fields.move(fromOffsets: indices, toOffset: destination)
                    }
                } header: {
                    Text("Fields")
                } footer: {
                    Text("Fields are extracted in this order, in batches.")
                        .font(.caption2)
                }
            }
            .listStyle(.sidebar)

            HStack {
                Button {
                    addField()
                } label: {
                    Label("Add Field", systemImage: "plus")
                }
                Spacer()
                Button(role: .destructive) {
                    removeSelectedField()
                } label: {
                    Label("Remove", systemImage: "minus")
                }
                .disabled(selection == nil || state.schema.fields.count <= 1)
            }
            .labelStyle(.iconOnly)
            .padding(8)
            .background(.bar)
        }
    }

    // MARK: - Detail

    @ViewBuilder
    private var detail: some View {
        @Bindable var state = state

        if let index = state.schema.fields.firstIndex(where: { $0.name == selection }) {
            FieldEditor(field: $state.schema.fields[index])
        } else {
            EmptyPane(symbol: "sidebar.left",
                      title: "Select a field",
                      message: "Choose a field on the left, or add a new one.")
        }
    }

    // MARK: - Footer

    private var footer: some View {
        @Bindable var state = state

        return HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                TextField("Schema name", text: $state.schema.name)
                    .textFieldStyle(.plain)
                    .font(.headline)
                    .frame(maxWidth: 260)
                Text("version \(state.schema.version) · hash \(state.schema.shortHash)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .help("The hash identifies this exact set of field definitions. "
                          + "It goes into every run's manifest.")
            }

            Spacer()

            if let problem = state.schema.problems.first {
                Label(problem, systemImage: "exclamationmark.triangle.fill")
                    .font(.caption)
                    .foregroundStyle(.orange)
                    .lineLimit(2)
                    .frame(maxWidth: 300, alignment: .trailing)
            }

            Button("Import…", action: importSchema)
            Button("Export…", action: exportSchema)
            Button("Done") {
                // Persisted here rather than on every edit: the field editor
                // binds straight into `schema.fields[i]`, so saving on change
                // would rewrite the file on every keystroke.
                state.persistSchema()
                dismiss()
            }
            .keyboardShortcut(.defaultAction)
            .disabled(!state.schema.isValid)
        }
        .padding(12)
        .background(.bar)
    }

    // MARK: - Actions

    private func addField() {
        var name = "new_field"
        var suffix = 2
        while state.schema.fields.contains(where: { $0.name == name }) {
            name = "new_field_\(suffix)"
            suffix += 1
        }
        state.schema.fields.append(FieldSpec(name: name))
        selection = name
    }

    private func removeSelectedField() {
        guard let selection else { return }
        state.schema.fields.removeAll { $0.name == selection }
        self.selection = state.schema.fields.first?.name
    }

    private func importSchema() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.json]
        panel.message = "Choose a schema written by Index or by the index command-line tool."
        guard panel.runModal() == .OK, let url = panel.url else { return }
        try? state.loadSchema(from: url)
        selection = state.schema.fields.first?.name
    }

    private func exportSchema() {
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.json]
        panel.nameFieldStringValue = "\(state.schema.name).json"
        guard panel.runModal() == .OK, let url = panel.url else { return }
        try? state.exportSchema(to: url)
    }
}

// MARK: - Field editor

private struct FieldEditor: View {

    @Binding var field: FieldSpec
    @State private var choicesText = ""

    var body: some View {
        Form {
            Section {
                TextField("Column name", text: $field.name, prompt: Text("total_assets"))
                    .font(.system(.body, design: .monospaced))
                Picker("Type", selection: $field.type) {
                    ForEach(FieldType.allCases) { type in
                        Label(type.label, systemImage: type.symbolName).tag(type)
                    }
                }
                Toggle("Expected in every document", isOn: $field.required)
                    .help("When on, a document with no value is reported as a failure "
                          + "rather than a legitimate absence.")
            } header: {
                Text("Column")
            }

            Section {
                TextField("What it is", text: $field.description, prompt: Text(
                    "Total consolidated assets at the reporting date."
                ), axis: .vertical)
                .lineLimit(2...4)

                TextField("How to choose", text: $field.guidance, prompt: Text(
                    "Use the consolidated balance sheet, not the parent-only one. "
                    + "Copy the figure as printed; do not convert."
                ), axis: .vertical)
                .lineLimit(2...5)
            } header: {
                Text("Instructions to the model")
            } footer: {
                Text("These words are both the prompt and the search query used to find the "
                     + "right pages. Write them as you would brief a research assistant.")
                    .font(.caption)
            }

            if field.type.isNumeric {
                Section("Numbers") {
                    Picker("Report values in", selection: $field.unit) {
                        ForEach(["units", "thousands", "millions", "billions"], id: \.self) {
                            Text($0.capitalized).tag($0)
                        }
                    }
                    Picker("Documents state figures in", selection: $field.sourceScale) {
                        Text("As printed").tag("")
                        ForEach(["thousands", "millions", "billions"], id: \.self) {
                            Text($0.capitalized).tag($0)
                        }
                    }
                    .help("For documents that declare their scale once in a column header "
                          + "(\"in thousands of pounds\") and never again. A scale word "
                          + "printed next to a figure always wins.")
                }
            }

            if field.type == .date {
                Section("Dates") {
                    Toggle("Read 05/03 as 5 March, not 3 May", isOn: $field.dayFirst)
                }
            }

            if field.type == .enumeration {
                Section {
                    TextField("Choices, one per line", text: $choicesText, axis: .vertical)
                        .lineLimit(3...8)
                        .font(.system(.body, design: .monospaced))
                        .onChange(of: choicesText) { _, new in
                            field.choices = new
                                .split(separator: "\n")
                                .map { $0.trimmingCharacters(in: .whitespaces) }
                                .filter { !$0.isEmpty }
                        }
                } header: {
                    Text("Permitted labels")
                } footer: {
                    Text("The model is constrained to these exactly, so include a catch-all "
                         + "such as \"other\" and a \"not stated\".")
                        .font(.caption)
                }
            }

            Section {
                TextField("Examples, one per line", text: Binding(
                    get: { field.examples.joined(separator: "\n") },
                    set: {
                        field.examples = $0.split(separator: "\n")
                            .map { String($0).trimmingCharacters(in: .whitespaces) }
                            .filter { !$0.isEmpty }
                    }
                ), axis: .vertical)
                .lineLimit(2...5)
                .font(.system(.body, design: .monospaced))
            } header: {
                Text("Worked examples")
            } footer: {
                Text("Two or three well-chosen examples move accuracy more than any amount of "
                     + "prompt rewording.")
                    .font(.caption)
            }

            if !field.problems.isEmpty {
                Section {
                    ForEach(field.problems, id: \.self) { problem in
                        Label(problem, systemImage: "exclamationmark.triangle.fill")
                            .foregroundStyle(.orange)
                            .font(.callout)
                    }
                }
            }
        }
        .formStyle(.grouped)
        .onAppear { choicesText = field.choices.joined(separator: "\n") }
        .onChange(of: field.name) { _, _ in
            choicesText = field.choices.joined(separator: "\n")
        }
    }
}
