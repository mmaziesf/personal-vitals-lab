import SwiftUI
import VitalsCore

struct SyncStatusView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        NavigationStack {
            List {
                Section {
                    if model.isSyncing {
                        HStack {
                            ProgressView()
                            Text("Syncing Health data…")
                        }
                    } else {
                        Button("Sync now") {
                            Task { await model.syncNow() }
                        }
                    }
                    Text("Counts are rows stored on this iPhone. Open the app to pull new samples. The first sync reads the full history, one type at a time.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                Section("Types") {
                    if model.statuses.isEmpty {
                        Text("No status yet.")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(model.statuses) { status in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(status.displayName)
                                .font(.body.weight(.semibold))
                            Text("\(status.sampleCount) stored")
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                            if let last = status.lastSampleStart {
                                Text("Last sample \(last.formatted(date: .abbreviated, time: .shortened))")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            } else {
                                Text("No samples yet")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            if let error = status.lastError {
                                Text(error)
                                    .font(.caption)
                                    .foregroundStyle(.red)
                            }
                        }
                        .padding(.vertical, 4)
                    }
                }
            }
            .navigationTitle("Sync")
        }
    }
}
