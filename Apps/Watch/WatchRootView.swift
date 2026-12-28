import SwiftUI
import VitalsCore

struct WatchRootView: View {
    @EnvironmentObject private var model: WatchModel

    var body: some View {
        NavigationStack {
            List {
                WorkoutSection(workout: model.workout)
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

private struct WorkoutSection: View {
    @ObservedObject var workout: WorkoutController

    var body: some View {
        Section("Dense heart rate") {
            Button(workout.isRunning ? "Stop workout" : "Start workout") {
                Task { await workout.toggle() }
            }
            if let bpm = workout.heartRateBPM {
                Text("\(Int(bpm.rounded())) bpm")
                    .font(.title3.monospacedDigit())
            }
            if let message = workout.message {
                Text(message)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
            }
        }
    }
}
