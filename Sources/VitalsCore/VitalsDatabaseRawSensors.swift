import Foundation
import GRDB

extension VitalsDatabase {
    public func ingestRawSession(_ session: RawSensorSessionManifest, ingestedAt: Date) throws {
        guard !session.sessionID.isEmpty else {
            throw VitalsError.invalidSample("missing session id")
        }
        if let endedAt = session.endedAt, endedAt < session.startedAt {
            throw VitalsError.endBeforeStart
        }
        for channel in session.channels where !RawSensorChannel.known(channel) {
            throw VitalsError.invalidSample("unknown raw channel \(channel)")
        }
        let channelsJSON = try encodeChannels(session.channels)
        try queue.write { db in
            try db.execute(
                sql: """
                INSERT INTO raw_sensor_sessions (
                    session_id, started_at, ended_at, device_name, device_model,
                    hardware_version, software_version, channels_json, activity, imu_source,
                    sample_count, chunk_count, transfer_status, ingested_at, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    started_at = excluded.started_at,
                    ended_at = COALESCE(excluded.ended_at, raw_sensor_sessions.ended_at),
                    device_name = COALESCE(excluded.device_name, raw_sensor_sessions.device_name),
                    device_model = COALESCE(excluded.device_model, raw_sensor_sessions.device_model),
                    hardware_version = COALESCE(excluded.hardware_version, raw_sensor_sessions.hardware_version),
                    software_version = COALESCE(excluded.software_version, raw_sensor_sessions.software_version),
                    channels_json = excluded.channels_json,
                    activity = COALESCE(excluded.activity, raw_sensor_sessions.activity),
                    imu_source = COALESCE(excluded.imu_source, raw_sensor_sessions.imu_source),
                    transfer_status = excluded.transfer_status,
                    ingested_at = excluded.ingested_at,
                    notes = COALESCE(excluded.notes, raw_sensor_sessions.notes)
                """,
                arguments: [
                    session.sessionID,
                    ISO8601Time.string(from: session.startedAt),
                    session.endedAt.map(ISO8601Time.string(from:)),
                    session.deviceName,
                    session.deviceModel,
                    session.hardwareVersion,
                    session.softwareVersion,
                    channelsJSON,
                    session.activity,
                    session.imuSource,
                    session.sampleCount,
                    session.chunkCount,
                    "ingested",
                    ISO8601Time.string(from: ingestedAt),
                    session.notes,
                ]
            )
            try Self.refreshRawCounts(db, sessionID: session.sessionID)
        }
    }

    public func ingestRawChunk(_ chunk: RawSensorChunk, ingestedAt: Date) throws {
        guard !chunk.chunkID.isEmpty, !chunk.sessionID.isEmpty else {
            throw VitalsError.invalidSample("missing chunk or session id")
        }
        guard RawSensorChannel.known(chunk.channel) else {
            throw VitalsError.invalidSample("unknown raw channel \(chunk.channel)")
        }
        try queue.write { db in
            let existing = try String.fetchOne(
                db,
                sql: "SELECT chunk_id FROM raw_sensor_chunks WHERE chunk_id = ?",
                arguments: [chunk.chunkID]
            )
            if existing != nil {
                return
            }
            let sessionExists = try String.fetchOne(
                db,
                sql: "SELECT session_id FROM raw_sensor_sessions WHERE session_id = ?",
                arguments: [chunk.sessionID]
            )
            if sessionExists == nil {
                let start = chunk.samples.first?.timestamp ?? ingestedAt
                try db.execute(
                    sql: """
                    INSERT INTO raw_sensor_sessions (
                        session_id, started_at, ended_at, channels_json, sample_count, chunk_count,
                        transfer_status, ingested_at
                    ) VALUES (?, ?, NULL, ?, 0, 0, 'ingested', ?)
                    """,
                    arguments: [
                        chunk.sessionID,
                        ISO8601Time.string(from: start),
                        try encodeChannels([chunk.channel]),
                        ISO8601Time.string(from: ingestedAt),
                    ]
                )
            }
            let started = chunk.samples.first?.timestamp ?? ingestedAt
            let ended = chunk.samples.last?.timestamp ?? started
            try db.execute(
                sql: """
                INSERT INTO raw_sensor_chunks (
                    chunk_id, session_id, channel, sequence, nominal_sample_rate_hz, unit, axes,
                    sample_count, started_at, ended_at, ingested_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                arguments: [
                    chunk.chunkID,
                    chunk.sessionID,
                    chunk.channel,
                    chunk.sequence,
                    chunk.nominalSampleRateHz,
                    chunk.unit,
                    chunk.axes,
                    chunk.samples.count,
                    ISO8601Time.string(from: started),
                    ISO8601Time.string(from: ended),
                    ISO8601Time.string(from: ingestedAt),
                ]
            )
            for sample in chunk.samples {
                let values = sample.values
                try db.execute(
                    sql: """
                    INSERT INTO raw_sensor_samples (
                        session_id, chunk_id, channel, timestamp, t_seconds, v0, v1, v2, v3, value_text
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    arguments: [
                        chunk.sessionID,
                        chunk.chunkID,
                        chunk.channel,
                        ISO8601Time.string(from: sample.timestamp),
                        sample.tSeconds,
                        values.indices.contains(0) ? values[0] : nil,
                        values.indices.contains(1) ? values[1] : nil,
                        values.indices.contains(2) ? values[2] : nil,
                        values.indices.contains(3) ? values[3] : nil,
                        sample.valueText,
                    ]
                )
            }
            try Self.refreshRawCounts(db, sessionID: chunk.sessionID)
        }
    }

    public func rawSensorSessions() throws -> [RawSensorSessionRecord] {
        try queue.read { db in
            let rows = try Row.fetchAll(
                db,
                sql: """
                SELECT session_id, started_at, ended_at, device_name, device_model, hardware_version,
                       software_version, channels_json, activity, imu_source, sample_count, chunk_count,
                       transfer_status, ingested_at, notes
                FROM raw_sensor_sessions
                ORDER BY started_at DESC, session_id
                """
            )
            return try rows.map { try Self.rawSession(from: $0) }
        }
    }

    public func rawSensorChunks(sessionID: String) throws -> [RawSensorChunkRecord] {
        try queue.read { db in
            let rows = try Row.fetchAll(
                db,
                sql: """
                SELECT chunk_id, session_id, channel, sequence, nominal_sample_rate_hz, unit, axes,
                       sample_count, started_at, ended_at
                FROM raw_sensor_chunks
                WHERE session_id = ?
                ORDER BY channel, sequence, chunk_id
                """,
                arguments: [sessionID]
            )
            return try rows.map { row in
                let started: String = row["started_at"]
                let ended: String = row["ended_at"]
                guard let startedAt = ISO8601Time.date(from: started), let endedAt = ISO8601Time.date(from: ended) else {
                    throw VitalsError.message("Unreadable raw chunk time.")
                }
                return RawSensorChunkRecord(
                    chunkID: row["chunk_id"],
                    sessionID: row["session_id"],
                    channel: row["channel"],
                    sequence: row["sequence"],
                    nominalSampleRateHz: row["nominal_sample_rate_hz"],
                    unit: row["unit"],
                    axes: row["axes"],
                    sampleCount: row["sample_count"],
                    startedAt: startedAt,
                    endedAt: endedAt
                )
            }
        }
    }

    public func rawSensorSampleCount(sessionID: String) throws -> Int {
        try queue.read { db in
            try Int.fetchOne(
                db,
                sql: "SELECT COUNT(*) FROM raw_sensor_samples WHERE session_id = ?",
                arguments: [sessionID]
            ) ?? 0
        }
    }

    func writeRawSessionsCSV(from start: Date, through end: Date, to url: URL) throws -> Int {
        try writeQuery(
            to: url,
            header: [
                "session_id", "started_at", "ended_at", "device_name", "device_model",
                "hardware_version", "software_version", "channels_json", "activity", "imu_source",
                "sample_count", "chunk_count", "transfer_status", "ingested_at", "notes",
            ],
            sql: """
            SELECT session_id, started_at, ended_at, device_name, device_model, hardware_version,
                   software_version, channels_json, activity, imu_source, sample_count, chunk_count,
                   transfer_status, ingested_at, notes
            FROM raw_sensor_sessions
            WHERE started_at >= ? AND started_at <= ?
            ORDER BY started_at, session_id
            """,
            arguments: [ISO8601Time.string(from: start), ISO8601Time.string(from: end)]
        ) { row in
            let samples: Int = row["sample_count"]
            let chunks: Int = row["chunk_count"]
            return [
                Self.text(row, "session_id"), Self.text(row, "started_at"), Self.text(row, "ended_at"),
                Self.text(row, "device_name"), Self.text(row, "device_model"),
                Self.text(row, "hardware_version"), Self.text(row, "software_version"),
                Self.text(row, "channels_json"), Self.text(row, "activity"), Self.text(row, "imu_source"),
                String(samples), String(chunks),
                Self.text(row, "transfer_status"), Self.text(row, "ingested_at"), Self.text(row, "notes"),
            ]
        }
    }

    func writeRawChunksCSV(from start: Date, through end: Date, to url: URL) throws -> Int {
        try writeQuery(
            to: url,
            header: [
                "chunk_id", "session_id", "channel", "sequence", "nominal_sample_rate_hz",
                "unit", "axes", "sample_count", "started_at", "ended_at",
            ],
            sql: """
            SELECT c.chunk_id, c.session_id, c.channel, c.sequence, c.nominal_sample_rate_hz,
                   c.unit, c.axes, c.sample_count, c.started_at, c.ended_at
            FROM raw_sensor_chunks c
            JOIN raw_sensor_sessions s ON s.session_id = c.session_id
            WHERE s.started_at >= ? AND s.started_at <= ?
            ORDER BY c.session_id, c.channel, c.sequence, c.chunk_id
            """,
            arguments: [ISO8601Time.string(from: start), ISO8601Time.string(from: end)]
        ) { row in
            let sequence: Int = row["sequence"]
            let samples: Int = row["sample_count"]
            return [
                Self.text(row, "chunk_id"), Self.text(row, "session_id"), Self.text(row, "channel"),
                String(sequence), Self.number(row, "nominal_sample_rate_hz"),
                Self.text(row, "unit"), Self.text(row, "axes"), String(samples),
                Self.text(row, "started_at"), Self.text(row, "ended_at"),
            ]
        }
    }

    func writeRawSamplesCSV(from start: Date, through end: Date, to url: URL) throws -> Int {
        try writeQuery(
            to: url,
            header: [
                "session_id", "chunk_id", "channel", "timestamp", "t_seconds",
                "v0", "v1", "v2", "v3", "value_text",
            ],
            sql: """
            SELECT r.session_id, r.chunk_id, r.channel, r.timestamp, r.t_seconds,
                   r.v0, r.v1, r.v2, r.v3, r.value_text
            FROM raw_sensor_samples r
            JOIN raw_sensor_sessions s ON s.session_id = r.session_id
            WHERE s.started_at >= ? AND s.started_at <= ?
            ORDER BY r.session_id, r.channel, r.t_seconds, r.id
            """,
            arguments: [ISO8601Time.string(from: start), ISO8601Time.string(from: end)]
        ) { row in
            [
                Self.text(row, "session_id"), Self.text(row, "chunk_id"), Self.text(row, "channel"),
                Self.text(row, "timestamp"), Self.number(row, "t_seconds"),
                Self.number(row, "v0"), Self.number(row, "v1"), Self.number(row, "v2"), Self.number(row, "v3"),
                Self.text(row, "value_text"),
            ]
        }
    }

    private static func refreshRawCounts(_ db: Database, sessionID: String) throws {
        try db.execute(
            sql: """
            UPDATE raw_sensor_sessions
            SET sample_count = (SELECT COUNT(*) FROM raw_sensor_samples WHERE session_id = ?),
                chunk_count = (SELECT COUNT(*) FROM raw_sensor_chunks WHERE session_id = ?)
            WHERE session_id = ?
            """,
            arguments: [sessionID, sessionID, sessionID]
        )
    }

    private static func rawSession(from row: Row) throws -> RawSensorSessionRecord {
        let started: String = row["started_at"]
        guard let startedAt = ISO8601Time.date(from: started) else {
            throw VitalsError.message("Unreadable raw session start.")
        }
        let endedText: String? = row["ended_at"]
        let ingestedText: String? = row["ingested_at"]
        let channelsJSON: String = row["channels_json"]
        return RawSensorSessionRecord(
            sessionID: row["session_id"],
            startedAt: startedAt,
            endedAt: endedText.flatMap(ISO8601Time.date(from:)),
            deviceName: row["device_name"],
            deviceModel: row["device_model"],
            hardwareVersion: row["hardware_version"],
            softwareVersion: row["software_version"],
            channels: decodeChannels(channelsJSON),
            activity: row["activity"],
            imuSource: row["imu_source"],
            sampleCount: row["sample_count"],
            chunkCount: row["chunk_count"],
            transferStatus: row["transfer_status"],
            ingestedAt: ingestedText.flatMap(ISO8601Time.date(from:)),
            notes: row["notes"]
        )
    }
}

private func encodeChannels(_ channels: [String]) throws -> String {
    let data = try JSONEncoder().encode(channels)
    return String(decoding: data, as: UTF8.self)
}

private func decodeChannels(_ json: String) -> [String] {
    (try? JSONDecoder().decode([String].self, from: Data(json.utf8))) ?? []
}
