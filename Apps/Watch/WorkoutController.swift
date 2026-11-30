import Foundation
import HealthKit
import VitalsCore

/// Starts an `HKWorkoutSession` so the watch records heart rate more often.
/// The saved workout lands in Health, and the iPhone app ingests it on the next sync.
@MainActor
final class WorkoutController: NSObject, ObservableObject {
    @Published var isRunning = false
    @Published var heartRateBPM: Double?
    @Published var message: String?

    private let store = HKHealthStore()
    private let health: HealthKitIngestSource
    private var session: HKWorkoutSession?
    private var builder: HKLiveWorkoutBuilder?

    override init() {
        health = HealthKitIngestSource(store: store)
        super.init()
    }

    func toggle() async {
        if isRunning {
            await stop()
        } else {
            await start()
        }
    }

    func start() async {
        do {
            try await health.requestWatchWorkoutAuthorization()
            let configuration = HKWorkoutConfiguration()
            configuration.activityType = .other
            configuration.locationType = .indoor
            let session = try HKWorkoutSession(healthStore: store, configuration: configuration)
            let builder = session.associatedWorkoutBuilder()
            builder.delegate = self
            builder.dataSource = HKLiveWorkoutDataSource(healthStore: store, workoutConfiguration: configuration)
            session.delegate = self
            let start = Date()
            session.startActivity(with: start)
            try await builder.beginCollection(at: start)
            self.session = session
            self.builder = builder
            isRunning = true
            message = "Recording. Stop to save the workout into Health."
        } catch {
            message = error.localizedDescription
            isRunning = false
        }
    }

    func stop() async {
        guard let session, let builder else { return }
        session.end()
        do {
            try await builder.endCollection(at: Date())
            _ = try await builder.finishWorkout()
            message = "Workout saved. Open the iPhone app to ingest it."
        } catch {
            message = error.localizedDescription
        }
        isRunning = false
        heartRateBPM = nil
        self.session = nil
        self.builder = nil
    }
}

extension WorkoutController: HKWorkoutSessionDelegate {
    nonisolated func workoutSession(
        _ workoutSession: HKWorkoutSession,
        didChangeTo toState: HKWorkoutSessionState,
        from fromState: HKWorkoutSessionState,
        date: Date
    ) {}

    nonisolated func workoutSession(_ workoutSession: HKWorkoutSession, didFailWithError error: Error) {
        let text = error.localizedDescription
        Task { @MainActor in
            self.message = text
            self.isRunning = false
        }
    }
}

extension WorkoutController: HKLiveWorkoutBuilderDelegate {
    nonisolated func workoutBuilderDidCollectEvent(_ workoutBuilder: HKLiveWorkoutBuilder) {}

    nonisolated func workoutBuilder(
        _ workoutBuilder: HKLiveWorkoutBuilder,
        didCollectDataOf collectedTypes: Set<HKSampleType>
    ) {
        guard
            let heartType = HKQuantityType.quantityType(forIdentifier: .heartRate),
            collectedTypes.contains(heartType),
            let quantity = workoutBuilder.statistics(for: heartType)?.mostRecentQuantity()
        else { return }
        let bpm = quantity.doubleValue(for: HKUnit.count().unitDivided(by: .minute()))
        Task { @MainActor in
            self.heartRateBPM = bpm
        }
    }
}
