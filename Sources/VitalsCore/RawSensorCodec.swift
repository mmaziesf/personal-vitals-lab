import Foundation

public enum RawSensorChunkCodec {
    public static let format = "pvl-raw-chunk-v1"

    public static func encode(_ chunk: RawSensorChunk) throws -> Data {
        try validate(chunk)
        let payload = ChunkFile(
            format: format,
            chunkID: chunk.chunkID,
            sessionID: chunk.sessionID,
            channel: chunk.channel,
            sequence: chunk.sequence,
            nominalSampleRateHz: chunk.nominalSampleRateHz,
            unit: chunk.unit,
            axes: chunk.axes,
            samples: chunk.samples.map {
                SampleFile(
                    timestamp: $0.timestamp.timeIntervalSince1970,
                    tSeconds: $0.tSeconds,
                    values: $0.values,
                    valueText: $0.valueText
                )
            }
        )
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return try encoder.encode(payload)
    }

    public static func decode(_ data: Data) throws -> RawSensorChunk {
        let payload = try JSONDecoder().decode(ChunkFile.self, from: data)
        guard payload.format == format else {
            throw VitalsError.message("Unknown raw chunk format \(payload.format).")
        }
        let samples = payload.samples.map { sample in
            RawSensorSample(
                timestamp: Date(timeIntervalSince1970: sample.timestamp),
                tSeconds: sample.tSeconds,
                values: sample.values,
                valueText: sample.valueText
            )
        }
        let chunk = RawSensorChunk(
            chunkID: payload.chunkID,
            sessionID: payload.sessionID,
            channel: payload.channel,
            sequence: payload.sequence,
            nominalSampleRateHz: payload.nominalSampleRateHz,
            unit: payload.unit,
            axes: payload.axes,
            samples: samples
        )
        try validate(chunk)
        return chunk
    }

    private static func validate(_ chunk: RawSensorChunk) throws {
        guard !chunk.chunkID.isEmpty, !chunk.sessionID.isEmpty else {
            throw VitalsError.invalidSample("missing chunk or session id")
        }
        guard RawSensorChannel.known(chunk.channel) else {
            throw VitalsError.invalidSample("unknown raw channel \(chunk.channel)")
        }
        guard chunk.sequence >= 0 else {
            throw VitalsError.invalidSample("negative chunk sequence")
        }
    }
}

public enum RawSensorSessionCodec {
    public static let format = "pvl-raw-session-v1"

    public static func encode(_ session: RawSensorSessionManifest) throws -> Data {
        try validate(session)
        let payload = SessionFile(
            format: format,
            sessionID: session.sessionID,
            startedAt: ISO8601Time.string(from: session.startedAt),
            endedAt: session.endedAt.map(ISO8601Time.string(from:)),
            deviceName: session.deviceName,
            deviceModel: session.deviceModel,
            hardwareVersion: session.hardwareVersion,
            softwareVersion: session.softwareVersion,
            channels: session.channels,
            activity: session.activity,
            imuSource: session.imuSource,
            sampleCount: session.sampleCount,
            chunkCount: session.chunkCount,
            notes: session.notes
        )
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return try encoder.encode(payload)
    }

    public static func decode(_ data: Data) throws -> RawSensorSessionManifest {
        let payload = try JSONDecoder().decode(SessionFile.self, from: data)
        guard payload.format == format else {
            throw VitalsError.message("Unknown raw session format \(payload.format).")
        }
        guard let startedAt = ISO8601Time.date(from: payload.startedAt) else {
            throw VitalsError.message("Unreadable raw session start.")
        }
        let endedAt: Date?
        if let text = payload.endedAt {
            guard let parsed = ISO8601Time.date(from: text) else {
                throw VitalsError.message("Unreadable raw session end.")
            }
            endedAt = parsed
        } else {
            endedAt = nil
        }
        let session = RawSensorSessionManifest(
            sessionID: payload.sessionID,
            startedAt: startedAt,
            endedAt: endedAt,
            deviceName: payload.deviceName,
            deviceModel: payload.deviceModel,
            hardwareVersion: payload.hardwareVersion,
            softwareVersion: payload.softwareVersion,
            channels: payload.channels,
            activity: payload.activity,
            imuSource: payload.imuSource,
            sampleCount: payload.sampleCount,
            chunkCount: payload.chunkCount,
            notes: payload.notes
        )
        try validate(session)
        return session
    }

    private static func validate(_ session: RawSensorSessionManifest) throws {
        guard !session.sessionID.isEmpty else {
            throw VitalsError.invalidSample("missing session id")
        }
        if let endedAt = session.endedAt, endedAt < session.startedAt {
            throw VitalsError.endBeforeStart
        }
        for channel in session.channels where !RawSensorChannel.known(channel) {
            throw VitalsError.invalidSample("unknown raw channel \(channel)")
        }
    }
}

public enum RawSensorIngest {
    public static func ingestFile(
        data: Data,
        metadata: [String: Any],
        into database: VitalsDatabase,
        ingestedAt: Date
    ) throws {
        let parsed = try RawSensorTransfer.parseMetadata(metadata)
        switch parsed.kind {
        case .session:
            let session = try RawSensorSessionCodec.decode(data)
            guard session.sessionID == parsed.sessionID else {
                throw VitalsError.message("Session file id does not match transfer metadata.")
            }
            try database.ingestRawSession(session, ingestedAt: ingestedAt)
        case .chunk:
            let chunk = try RawSensorChunkCodec.decode(data)
            guard chunk.sessionID == parsed.sessionID, chunk.chunkID == parsed.chunkID else {
                throw VitalsError.message("Chunk file ids do not match transfer metadata.")
            }
            try database.ingestRawChunk(chunk, ingestedAt: ingestedAt)
        }
    }
}

private struct ChunkFile: Codable {
    var format: String
    var chunkID: String
    var sessionID: String
    var channel: String
    var sequence: Int
    var nominalSampleRateHz: Double?
    var unit: String?
    var axes: String?
    var samples: [SampleFile]
}

private struct SampleFile: Codable {
    var timestamp: Double
    var tSeconds: Double
    var values: [Double]
    var valueText: String?
}

private struct SessionFile: Codable {
    var format: String
    var sessionID: String
    var startedAt: String
    var endedAt: String?
    var deviceName: String?
    var deviceModel: String?
    var hardwareVersion: String?
    var softwareVersion: String?
    var channels: [String]
    var activity: String?
    var imuSource: String?
    var sampleCount: Int
    var chunkCount: Int
    var notes: String?
}
