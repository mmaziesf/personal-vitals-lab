import SwiftUI
import VitalsCore

struct RawSessionView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Text("Waveform sessions recorded on Apple Watch and copied here over Watch Connectivity. Counts are samples stored on this iPhone. This is personal research data, not a medical record.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                Section("Sessions") {
                    if model.rawSessions.isEmpty {
                        Text("No raw sessions yet. Start a recording on the watch, then open this app.")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(model.rawSessions) { session in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(session.startedAt.formatted(date: .abbreviated, time: .shortened))
                                .font(.body.weight(.semibold))
                            Text("\(session.sampleCount) samples · \(session.chunkCount) chunks")
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                            if let activity = session.activity {
                                Text(activity.capitalized)
                                    .font(.caption)
                            }
                            if let imu = session.imuSource {
                                Text("IMU source: \(imu)")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            Text(session.channels.joined(separator: ", "))
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                            Text(session.transferStatus)
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                        .padding(.vertical, 4)
                    }
                }
            }
            .navigationTitle("Raw")
        }
    }
}
