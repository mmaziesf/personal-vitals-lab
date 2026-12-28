import SwiftUI
import VitalsCore

struct WatchRootView: View {
    @EnvironmentObject private var model: WatchModel

    var body: some View {
        NavigationStack {
            List {
                RecordingSection(model: model)
                Section("Quick log") {
                    Picker("Kind", selection: $model.kind) {
                        ForEach(UserEventKind.allCases, id: \.self) { kind in
                            Text(kind.rawValue.capitalized).tag(kind)
                        }
                    }
                    TextField("Title", text: $model.title)
                    Toggle("Severity", isOn: $model.includeSeverity)
                    if model.includeSeverity {
                        Stepper("\(model.severity)", value: $model.severity, in: 0...10)
                    }
                    Button("Save event") { model.log() }
                    if let message = model.message {
                        Text(message)
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                }
                Section("On this watch") {
                    if model.events.isEmpty {
                        Text("No events yet")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(model.events.prefix(8)) { event in
                        VStack(alignment: .leading) {
                            Text(event.title)
                            Text(event.startedAt.formatted(date: .abbreviated, time: .shortened))
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                    }
                }
            }
            .navigationTitle("Vitals")
        }
    }
}

private struct RecordingSection: View {
    @ObservedObject var model: WatchModel
    @ObservedObject var workout: WorkoutController
    @ObservedObject var recorder: RawSensorRecorder

    init(model: WatchModel) {
        self.model = model
        self.workout = model.workout
        self.recorder = model.recorder
    }

    var body: some View {
        Section("Raw recording") {
            Picker("Activity", selection: $workout.activity) {
                ForEach(WorkoutActivityChoice.allCases) { choice in
                    Text(choice.rawValue.capitalized).tag(choice)
                }
            }
            .disabled(recorder.isRecording)
            Toggle("High-rate IMU", isOn: selectionBinding(\.highRateIMU))
                .disabled(recorder.isRecording)
            Toggle("Fallback IMU + gyro", isOn: selectionBinding(\.fallbackIMU))
                .disabled(recorder.isRecording)
            Toggle("Altimeter", isOn: selectionBinding(\.altimeter))
                .disabled(recorder.isRecording)
            Toggle("Magnetometer", isOn: selectionBinding(\.magnetometer))
                .disabled(recorder.isRecording)
            Toggle("Workout telemetry", isOn: selectionBinding(\.workoutTelemetry))
                .disabled(recorder.isRecording)
            Toggle("Background accel", isOn: selectionBinding(\.sensorRecorder))
                .disabled(recorder.isRecording)
            Toggle("Water depth", isOn: selectionBinding(\.waterSubmersion))
                .disabled(recorder.isRecording)
            Button(recorder.isRecording ? "Stop recording" : "Start recording") {
                Task { await model.toggleRecording() }
            }
            if let started = recorder.startedAt, recorder.isRecording {
                TimelineView(.periodic(from: started, by: 1)) { context in
                    Text(durationText(from: started, to: context.date))
                        .font(.title3.monospacedDigit())
                }
            }
            if let bpm = recorder.heartRateBPM ?? workout.heartRateBPM {
                Text("\(Int(bpm.rounded())) bpm")
                    .font(.title3.monospacedDigit())
            }
            Text("\(recorder.totalSamples) samples · \(recorder.imuSource)")
                .font(.caption2)
            Text("Transfer pending: \(model.pendingTransfers)")
                .font(.caption2)
                .foregroundStyle(.secondary)
            ForEach(recorder.sampleCounts.keys.sorted(), id: \.self) { channel in
                Text("\(channel): \(recorder.sampleCounts[channel] ?? 0)")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
            if let message = workout.message {
                Text(message)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
            Text(recorder.status)
                .font(.caption2)
                .foregroundStyle(.secondary)
            Text("Personal research only. Not a medical device.")
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
    }

    private func durationText(from start: Date, to now: Date) -> String {
        let seconds = max(0, Int(now.timeIntervalSince(start)))
        return String(format: "%d:%02d", seconds / 60, seconds % 60)
    }

    private func selectionBinding(_ keyPath: WritableKeyPath<RawChannelSelection, Bool>) -> Binding<Bool> {
        Binding(
            get: { model.selection[keyPath: keyPath] },
            set: { model.selection[keyPath: keyPath] = $0 }
        )
    }
}
