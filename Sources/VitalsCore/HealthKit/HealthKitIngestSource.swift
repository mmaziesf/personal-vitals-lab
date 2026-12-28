import Foundation

#if canImport(HealthKit)
import HealthKit

/// Reads HealthKit with one anchored query per type. Anchors are archived `HKQueryAnchor` blobs.
///
/// Heartbeat series and ECGs are expanded in the same page, before the anchor is returned,
/// so a failure while reading beats or voltages does not skip those samples.
public final class HealthKitIngestSource: HealthIngestSource, @unchecked Sendable {
    private let store: HKHealthStore
    public let quantityLimit: Int
    public let seriesLimit: Int

    public init(
        store: HKHealthStore = HKHealthStore(),
        quantityLimit: Int = 2_000,
        seriesLimit: Int = 40
    ) {
        self.store = store
        self.quantityLimit = max(1, quantityLimit)
        self.seriesLimit = max(1, seriesLimit)
    }

    public var healthDataAvailable: Bool {
        HKHealthStore.isHealthDataAvailable()
    }

    /// Phone archive: read every catalog type. Share workouts only when `shareWorkouts` is true.
    public func requestAuthorization(shareWorkouts: Bool) async throws {
        guard healthDataAvailable else { throw VitalsError.healthDataUnavailable }
        let read = Set(VitalCatalog.all.compactMap { HealthKitTypeMap.sampleType(for: $0.identifier) })
        var share = Set<HKSampleType>()
        if shareWorkouts {
            share.insert(HKWorkoutType.workoutType())
        }
        try await store.requestAuthorization(toShare: share, read: read)
    }

    /// Watch shell: permission to save a workout and to read heart rate for the on-screen BPM.
    public func requestWatchWorkoutAuthorization() async throws {
        guard healthDataAvailable else { throw VitalsError.healthDataUnavailable }
        let share: Set<HKSampleType> = [HKWorkoutType.workoutType()]
        var read = Set<HKObjectType>([HKWorkoutType.workoutType()])
        let liveIdentifiers: [HKQuantityTypeIdentifier] = [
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
        for identifier in liveIdentifiers {
            if let type = HKQuantityType.quantityType(forIdentifier: identifier) {
                read.insert(type)
            }
        }
        try await store.requestAuthorization(toShare: share, read: read)
    }

    /// No-op unless Info.plist `VitalsEnableHealthKitBackgroundDelivery` is true.
    public func startBackgroundDelivery(coordinator: IngestCoordinator) {
        HealthKitBackgroundDelivery.shared.startIfConfigured(store: store, coordinator: coordinator)
    }

    public func fetchNext(typeIdentifier: String, anchor: Data?) async throws -> IngestBatch {
        guard let sampleType = HealthKitTypeMap.sampleType(for: typeIdentifier) else {
            throw VitalsError.unknownVitalType(typeIdentifier)
        }
        let decoded = try HealthKitAnchors.decode(anchor)
        let limit = HealthKitTypeMap.isExpandedSeries(typeIdentifier) ? seriesLimit : quantityLimit
        let page = try await AnchoredPage.fetch(store: store, type: sampleType, anchor: decoded, limit: limit)
        var batch = IngestBatch(
            deletedUUIDs: page.deleted.map { $0.uuid.uuidString },
            newAnchor: try HealthKitAnchors.encode(page.anchor),
            exhausted: page.samples.count < limit
        )
        if typeIdentifier == VitalCatalog.heartbeatSeriesIdentifier {
            for case let series as HKHeartbeatSeriesSample in page.samples {
                let beats = try await HeartbeatBeats.fetch(store: store, series: series)
                batch.heartbeatSeries.append(HealthKitMapping.heartbeatSeries(series, beats: beats))
            }
        } else if typeIdentifier == VitalCatalog.electrocardiogramIdentifier {
            for case let ecg as HKElectrocardiogram in page.samples {
                let voltages = try await ECGVoltages.fetch(store: store, electrocardiogram: ecg)
                batch.electrocardiograms.append(HealthKitMapping.electrocardiogram(ecg, voltages: voltages))
            }
        } else {
            let descriptor = VitalCatalog.descriptor(for: typeIdentifier)
            batch.samples = page.samples.compactMap { HealthKitMapping.sample($0, descriptor: descriptor) }
        }
        return batch
    }
}

enum HealthKitTypeMap {
    static func isExpandedSeries(_ identifier: String) -> Bool {
        identifier == VitalCatalog.heartbeatSeriesIdentifier
            || identifier == VitalCatalog.electrocardiogramIdentifier
    }

    static func sampleType(for identifier: String) -> HKSampleType? {
        switch identifier {
        case VitalCatalog.heartbeatSeriesIdentifier:
            return HKSeriesType.heartbeat()
        case VitalCatalog.electrocardiogramIdentifier:
            return HKElectrocardiogramType.electrocardiogramType()
        case VitalCatalog.workoutIdentifier:
            return HKWorkoutType.workoutType()
        default:
            if let quantity = HKQuantityType.quantityType(forIdentifier: HKQuantityTypeIdentifier(rawValue: identifier)) {
                return quantity
            }
            return HKCategoryType.categoryType(forIdentifier: HKCategoryTypeIdentifier(rawValue: identifier))
        }
    }
}

enum HealthKitUnits {
    static func unit(for descriptor: VitalTypeDescriptor) -> HKUnit? {
        switch descriptor.unit {
        case "count/min":
            return HKUnit.count().unitDivided(by: .minute())
        case "ms":
            return HKUnit.secondUnit(with: .milli)
        case "%":
            return .percent()
        case "degC":
            return .degreeCelsius()
        case "mL/(kg*min)":
            return HKUnit(from: "ml/(kg*min)")
        case "m/s":
            return HKUnit.meter().unitDivided(by: .second())
        case "m":
            return .meter()
        case "count":
            return .count()
        case "kcal":
            return .kilocalorie()
        case "min":
            return .minute()
        case "dBASPL":
            return HKUnit(from: "dBASPL")
        case "mmHg":
            return .millimeterOfMercury()
        case "kcal/(kg*hr)":
            return HKUnit.kilocalorie()
                .unitDivided(by: .hour())
                .unitDivided(by: HKUnit.gramUnit(with: .kilo))
        default:
            return nil
        }
    }
}

enum HealthKitAnchors {
    static func decode(_ data: Data?) throws -> HKQueryAnchor? {
        guard let data else { return nil }
        return try NSKeyedUnarchiver.unarchivedObject(ofClass: HKQueryAnchor.self, from: data)
    }

    static func encode(_ anchor: HKQueryAnchor?) throws -> Data? {
        guard let anchor else { return nil }
        return try NSKeyedArchiver.archivedData(withRootObject: anchor, requiringSecureCoding: true)
    }
}

struct AnchoredPage {
    var samples: [HKSample]
    var deleted: [HKDeletedObject]
    var anchor: HKQueryAnchor?

    static func fetch(store: HKHealthStore, type: HKSampleType, anchor: HKQueryAnchor?, limit: Int) async throws -> AnchoredPage {
        try await withCheckedThrowingContinuation { continuation in
            let gate = ResumeOnce()
            let query = HKAnchoredObjectQuery(
                type: type,
                predicate: nil,
                anchor: anchor,
                limit: limit
            ) { _, samples, deleted, newAnchor, error in
                gate.resume {
                    if let error {
                        continuation.resume(throwing: error)
                    } else {
                        continuation.resume(
                            returning: AnchoredPage(
                                samples: samples ?? [],
                                deleted: deleted ?? [],
                                anchor: newAnchor
                            )
                        )
                    }
                }
            }
            store.execute(query)
        }
    }
}

enum HeartbeatBeats {
    static func fetch(store: HKHealthStore, series: HKHeartbeatSeriesSample) async throws -> [HeartbeatBeatDraft] {
        try await withCheckedThrowingContinuation { continuation in
            let box = BeatBox()
            let query = HKHeartbeatSeriesQuery(heartbeatSeries: series) { _, time, precededByGap, done, error in
                if let error {
                    if box.finish() != nil {
                        continuation.resume(throwing: error)
                    }
                    return
                }
                if done {
                    if let beats = box.finish() {
                        continuation.resume(returning: HeartbeatRhythm.withRRIntervals(beats))
                    }
                    return
                }
                box.append(time: time, precededByGap: precededByGap)
            }
            store.execute(query)
        }
    }
}

enum ECGVoltages {
    static func fetch(store: HKHealthStore, electrocardiogram: HKElectrocardiogram) async throws -> [ECGVoltageDraft] {
        try await withCheckedThrowingContinuation { continuation in
            let box = VoltageBox()
            // The HealthKit callback is (query, measurement, done, error). `done` ends the series.
            let handler: (HKElectrocardiogramQuery, HKElectrocardiogram.VoltageMeasurement?, Bool, Error?) -> Void = { _, measurement, done, error in
                if let error {
                    if box.finish() != nil {
                        continuation.resume(throwing: error)
                    }
                    return
                }
                if let measurement, let quantity = measurement.quantity(for: .appleWatchSimilarToLeadI) {
                    let volts = quantity.doubleValue(for: HKUnit.volt())
                    box.append(ECGVoltageDraft(timeSinceStart: measurement.timeSinceSampleStart, voltage: volts))
                }
                if done, let voltages = box.finish() {
                    continuation.resume(returning: voltages)
                }
            }
            let query = HKElectrocardiogramQuery(electrocardiogram: electrocardiogram, dataHandler: handler)
            store.execute(query)
        }
    }
}

enum HealthKitMapping {
    static func sample(_ sample: HKSample, descriptor: VitalTypeDescriptor?) -> SampleDraft? {
        if let quantity = sample as? HKQuantitySample {
            return quantitySample(quantity, descriptor: descriptor)
        }
        if let category = sample as? HKCategorySample {
            return categorySample(category)
        }
        if let workout = sample as? HKWorkout {
            return workoutSample(workout)
        }
        return nil
    }

    static func heartbeatSeries(_ series: HKHeartbeatSeriesSample, beats: [HeartbeatBeatDraft]) -> HeartbeatSeriesDraft {
        let device = series.device
        return HeartbeatSeriesDraft(
            hkUUID: series.uuid.uuidString,
            start: series.startDate,
            end: series.endDate,
            sourceName: series.sourceRevision.source.name,
            sourceBundleID: series.sourceRevision.source.bundleIdentifier,
            deviceName: device?.name,
            deviceManufacturer: device?.manufacturer,
            deviceModel: device?.model,
            deviceHardwareVersion: device?.hardwareVersion,
            deviceSoftwareVersion: device?.softwareVersion,
            metadataJSON: HealthKitMetadata.json(from: series),
            beats: beats
        )
    }

    static func electrocardiogram(_ ecg: HKElectrocardiogram, voltages: [ECGVoltageDraft]) -> ElectrocardiogramDraft {
        let device = ecg.device
        let heartRate = ecg.averageHeartRate?.doubleValue(for: HKUnit.count().unitDivided(by: .minute()))
        let frequency = ecg.samplingFrequency?.doubleValue(for: HKUnit.hertz())
        return ElectrocardiogramDraft(
            hkUUID: ecg.uuid.uuidString,
            start: ecg.startDate,
            end: ecg.endDate,
            classification: CategoryValues.electrocardiogramClassification(ecg.classification.rawValue),
            averageHeartRate: heartRate,
            samplingFrequency: frequency,
            symptomsStatus: CategoryValues.electrocardiogramSymptoms(ecg.symptomsStatus.rawValue),
            sourceName: ecg.sourceRevision.source.name,
            sourceBundleID: ecg.sourceRevision.source.bundleIdentifier,
            deviceName: device?.name,
            deviceManufacturer: device?.manufacturer,
            deviceModel: device?.model,
            deviceHardwareVersion: device?.hardwareVersion,
            deviceSoftwareVersion: device?.softwareVersion,
            metadataJSON: HealthKitMetadata.json(from: ecg),
            voltages: voltages
        )
    }

    private static func quantitySample(_ sample: HKQuantitySample, descriptor: VitalTypeDescriptor?) -> SampleDraft {
        let resolved = descriptor ?? VitalCatalog.descriptor(for: sample.quantityType.identifier)
        let unit = resolved.flatMap { HealthKitUnits.unit(for: $0) }
        let stored: Double?
        if let unit, let resolved {
            let raw = sample.quantity.doubleValue(for: unit)
            stored = QuantityScaling.storedValue(
                healthKitValue: raw,
                percentFraction: resolved.healthKitPercentFraction
            )
        } else {
            stored = nil
        }
        return make(
            sample,
            typeIdentifier: sample.quantityType.identifier,
            value: stored,
            valueText: nil,
            unit: resolved?.unit,
            metadata: HealthKitMetadata.json(from: sample)
        )
    }

    private static func categorySample(_ sample: HKCategorySample) -> SampleDraft {
        let raw = sample.value
        return make(
            sample,
            typeIdentifier: sample.categoryType.identifier,
            value: Double(raw),
            valueText: CategoryValues.describe(typeIdentifier: sample.categoryType.identifier, rawValue: raw),
            unit: nil,
            metadata: HealthKitMetadata.json(from: sample)
        )
    }

    private static func workoutSample(_ workout: HKWorkout) -> SampleDraft {
        var extra: [String: JSONValue] = [
            "workoutActivityTypeRaw": .int(Int(workout.workoutActivityType.rawValue)),
            "workoutActivityType": .string(activityName(workout.workoutActivityType)),
        ]
        if let energy = sum(workout, .activeEnergyBurned, unit: .kilocalorie()) {
            extra["totalEnergyKcal"] = .double(energy)
        }
        let distance = sum(workout, .distanceWalkingRunning, unit: .meter())
            ?? sum(workout, .distanceCycling, unit: .meter())
            ?? sum(workout, .distanceSwimming, unit: .meter())
        if let distance {
            extra["totalDistanceMeters"] = .double(distance)
        }
        return make(
            workout,
            typeIdentifier: VitalCatalog.workoutIdentifier,
            value: workout.duration,
            valueText: activityName(workout.workoutActivityType),
            unit: "s",
            metadata: HealthKitMetadata.json(from: workout, extra: extra)
        )
    }

    private static func make(
        _ sample: HKSample,
        typeIdentifier: String,
        value: Double?,
        valueText: String?,
        unit: String?,
        metadata: String?
    ) -> SampleDraft {
        let device = sample.device
        return SampleDraft(
            hkUUID: sample.uuid.uuidString,
            typeIdentifier: typeIdentifier,
            start: sample.startDate,
            end: sample.endDate,
            value: value,
            valueText: valueText,
            unit: unit,
            sourceName: sample.sourceRevision.source.name,
            sourceBundleID: sample.sourceRevision.source.bundleIdentifier,
            deviceName: device?.name,
            deviceManufacturer: device?.manufacturer,
            deviceModel: device?.model,
            deviceHardwareVersion: device?.hardwareVersion,
            deviceSoftwareVersion: device?.softwareVersion,
            metadataJSON: metadata
        )
    }

    private static func sum(_ workout: HKWorkout, _ identifier: HKQuantityTypeIdentifier, unit: HKUnit) -> Double? {
        guard let type = HKQuantityType.quantityType(forIdentifier: identifier) else { return nil }
        return workout.statistics(for: type)?.sumQuantity()?.doubleValue(for: unit)
    }

    static func activityName(_ type: HKWorkoutActivityType) -> String {
        switch type {
        case .walking: return "walking"
        case .running: return "running"
        case .cycling: return "cycling"
        case .hiking: return "hiking"
        case .swimming: return "swimming"
        case .yoga: return "yoga"
        case .traditionalStrengthTraining: return "traditionalStrengthTraining"
        case .functionalStrengthTraining: return "functionalStrengthTraining"
        case .highIntensityIntervalTraining: return "highIntensityIntervalTraining"
        case .elliptical: return "elliptical"
        case .rowing: return "rowing"
        case .stairClimbing: return "stairClimbing"
        case .mixedCardio: return "mixedCardio"
        case .dance: return "dance"
        case .tennis: return "tennis"
        case .soccer: return "soccer"
        case .basketball: return "basketball"
        case .other: return "other"
        default: return "activity(\(type.rawValue))"
        }
    }
}

enum HealthKitMetadata {
    static func json(from sample: HKSample, extra: [String: JSONValue] = [:]) -> String? {
        var pairs = extra
        let version = sample.sourceRevision.operatingSystemVersion
        pairs["hkSourceOSVersion"] = .string("\(version.majorVersion).\(version.minorVersion).\(version.patchVersion)")
        if let productType = sample.sourceRevision.productType {
            pairs["hkSourceProductType"] = .string(productType)
        }
        if let device = sample.device {
            if let local = device.localIdentifier {
                pairs["hkDeviceLocalIdentifier"] = .string(local)
            }
            if let udi = device.udiDeviceIdentifier {
                pairs["hkDeviceUDI"] = .string(udi)
            }
        }
        if let metadata = sample.metadata {
            for (key, value) in metadata {
                if let converted = convert(value) {
                    pairs[key] = converted
                }
            }
        }
        return try? MetadataJSON.string(from: pairs)
    }

    private static func convert(_ value: Any) -> JSONValue? {
        switch value {
        case let text as String:
            return .string(text)
        case let date as Date:
            return .string(ISO8601Time.string(from: date))
        case let number as NSNumber:
            if CFGetTypeID(number) == CFBooleanGetTypeID() {
                return .bool(number.boolValue)
            }
            return .double(number.doubleValue)
        default:
            return .string(String(describing: value))
        }
    }
}

final class ResumeOnce: @unchecked Sendable {
    private let lock = NSLock()
    private var didResume = false

    func resume(_ body: () -> Void) {
        lock.lock()
        let shouldRun = !didResume
        if shouldRun {
            didResume = true
        }
        lock.unlock()
        if shouldRun {
            body()
        }
    }
}

final class BeatBox: @unchecked Sendable {
    private let lock = NSLock()
    private var beats: [HeartbeatBeatDraft] = []
    private var finished = false

    func append(time: TimeInterval, precededByGap: Bool) {
        lock.lock()
        beats.append(HeartbeatBeatDraft(timeSinceStart: time, precededByGap: precededByGap))
        lock.unlock()
    }

    func finish() -> [HeartbeatBeatDraft]? {
        lock.lock()
        defer { lock.unlock() }
        if finished { return nil }
        finished = true
        return beats
    }
}

final class VoltageBox: @unchecked Sendable {
    private let lock = NSLock()
    private var voltages: [ECGVoltageDraft] = []
    private var finished = false

    func append(_ voltage: ECGVoltageDraft) {
        lock.lock()
        voltages.append(voltage)
        lock.unlock()
    }

    func finish() -> [ECGVoltageDraft]? {
        lock.lock()
        defer { lock.unlock() }
        if finished { return nil }
        finished = true
        return voltages
    }
}
#endif
