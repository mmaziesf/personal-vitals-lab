import SwiftUI
import VitalsCore

struct ExportView: View {
    @EnvironmentObject private var model: AppModel
    @State private var start = Calendar.current.date(byAdding: .day, value: -365, to: Date()) ?? Date()
    @State private var end = Date()
    @State private var includeEvents = true
    @State private var includeDailyFeatures = true
    @State private var includeRawWaveforms = true
    @State private var selected: Set<String> = Set(VitalCatalog.all.map(\.identifier))

    var body: some View {
        NavigationStack {
            Form {
                Section("Range") {
                    DatePicker("Start", selection: $start)
                    DatePicker("End", selection: $end)
                    Button("All stored dates") {
                        start = ISO8601Time.date(from: "2005-01-01T00:00:00.000Z") ?? start
                        end = Date()
                    }
                }
                Section("Also include") {
                    Toggle("Event log", isOn: $includeEvents)
                    Toggle("Daily features", isOn: $includeDailyFeatures)
                    Toggle("Raw waveforms", isOn: $includeRawWaveforms)
                }
                Section {
                    Button("Select all") { selected = Set(VitalCatalog.all.map(\.identifier)) }
                    Button("Select none") { selected = [] }
                }
                Section("Types") {
                    ForEach(VitalCatalog.all) { type in
                        Button {
                            toggle(type.identifier)
                        } label: {
                            HStack {
                                Text(type.displayName)
                                    .foregroundStyle(.primary)
                                Spacer()
                                if selected.contains(type.identifier) {
                                    Image(systemName: "checkmark")
                                        .foregroundStyle(.tint)
                                }
                            }
                        }
                    }
                }
                Section {
                    Button {
                        model.export(
                            types: VitalCatalog.all.map(\.identifier).filter { selected.contains($0) },
                            start: start,
                            end: end,
                            includeEvents: includeEvents,
                            includeDailyFeatures: includeDailyFeatures,
                            includeRawWaveforms: includeRawWaveforms
                        )
                    } label: {
                        if model.isExporting {
                            HStack {
                                ProgressView()
                                Text(model.isCancellingExport ? "Cancelling…" : "Exporting…")
                            }
                        } else {
                            Text("Create export")
                        }
                    }
                    .disabled(model.isExporting || (selected.isEmpty && !includeRawWaveforms && !includeEvents && !includeDailyFeatures))
                    if model.isExporting {
                        if let progress = model.exportProgress {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(progress.currentFile == "zip" ? "Building zip…" : "Writing \(progress.currentFile)")
                                    .font(.subheadline)
                                Text("\(progress.rowsWritten) rows in this file · \(progress.totalRows) rows total · file \(min(progress.filesCompleted + 1, max(progress.filesTotal, 1))) of \(progress.filesTotal)")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                if progress.filesTotal > 0 {
                                    ProgressView(value: Double(progress.filesCompleted), total: Double(progress.filesTotal))
                                }
                            }
                        } else {
                            Text("Preparing export…")
                                .font(.subheadline)
                        }
                        Button("Cancel export", role: .cancel) {
                            model.cancelExport()
                        }
                        .disabled(model.isCancellingExport)
                        Text("A full-history export can take several minutes. Keep the app open if you can.")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
                    }
                    if let url = model.exportURL {
                        ShareLink(item: url) {
                            Label("Share zip", systemImage: "square.and.arrow.up")
                        }
                        Text(url.lastPathComponent)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Text("The zip holds CSV files and manifest.json. Timestamps are UTC. Percent values use a 0–100 scale. This is a personal research export, not a medical record.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Export")
        }
    }

    private func toggle(_ identifier: String) {
        if selected.contains(identifier) {
            selected.remove(identifier)
        } else {
            selected.insert(identifier)
        }
    }
}
