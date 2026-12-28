import Foundation

/// Channels the watch can record under a standard HealthKit + Core Motion entitlement set.
/// Raw PPG / SpO2 optical waveforms are not in this list; they require SensorKit.
public enum RawSensorChannel: String, Codable, CaseIterable, Sendable, Equatable {
    case accelerometer
    case gyroscope
    case magnetometer
    case deviceMotionUserAcceleration
    case deviceMotionGravity
    case deviceMotionRotationRate
    case deviceMotionAttitude
    case altimeter
    case absoluteAltitude
    case sensorRecorderAccelerometer
    case waterSubmersion
    case heartRate
    case activeEnergy
    case basalEnergy
    case distanceWalkingRunning
    case runningSpeed
    case runningPower
    case runningStrideLength
    case runningGroundContactTime
    case runningVerticalOscillation
    case walkingSpeed
    case walkingStepLength
    case cyclingCadence
    case cyclingPower
    case cyclingSpeed

    public var displayName: String {
        switch self {
        case .accelerometer: return "Accelerometer"
        case .gyroscope: return "Gyroscope"
        case .magnetometer: return "Magnetometer"
        case .deviceMotionUserAcceleration: return "User acceleration"
        case .deviceMotionGravity: return "Gravity"
        case .deviceMotionRotationRate: return "Rotation rate"
        case .deviceMotionAttitude: return "Attitude"
        case .altimeter: return "Barometer / relative altitude"
        case .absoluteAltitude: return "Absolute altitude"
        case .sensorRecorderAccelerometer: return "Background accelerometer"
        case .waterSubmersion: return "Water depth / temperature"
        case .heartRate: return "Live heart rate"
        case .activeEnergy: return "Active energy"
        case .basalEnergy: return "Basal energy"
        case .distanceWalkingRunning: return "Walk/run distance"
        case .runningSpeed: return "Running speed"
        case .runningPower: return "Running power"
        case .runningStrideLength: return "Running stride length"
        case .runningGroundContactTime: return "Ground contact time"
        case .runningVerticalOscillation: return "Vertical oscillation"
        case .walkingSpeed: return "Walking speed"
        case .walkingStepLength: return "Walking step length"
        case .cyclingCadence: return "Cycling cadence"
        case .cyclingPower: return "Cycling power"
        case .cyclingSpeed: return "Cycling speed"
        }
    }

    /// Best-effort nominal rate. Devices report the actual batched frequency at runtime.
    public var nominalSampleRateHz: Double {
        switch self {
        case .accelerometer: return 800
        case .gyroscope, .magnetometer: return 100
        case .deviceMotionUserAcceleration, .deviceMotionGravity, .deviceMotionRotationRate, .deviceMotionAttitude:
            return 200
        case .altimeter, .absoluteAltitude: return 1
        case .sensorRecorderAccelerometer: return 50
        case .waterSubmersion: return 1
        case .heartRate, .activeEnergy, .basalEnergy, .distanceWalkingRunning,
             .runningSpeed, .runningPower, .runningStrideLength, .runningGroundContactTime,
             .runningVerticalOscillation, .walkingSpeed, .walkingStepLength,
             .cyclingCadence, .cyclingPower, .cyclingSpeed:
            return 1
        }
    }

    public var unit: String {
        switch self {
        case .accelerometer, .deviceMotionUserAcceleration, .deviceMotionGravity, .sensorRecorderAccelerometer:
            return "g"
        case .gyroscope, .deviceMotionRotationRate:
            return "rad/s"
        case .magnetometer:
            return "uT"
        case .deviceMotionAttitude:
            return "rad"
        case .altimeter:
            return "kPa,m"
        case .absoluteAltitude:
            return "m"
        case .waterSubmersion:
            return "m,kPa,degC"
        case .heartRate:
            return "count/min"
        case .activeEnergy, .basalEnergy:
            return "kcal"
        case .distanceWalkingRunning, .runningStrideLength, .walkingStepLength:
            return "m"
        case .runningSpeed, .walkingSpeed, .cyclingSpeed:
            return "m/s"
        case .runningPower, .cyclingPower:
            return "W"
        case .runningGroundContactTime:
            return "s"
        case .runningVerticalOscillation:
            return "cm"
        case .cyclingCadence:
            return "count/min"
        }
    }

    public var axes: String {
        switch self {
        case .accelerometer, .gyroscope, .magnetometer, .deviceMotionUserAcceleration,
             .deviceMotionGravity, .deviceMotionRotationRate, .sensorRecorderAccelerometer:
            return "x,y,z"
        case .deviceMotionAttitude:
            return "roll,pitch,yaw"
        case .altimeter:
            return "pressure,relativeAltitude"
        case .absoluteAltitude:
            return "altitude,accuracy,precision"
        case .waterSubmersion:
            return "depth,pressure,temperature,state"
        default:
            return "value"
        }
    }

    public static func known(_ identifier: String) -> Bool {
        RawSensorChannel(rawValue: identifier) != nil
    }
}

public struct RawSensorSample: Codable, Sendable, Equatable {
    public var timestamp: Date
    /// Seconds since the session start.
    public var tSeconds: Double
    public var values: [Double]
    public var valueText: String?

    public init(timestamp: Date, tSeconds: Double, values: [Double], valueText: String? = nil) {
        self.timestamp = timestamp
        self.tSeconds = tSeconds
        self.values = values
        self.valueText = valueText
    }
}

public struct RawSensorChunk: Codable, Sendable, Equatable {
    public var chunkID: String
    public var sessionID: String
    public var channel: String
    public var sequence: Int
    public var nominalSampleRateHz: Double?
    public var unit: String?
    public var axes: String?
    public var samples: [RawSensorSample]

    public init(
        chunkID: String,
        sessionID: String,
        channel: String,
        sequence: Int,
        nominalSampleRateHz: Double?,
        unit: String?,
        axes: String?,
        samples: [RawSensorSample]
    ) {
        self.chunkID = chunkID
        self.sessionID = sessionID
        self.channel = channel
        self.sequence = sequence
        self.nominalSampleRateHz = nominalSampleRateHz
        self.unit = unit
        self.axes = axes
        self.samples = samples
    }
}

public struct RawSensorSessionManifest: Codable, Sendable, Equatable, Identifiable {
    public var sessionID: String
    public var startedAt: Date
    public var endedAt: Date?
    public var deviceName: String?
    public var deviceModel: String?
    public var hardwareVersion: String?
    public var softwareVersion: String?
    public var channels: [String]
    public var activity: String?
    public var imuSource: String?
    public var sampleCount: Int
    public var chunkCount: Int
    public var notes: String?

    public var id: String { sessionID }

    public init(
        sessionID: String,
        startedAt: Date,
        endedAt: Date?,
        deviceName: String?,
        deviceModel: String?,
        hardwareVersion: String?,
        softwareVersion: String?,
        channels: [String],
        activity: String?,
        imuSource: String?,
        sampleCount: Int,
        chunkCount: Int,
        notes: String?
    ) {
        self.sessionID = sessionID
        self.startedAt = startedAt
        self.endedAt = endedAt
        self.deviceName = deviceName
        self.deviceModel = deviceModel
        self.hardwareVersion = hardwareVersion
        self.softwareVersion = softwareVersion
        self.channels = channels
        self.activity = activity
        self.imuSource = imuSource
        self.sampleCount = sampleCount
        self.chunkCount = chunkCount
        self.notes = notes
    }
}

public struct RawSensorSessionRecord: Sendable, Equatable, Identifiable {
    public var sessionID: String
    public var startedAt: Date
    public var endedAt: Date?
    public var deviceName: String?
    public var deviceModel: String?
    public var hardwareVersion: String?
    public var softwareVersion: String?
    public var channels: [String]
    public var activity: String?
    public var imuSource: String?
    public var sampleCount: Int
    public var chunkCount: Int
    public var transferStatus: String
    public var ingestedAt: Date?
    public var notes: String?

    public var id: String { sessionID }

    public init(
        sessionID: String,
        startedAt: Date,
        endedAt: Date?,
        deviceName: String?,
        deviceModel: String?,
        hardwareVersion: String?,
        softwareVersion: String?,
        channels: [String],
        activity: String?,
        imuSource: String?,
        sampleCount: Int,
        chunkCount: Int,
        transferStatus: String,
        ingestedAt: Date?,
        notes: String?
    ) {
        self.sessionID = sessionID
        self.startedAt = startedAt
        self.endedAt = endedAt
        self.deviceName = deviceName
        self.deviceModel = deviceModel
        self.hardwareVersion = hardwareVersion
        self.softwareVersion = softwareVersion
        self.channels = channels
        self.activity = activity
        self.imuSource = imuSource
        self.sampleCount = sampleCount
        self.chunkCount = chunkCount
        self.transferStatus = transferStatus
        self.ingestedAt = ingestedAt
        self.notes = notes
    }
}

public struct RawSensorChunkRecord: Sendable, Equatable, Identifiable {
    public var chunkID: String
    public var sessionID: String
    public var channel: String
    public var sequence: Int
    public var nominalSampleRateHz: Double?
    public var unit: String?
    public var axes: String?
    public var sampleCount: Int
    public var startedAt: Date
    public var endedAt: Date

    public var id: String { chunkID }
}

public enum RawSensorTime {
    /// Core Motion timestamps are seconds since boot. Convert with a simultaneous wall-clock sample.
    public static func wallClock(motionTimestamp: TimeInterval, uptime: TimeInterval, now: Date) -> Date {
        now.addingTimeInterval(motionTimestamp - uptime)
    }
}

public enum RawSensorTransfer {
    public static let metadataKindKey = "rawSensorKind"
    public static let metadataSessionKey = "rawSensorSessionID"
    public static let metadataChunkKey = "rawSensorChunkID"

    public enum Kind: String, Sendable, Equatable {
        case session
        case chunk
    }

    public struct ParsedMetadata: Sendable, Equatable {
        public var kind: Kind
        public var sessionID: String
        public var chunkID: String?
    }

    public static func fileMetadata(kind: Kind, sessionID: String, chunkID: String?) -> [String: Any] {
        var metadata: [String: Any] = [
            metadataKindKey: kind.rawValue,
            metadataSessionKey: sessionID,
        ]
        if let chunkID {
            metadata[metadataChunkKey] = chunkID
        }
        return metadata
    }

    public static func parseMetadata(_ metadata: [String: Any]) throws -> ParsedMetadata {
        guard let kindRaw = metadata[metadataKindKey] as? String, let kind = Kind(rawValue: kindRaw) else {
            throw VitalsError.message("Watch file is missing a raw-sensor kind.")
        }
        guard let sessionID = metadata[metadataSessionKey] as? String, !sessionID.isEmpty else {
            throw VitalsError.message("Watch file is missing a session id.")
        }
        let chunkID = metadata[metadataChunkKey] as? String
        if kind == .chunk, chunkID == nil || chunkID?.isEmpty == true {
            throw VitalsError.message("Watch chunk file is missing a chunk id.")
        }
        return ParsedMetadata(kind: kind, sessionID: sessionID, chunkID: chunkID)
    }
}
