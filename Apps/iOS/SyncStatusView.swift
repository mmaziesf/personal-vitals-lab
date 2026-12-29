import SwiftUI
import VitalsCore

struct SyncStatusView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        NavigationStack {
            List {
                Section {
                    if model.isSyncing {
                        HStack(alignment: .top) {
                            ProgressView()
                            VStack(alignment: .leading, spacing: 2) {
                                Text(model.syncProgressTitle)
                                if let detail = model.syncProgressDetail {
                                    Text(detail)
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                        }
                        Text("Keep the app open while syncing. Sync pauses when the iPhone locks or the app goes to the background, and continues when you reopen it.")
                            .font(.footnote)
                            .foregroundStyle(.secondary)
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
