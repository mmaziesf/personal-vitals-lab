import Foundation
import HealthKit
import VitalsCore

/// Starts an `HKWorkoutSession` so the watch records heart rate more often
/// and so `CMBatchedSensorManager` can deliver high-rate IMU batches.
@MainActor
final class WorkoutController: NSObject, ObservableObject {
    @Published var isRunning = false
    @Published var heartRateBPM: Double?
    @Published var message: String?
    @Published var activity: WorkoutActivityChoice = .running

    private let store = HKHealthStore()
    private let health: HealthKitIngestSource
    private var session: HKWorkoutSession?
    private var builder: HKLiveWorkoutBuilder?
    weak var recorder: RawSensorRecorder?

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
            configuration.activityType = activity.healthKitType
            configuration.locationType = activity.locationType
            let session = try HKWorkoutSession(healthStore: store, configuration: configuration)
            let builder = session.associatedWorkoutBuilder()
            builder.delegate = self
            let dataSource = HKLiveWorkoutDataSource(healthStore: store, workoutConfiguration: configuration)
            for identifier in Self.extraLiveTypes {
                if let type = HKQuantityType.quantityType(forIdentifier: identifier) {
                    dataSource.enableCollection(for: type, predicate: nil)
                }
            }
            builder.dataSource = dataSource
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

    private static let extraLiveTypes: [HKQuantityTypeIdentifier] = [
        .heartRate,
        .activeEnergyBurned,
        .basalEnergyBurned,
        .distanceWalkingRunning,
        .runningSpeed,
        .runningPower,
        .runningStrideLength,
        .runningGroundContactTime,
        .runningVerticalOscillation,
        .walkingSpeed,
        .walkingStepLength,
        .cyclingCadence,
        .cyclingPower,
        .cyclingSpeed,
    ]
}

enum WorkoutActivityChoice: String, CaseIterable, Identifiable {
    case other
    case walking
    case running
    case cycling

    var id: String { rawValue }

    var healthKitType: HKWorkoutActivityType {
        switch self {
        case .other: return .other
        case .walking: return .walking
        case .running: return .running
        case .cycling: return .cycling
        }
    }

    var locationType: HKWorkoutSessionLocationType {
        switch self {
        case .other: return .indoor
        case .walking, .running, .cycling: return .outdoor
        }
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
        var readings: [(RawSensorChannel, Double, Date)] = []
        for type in collectedTypes {
            guard let quantityType = type as? HKQuantityType,
                  let mapped = Self.map(quantityType.identifier),
                  let quantity = Self.quantity(from: workoutBuilder.statistics(for: quantityType), style: mapped.style)
            else { continue }
            readings.append((mapped.channel, quantity.doubleValue(for: mapped.unit), Date()))
        }
        Task { @MainActor in
            if let heart = readings.first(where: { $0.0 == .heartRate }) {
                self.heartRateBPM = heart.1
            }
            for reading in readings {
                self.recorder?.recordWorkoutQuantity(channel: reading.0, value: reading.1, at: reading.2)
            }
        }
    }

    private enum StatStyle {
        case recent
        case sum
    }

    private struct MappedType {
        var channel: RawSensorChannel
        var unit: HKUnit
        var style: StatStyle
    }

    nonisolated private static func map(_ identifier: String) -> MappedType? {
        switch identifier {
        case HKQuantityTypeIdentifier.heartRate.rawValue:
            return MappedType(channel: .heartRate, unit: HKUnit.count().unitDivided(by: .minute()), style: .recent)
        case HKQuantityTypeIdentifier.activeEnergyBurned.rawValue:
            return MappedType(channel: .activeEnergy, unit: .kilocalorie(), style: .sum)
        case HKQuantityTypeIdentifier.basalEnergyBurned.rawValue:
            return MappedType(channel: .basalEnergy, unit: .kilocalorie(), style: .sum)
        case HKQuantityTypeIdentifier.distanceWalkingRunning.rawValue:
            return MappedType(channel: .distanceWalkingRunning, unit: .meter(), style: .sum)
        case HKQuantityTypeIdentifier.runningSpeed.rawValue:
            return MappedType(channel: .runningSpeed, unit: HKUnit.meter().unitDivided(by: .second()), style: .recent)
        case HKQuantityTypeIdentifier.runningPower.rawValue:
            return MappedType(channel: .runningPower, unit: .watt(), style: .recent)
        case HKQuantityTypeIdentifier.runningStrideLength.rawValue:
            return MappedType(channel: .runningStrideLength, unit: .meter(), style: .recent)
        case HKQuantityTypeIdentifier.runningGroundContactTime.rawValue:
            return MappedType(channel: .runningGroundContactTime, unit: .second(), style: .recent)
        case HKQuantityTypeIdentifier.runningVerticalOscillation.rawValue:
            return MappedType(channel: .runningVerticalOscillation, unit: .meterUnit(with: .centi), style: .recent)
        case HKQuantityTypeIdentifier.walkingSpeed.rawValue:
            return MappedType(channel: .walkingSpeed, unit: HKUnit.meter().unitDivided(by: .second()), style: .recent)
        case HKQuantityTypeIdentifier.walkingStepLength.rawValue:
            return MappedType(channel: .walkingStepLength, unit: .meter(), style: .recent)
        case HKQuantityTypeIdentifier.cyclingCadence.rawValue:
            return MappedType(channel: .cyclingCadence, unit: HKUnit.count().unitDivided(by: .minute()), style: .recent)
        case HKQuantityTypeIdentifier.cyclingPower.rawValue:
            return MappedType(channel: .cyclingPower, unit: .watt(), style: .recent)
        case HKQuantityTypeIdentifier.cyclingSpeed.rawValue:
            return MappedType(channel: .cyclingSpeed, unit: HKUnit.meter().unitDivided(by: .second()), style: .recent)
        default:
            return nil
        }
    }

    nonisolated private static func quantity(from statistics: HKStatistics?, style: StatStyle) -> HKQuantity? {
        switch style {
        case .recent:
            return statistics?.mostRecentQuantity()
        case .sum:
            return statistics?.sumQuantity()
        }
    }
}
