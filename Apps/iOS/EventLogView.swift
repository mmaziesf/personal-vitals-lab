import SwiftUI
import VitalsCore

struct EventLogView: View {
    @EnvironmentObject private var model: AppModel
    @State private var showingEditor = false

    var body: some View {
        NavigationStack {
            Group {
                if model.events.isEmpty {
                    ContentUnavailableView("No events", systemImage: "list.bullet.clipboard", description: Text("Log a symptom, illness, medication, or lab result."))
                } else {
                    List {
                        ForEach(model.events) { event in
                            VStack(alignment: .leading, spacing: 4) {
                                Text(event.title)
                                    .font(.body.weight(.semibold))
                                Text(event.kind.rawValue.capitalized)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                Text(event.startedAt.formatted(date: .abbreviated, time: .shortened))
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                if let severity = event.severity {
                                    Text("Severity \(severity) / 10")
                                        .font(.caption)
                                }
                                if let notes = event.notes, !notes.isEmpty {
                                    Text(notes)
                                        .font(.subheadline)
                                }
                            }
                            .padding(.vertical, 4)
                        }
                        .onDelete { offsets in
                            for index in offsets {
                                model.delete(event: model.events[index])
                            }
                        }
                    }
                }
            }
            .navigationTitle("Log")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Button {
                        showingEditor = true
                    } label: {
                        Image(systemName: "plus")
                    }
                }
            }
            .sheet(isPresented: $showingEditor) {
                EventEditorView()
            }
        }
    }
}

struct EventEditorView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss

    @State private var kind: UserEventKind = .symptom
    @State private var title = ""
    @State private var notes = ""
    @State private var includeSeverity = false
    @State private var severity = 3
    @State private var startedAt = Date()
    @State private var includeEnd = false
    @State private var endedAt = Date()
    @State private var editorError: String?

    var body: some View {
        NavigationStack {
            Form {
                Picker("Kind", selection: $kind) {
                    ForEach(UserEventKind.allCases, id: \.self) { item in
                        Text(item.rawValue.capitalized).tag(item)
                    }
                }
                TextField("Title", text: $title)
                TextField("Notes", text: $notes, axis: .vertical)
                    .lineLimit(3...6)
                Toggle("Severity", isOn: $includeSeverity)
                if includeSeverity {
                    Stepper("Severity \(severity)", value: $severity, in: 0...10)
                }
                DatePicker("Started", selection: $startedAt)
                Toggle("End time", isOn: $includeEnd)
                if includeEnd {
                    DatePicker("Ended", selection: $endedAt)
                }
            }
            .navigationTitle("New event")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { save() }
                }
            }
            .alert("Check the event", isPresented: Binding(
                get: { editorError != nil },
                set: { if !$0 { editorError = nil } }
            )) {
                Button("OK", role: .cancel) {}
            } message: {
                Text(editorError ?? "")
            }
        }
    }

    private func save() {
        let now = Date()
        do {
            try UserEventValidation.validate(
                title: title,
                severity: includeSeverity ? severity : nil,
                startedAt: startedAt,
                endedAt: includeEnd ? endedAt : nil
            )
        } catch {
            editorError = error.localizedDescription
            return
        }
        let event = UserEvent(
            clientUUID: UUID().uuidString,
            kind: kind,
            title: title,
            notes: notes.isEmpty ? nil : notes,
            severity: includeSeverity ? severity : nil,
            startedAt: startedAt,
            endedAt: includeEnd ? endedAt : nil,
            createdAt: now,
            updatedAt: now
        )
        model.save(event: event)
        dismiss()
    }
}
