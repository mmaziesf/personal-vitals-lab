import Foundation
import VitalsCore

@MainActor
final class WatchModel: ObservableObject {
    @Published var events: [UserEvent] = []
    @Published var message: String?
    @Published var kind: UserEventKind = .symptom
    @Published var title = ""
    @Published var includeSeverity = false
    @Published var severity = 3
    @Published var selection = RawChannelSelection()
    @Published var pendingTransfers = 0

    let workout = WorkoutController()
    let recorder: RawSensorRecorder
    private let database: VitalsDatabase?
    private let connectivity = WatchConnectivityHub()

    init() {
        database = try? VitalsDatabase.openApplicationSupport()
        recorder = RawSensorRecorder(transfer: connectivity)
        workout.recorder = recorder
        connectivity.onPendingCountChange = { [weak self] count in
            Task { @MainActor in
                self?.pendingTransfers = count
            }
        }
    }

    func start() {
        connectivity.start()
        pendingTransfers = connectivity.pendingCount
        reload()
    }

    func toggleRecording() async {
        if recorder.isRecording || workout.isRunning {
            recorder.stop(activity: workout.activity.rawValue)
            await workout.stop()
        } else {
            await workout.start()
            recorder.start(selection: selection, activity: workout.activity.rawValue)
        }
    }

    func log() {
        guard let database else {
            message = "Could not open the watch database."
            return
        }
        let now = Date()
        let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
        let eventTitle = trimmed.isEmpty ? kind.rawValue.capitalized : trimmed
        let event = UserEvent(
            clientUUID: UUID().uuidString,
            kind: kind,
            title: eventTitle,
            severity: includeSeverity ? severity : nil,
            startedAt: now,
            createdAt: now,
            updatedAt: now
        )
        do {
            _ = try database.save(event: event)
            let envelope = WatchEventEnvelope(
                clientUUID: event.clientUUID,
                kind: event.kind.rawValue,
                title: event.title,
                severity: event.severity,
                startedAt: event.startedAt
            )
            connectivity.send(event: envelope)
            title = ""
            message = "Saved. It will show on iPhone when the phone app is reachable."
            reload()
        } catch {
            message = error.localizedDescription
        }
    }

    private func reload() {
        events = (try? database?.events()) ?? []
    }
}
