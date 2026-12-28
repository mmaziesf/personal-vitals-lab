import Foundation

public enum VitalKind: String, Codable, Sendable, Equatable {
    case quantity
    case category
    case heartbeatSeries
    case electrocardiogram
    case workout
}

public struct VitalTypeDescriptor: Sendable, Equatable, Identifiable {
    public var identifier: String
    public var displayName: String
    public var kind: VitalKind
    /// Unit written next to numeric samples. Nil for categories and waveform series.
    public var unit: String?
    /// HealthKit reports these as a 0...1 fraction. Storage and CSV use 0...100.
    public var healthKitPercentFraction: Bool

    public var id: String { identifier }

    public init(
        identifier: String,
        displayName: String,
        kind: VitalKind,
        unit: String?,
        healthKitPercentFraction: Bool = false
    ) {
        self.identifier = identifier
        self.displayName = displayName
        self.kind = kind
        self.unit = unit
        self.healthKitPercentFraction = healthKitPercentFraction
    }
}

public struct SampleDraft: Sendable, Equatable {
    public var hkUUID: String
    public var typeIdentifier: String
    public var start: Date
    public var end: Date
    public var value: Double?
    public var valueText: String?
    public var unit: String?
    public var sourceName: String?
    public var sourceBundleID: String?
    public var deviceName: String?
    public var deviceManufacturer: String?
    public var deviceModel: String?
    public var deviceHardwareVersion: String?
    public var deviceSoftwareVersion: String?
    public var metadataJSON: String?

    public init(
        hkUUID: String,
        typeIdentifier: String,
        start: Date,
        end: Date,
        value: Double? = nil,
        valueText: String? = nil,
        unit: String? = nil,
        sourceName: String? = nil,
        sourceBundleID: String? = nil,
        deviceName: String? = nil,
        deviceManufacturer: String? = nil,
        deviceModel: String? = nil,
        deviceHardwareVersion: String? = nil,
        deviceSoftwareVersion: String? = nil,
        metadataJSON: String? = nil
    ) {
        self.hkUUID = hkUUID
        self.typeIdentifier = typeIdentifier
        self.start = start
        self.end = end
        self.value = value
        self.valueText = valueText
        self.unit = unit
        self.sourceName = sourceName
        self.sourceBundleID = sourceBundleID
        self.deviceName = deviceName
        self.deviceManufacturer = deviceManufacturer
        self.deviceModel = deviceModel
        self.deviceHardwareVersion = deviceHardwareVersion
        self.deviceSoftwareVersion = deviceSoftwareVersion
        self.metadataJSON = metadataJSON
    }
}

public struct HeartbeatBeatDraft: Sendable, Equatable {
    public var timeSinceStart: Double
    /// True when HealthKit did not record the beats immediately before this one.
    public var precededByGap: Bool
    /// Seconds since the previous beat. Nil for the first beat and for a beat that follows a gap.
    public var rrInterval: Double?

    public init(timeSinceStart: Double, precededByGap: Bool, rrInterval: Double? = nil) {
        self.timeSinceStart = timeSinceStart
        self.precededByGap = precededByGap
        self.rrInterval = rrInterval
    }
}

public struct HeartbeatSeriesDraft: Sendable, Equatable {
    public var hkUUID: String
    public var start: Date
    public var end: Date
    public var sourceName: String?
    public var sourceBundleID: String?
    public var deviceName: String?
    public var deviceManufacturer: String?
    public var deviceModel: String?
    public var deviceHardwareVersion: String?
    public var deviceSoftwareVersion: String?
    public var metadataJSON: String?
    public var beats: [HeartbeatBeatDraft]

    public init(
        hkUUID: String,
        start: Date,
        end: Date,
        sourceName: String? = nil,
        sourceBundleID: String? = nil,
        deviceName: String? = nil,
        deviceManufacturer: String? = nil,
        deviceModel: String? = nil,
        deviceHardwareVersion: String? = nil,
        deviceSoftwareVersion: String? = nil,
        metadataJSON: String? = nil,
        beats: [HeartbeatBeatDraft]
    ) {
        self.hkUUID = hkUUID
        self.start = start
        self.end = end
        self.sourceName = sourceName
        self.sourceBundleID = sourceBundleID
        self.deviceName = deviceName
        self.deviceManufacturer = deviceManufacturer
        self.deviceModel = deviceModel
        self.deviceHardwareVersion = deviceHardwareVersion
        self.deviceSoftwareVersion = deviceSoftwareVersion
        self.metadataJSON = metadataJSON
        self.beats = beats
    }
}

public struct ECGVoltageDraft: Sendable, Equatable {
    public var timeSinceStart: Double
    /// Volts.
    public var voltage: Double

    public init(timeSinceStart: Double, voltage: Double) {
        self.timeSinceStart = timeSinceStart
        self.voltage = voltage
    }
}

public struct ElectrocardiogramDraft: Sendable, Equatable {
    public var hkUUID: String
    public var start: Date
    public var end: Date
    public var classification: String
    /// Counts per minute.
    public var averageHeartRate: Double?
    /// Hertz.
    public var samplingFrequency: Double?
    public var symptomsStatus: String?
    public var sourceName: String?
    public var sourceBundleID: String?
    public var deviceName: String?
    public var deviceManufacturer: String?
    public var deviceModel: String?
    public var deviceHardwareVersion: String?
    public var deviceSoftwareVersion: String?
    public var metadataJSON: String?
    public var voltages: [ECGVoltageDraft]

    public init(
        hkUUID: String,
        start: Date,
        end: Date,
        classification: String,
        averageHeartRate: Double? = nil,
        samplingFrequency: Double? = nil,
        symptomsStatus: String? = nil,
        sourceName: String? = nil,
        sourceBundleID: String? = nil,
        deviceName: String? = nil,
        deviceManufacturer: String? = nil,
        deviceModel: String? = nil,
        deviceHardwareVersion: String? = nil,
        deviceSoftwareVersion: String? = nil,
        metadataJSON: String? = nil,
        voltages: [ECGVoltageDraft]
    ) {
        self.hkUUID = hkUUID
        self.start = start
        self.end = end
        self.classification = classification
        self.averageHeartRate = averageHeartRate
        self.samplingFrequency = samplingFrequency
        self.symptomsStatus = symptomsStatus
        self.sourceName = sourceName
        self.sourceBundleID = sourceBundleID
        self.deviceName = deviceName
        self.deviceManufacturer = deviceManufacturer
        self.deviceModel = deviceModel
        self.deviceHardwareVersion = deviceHardwareVersion
        self.deviceSoftwareVersion = deviceSoftwareVersion
        self.metadataJSON = metadataJSON
        self.voltages = voltages
    }
}

public enum UserEventKind: String, Codable, CaseIterable, Sendable, Equatable {
    case symptom
    case illness
    case medication
    case lab
    case note
}

public struct UserEvent: Sendable, Equatable, Identifiable {
    public var rowID: Int64?
    public var clientUUID: String
    public var kind: UserEventKind
    public var title: String
    public var notes: String?
    /// Optional 0...10 personal severity. Nil when the event has no severity.
    public var severity: Int?
    public var startedAt: Date
    public var endedAt: Date?
    public var createdAt: Date
    public var updatedAt: Date

    public var id: String { clientUUID }

    public init(
        rowID: Int64? = nil,
        clientUUID: String,
        kind: UserEventKind,
        title: String,
        notes: String? = nil,
        severity: Int? = nil,
        startedAt: Date,
        endedAt: Date? = nil,
        createdAt: Date,
        updatedAt: Date
    ) {
        self.rowID = rowID
        self.clientUUID = clientUUID
        self.kind = kind
        self.title = title
        self.notes = notes
        self.severity = severity
        self.startedAt = startedAt
        self.endedAt = endedAt
        self.createdAt = createdAt
        self.updatedAt = updatedAt
    }
}

public enum UserEventValidation {
    public static func validate(title: String, severity: Int?, startedAt: Date, endedAt: Date?) throws {
        if title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            throw VitalsError.emptyTitle
        }
        if let severity, !(0...10).contains(severity) {
            throw VitalsError.severityOutOfRange
        }
        if let endedAt, endedAt < startedAt {
            throw VitalsError.endBeforeStart
        }
    }
}

/// Payload the watch sends to the phone. The phone inserts it idempotently by `clientUUID`.
public struct WatchEventEnvelope: Codable, Sendable, Equatable {
    public var clientUUID: String
    public var kind: String
    public var title: String
    public var notes: String?
    public var severity: Int?
    public var startedAt: Date
    public var endedAt: Date?

    public init(
        clientUUID: String,
        kind: String,
        title: String,
        notes: String? = nil,
        severity: Int? = nil,
        startedAt: Date,
        endedAt: Date? = nil
    ) {
        self.clientUUID = clientUUID
        self.kind = kind
        self.title = title
        self.notes = notes
        self.severity = severity
        self.startedAt = startedAt
        self.endedAt = endedAt
    }

    public func makeEvent(receivedAt: Date) throws -> UserEvent {
        guard let kind = UserEventKind(rawValue: kind) else {
            throw VitalsError.message("Unknown event kind \(self.kind).")
        }
        try UserEventValidation.validate(
            title: title,
            severity: severity,
            startedAt: startedAt,
            endedAt: endedAt
        )
        return UserEvent(
            clientUUID: clientUUID,
            kind: kind,
            title: title.trimmingCharacters(in: .whitespacesAndNewlines),
            notes: notes,
            severity: severity,
            startedAt: startedAt,
            endedAt: endedAt,
            createdAt: receivedAt,
            updatedAt: receivedAt
        )
    }
}

public enum WatchEventCoding {
    public static let userInfoKey = "eventJSON"

    public static func encode(_ envelope: WatchEventEnvelope) throws -> Data {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        encoder.outputFormatting = [.sortedKeys]
        return try encoder.encode(envelope)
    }

    public static func decode(_ data: Data) throws -> WatchEventEnvelope {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        return try decoder.decode(WatchEventEnvelope.self, from: data)
    }
}

public struct DailyFeature: Sendable, Equatable, Identifiable {
    public var day: String
    public var featureName: String
    public var value: Double?
    public var unit: String?
    public var computedAt: Date

    public var id: String { "\(day)|\(featureName)" }

    public init(day: String, featureName: String, value: Double?, unit: String?, computedAt: Date) {
        self.day = day
        self.featureName = featureName
        self.value = value
        self.unit = unit
        self.computedAt = computedAt
    }
}

public struct IngestBatch: Sendable, Equatable {
    public var samples: [SampleDraft]
    public var deletedUUIDs: [String]
    public var heartbeatSeries: [HeartbeatSeriesDraft]
    public var electrocardiograms: [ElectrocardiogramDraft]
    public var newAnchor: Data?
    /// True when this page is the end of the history for the anchor that was queried.
    public var exhausted: Bool

    public init(
        samples: [SampleDraft] = [],
        deletedUUIDs: [String] = [],
        heartbeatSeries: [HeartbeatSeriesDraft] = [],
        electrocardiograms: [ElectrocardiogramDraft] = [],
        newAnchor: Data? = nil,
        exhausted: Bool
    ) {
        self.samples = samples
        self.deletedUUIDs = deletedUUIDs
        self.heartbeatSeries = heartbeatSeries
        self.electrocardiograms = electrocardiograms
        self.newAnchor = newAnchor
        self.exhausted = exhausted
    }
}

public struct TypeSyncReport: Sendable, Equatable, Identifiable {
    public var typeIdentifier: String
    public var displayName: String
    public var sampleCount: Int
    public var lastSampleStart: Date?
    public var lastSyncAt: Date?
    public var lastError: String?

    public var id: String { typeIdentifier }

    public init(
        typeIdentifier: String,
        displayName: String,
        sampleCount: Int,
        lastSampleStart: Date?,
        lastSyncAt: Date?,
        lastError: String?
    ) {
        self.typeIdentifier = typeIdentifier
        self.displayName = displayName
        self.sampleCount = sampleCount
        self.lastSampleStart = lastSampleStart
        self.lastSyncAt = lastSyncAt
        self.lastError = lastError
    }
}
