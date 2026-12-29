import Foundation
import VitalsCore

@MainActor
final class AppModel: ObservableObject {
    @Published var authorizationRequested: Bool
    @Published var healthAvailable = false
    @Published var statuses: [TypeSyncReport] = []
    @Published var isSyncing = false
    @Published var syncProgress: SyncProgress?
    @Published var events: [UserEvent] = []
    @Published var rawSessions: [RawSensorSessionRecord] = []
    @Published var exportURL: URL?
    @Published var isExporting = false
    @Published var banner: String?
    @Published var loadError: String?

    private let database: VitalsDatabase?
    private let coordinator: IngestCoordinator?
    private let health: HealthKitIngestSource?
    private let receiver = PhoneEventReceiver()
    private let defaultsKey = "didRequestHealthAuthorization"
    private var lastProgressPublish = Date.distantPast

    init() {
        authorizationRequested = UserDefaults.standard.bool(forKey: "didRequestHealthAuthorization")
        do {
            let opened = try VitalsDatabase.openApplicationSupport()
            let source = HealthKitIngestSource()
            let coordinator = IngestCoordinator(database: opened, source: source, onProgress: { progress in
                await AppModel.deliver(progress)
            })
            database = opened
            health = source
            self.coordinator = coordinator
            healthAvailable = source.healthDataAvailable
            source.startBackgroundDelivery(coordinator: coordinator)
        } catch {
            database = nil
            health = nil
            coordinator = nil
            loadError = error.localizedDescription
        }
        receiver.onPayload = { [weak self] data in
            Task { @MainActor in
                self?.receiveWatchPayload(data)
            }
        }
        receiver.onRawFile = { [weak self] data, metadata in
            Task { @MainActor in
                self?.receiveRawFile(data, metadata: metadata)
            }
        }
        receiver.start()
    }

    func onLaunch() async {
        reloadEvents()
        reloadRawSessions()
        reloadStatus()
        await syncIfAuthorized()
    }

    func requestHealthAccess() async {
        guard let health else {
            banner = loadError ?? "The local database is not open."
            return
        }
        do {
            try await health.requestAuthorization(shareWorkouts: false)
            markAuthorizationRequested()
            await syncIfAuthorized()
        } catch {
            banner = error.localizedDescription
        }
    }

    func continueWithoutHealth() {
        markAuthorizationRequested()
    }

    func syncIfAuthorized() async {
        guard authorizationRequested, healthAvailable else { return }
        await syncNow()
    }

    func syncNow() async {
        guard let coordinator else {
            banner = loadError ?? "The local database is not open."
            return
        }
        guard !isSyncing else { return }
        isSyncing = true
        syncProgress = nil
        lastProgressPublish = .distantPast
        AppModel.active = self
        defer {
            isSyncing = false
            syncProgress = nil
            if AppModel.active === self { AppModel.active = nil }
        }
        statuses = await coordinator.sync(types: VitalCatalog.all)
    }

    func save(event: UserEvent) {
        guard let database else { return }
        do {
            _ = try database.save(event: event)
            reloadEvents()
        } catch {
            banner = error.localizedDescription
        }
    }

    func delete(event: UserEvent) {
        guard let database, let rowID = event.rowID else { return }
        do {
            try database.deleteEvent(rowID: rowID)
            reloadEvents()
        } catch {
            banner = error.localizedDescription
        }
    }

    func export(
        types: [String],
        start: Date,
        end: Date,
        includeEvents: Bool,
        includeDailyFeatures: Bool,
        includeRawWaveforms: Bool
    ) {
        guard let database else { return }
        isExporting = true
        exportURL = nil
        defer { isExporting = false }
        do {
            let result = try Exporter(database: database).export(
                ExportRequest(
                    typeIdentifiers: types,
                    start: start,
                    end: end,
                    includeEvents: includeEvents,
                    includeDailyFeatures: includeDailyFeatures,
                    includeRawWaveforms: includeRawWaveforms
                ),
                into: FileManager.default.temporaryDirectory
            )
            exportURL = result.zipURL
        } catch {
            banner = error.localizedDescription
        }
    }

    private func receiveWatchPayload(_ data: Data) {
        guard let database else { return }
        do {
            let envelope = try WatchEventCoding.decode(data)
            let event = try envelope.makeEvent(receivedAt: Date())
            _ = try database.save(event: event)
            reloadEvents()
        } catch {
            banner = error.localizedDescription
        }
    }

    private func receiveRawFile(_ data: Data, metadata: [String: Any]) {
        guard let database else { return }
        do {
            try RawSensorIngest.ingestFile(data: data, metadata: metadata, into: database, ingestedAt: Date())
            reloadRawSessions()
        } catch {
            banner = error.localizedDescription
        }
    }

    private func markAuthorizationRequested() {
        authorizationRequested = true
        UserDefaults.standard.set(true, forKey: defaultsKey)
    }

    private func reloadEvents() {
        events = (try? database?.events()) ?? []
    }

    func reloadRawSessions() {
        rawSessions = (try? database?.rawSensorSessions()) ?? []
    }

    /// Weak handle so the coordinator's progress callback can reach the model without capturing it in init.
    private static weak var active: AppModel?

    private static func deliver(_ progress: SyncProgress) async {
        await MainActor.run {
            active?.applyProgress(progress)
        }
    }

    /// Publishes progress at most about once per second and refreshes the per-type counts.
    private func applyProgress(_ progress: SyncProgress) {
        guard isSyncing else { return }
        let now = Date()
        let typeChanged = syncProgress?.typeIdentifier != progress.typeIdentifier
        guard typeChanged || now.timeIntervalSince(lastProgressPublish) >= 1 else { return }
        lastProgressPublish = now
        syncProgress = progress
        reloadStatus()
    }

    var syncProgressTitle: String {
        guard let progress = syncProgress else { return "Syncing Health data…" }
        let name = VitalCatalog.descriptor(for: progress.typeIdentifier)?.displayName ?? progress.typeIdentifier
        return "Syncing \(name)… \(progress.rowsStoredSoFar) new rows"
    }

    var syncProgressDetail: String? {
        guard let progress = syncProgress else { return nil }
        return "Type \(progress.typeIndex) of \(progress.typeCount)"
    }

    private func reloadStatus() {
        guard let database else { return }
        statuses = (try? database.reports(for: VitalCatalog.all)) ?? []
    }
}
