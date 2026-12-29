import Foundation
import GRDB

/// Local SQLite archive. HealthKit anchors are opaque blobs; nothing in this type imports HealthKit.
public final class VitalsDatabase: Sendable {
    public let path: String
    let queue: DatabaseQueue

    public init(path: String) throws {
        var configuration = Configuration()
        configuration.foreignKeysEnabled = true
        let queue = try DatabaseQueue(path: path, configuration: configuration)
        self.queue = queue
        self.path = path
        try Self.migrator.migrate(queue)
    }

    /// Opens `Application Support/PersonalVitalsLab/vitals.sqlite` in this process's container.
    /// The phone and the watch each have their own container.
    public static func openApplicationSupport() throws -> VitalsDatabase {
        let base = try FileManager.default.url(
            for: .applicationSupportDirectory,
            in: .userDomainMask,
            appropriateFor: nil,
            create: true
        )
        let directory = base.appendingPathComponent("PersonalVitalsLab", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        return try VitalsDatabase(path: directory.appendingPathComponent("vitals.sqlite").path)
    }

    public static func inMemory() throws -> VitalsDatabase {
        var configuration = Configuration()
        configuration.foreignKeysEnabled = true
        let queue = try DatabaseQueue(configuration: configuration)
        return try VitalsDatabase(queue: queue, path: ":memory:")
    }

    private init(queue: DatabaseQueue, path: String) throws {
        self.queue = queue
        self.path = path
        try Self.migrator.migrate(queue)
    }

    // MARK: - Ingest

    public func anchorBlob(for typeIdentifier: String) throws -> Data? {
        try queue.read { db in
            try Data.fetchOne(
                db,
                sql: "SELECT anchor_blob FROM sync_anchors WHERE type_identifier = ?",
                arguments: [typeIdentifier]
            )
        }
    }

    public func apply(batch: IngestBatch, typeIdentifier: String, syncedAt: Date) throws {
        try queue.write { db in
            for uuid in batch.deletedUUIDs {
                try Self.tombstone(db, uuid: uuid, fallbackType: typeIdentifier, deletedAt: syncedAt)
            }
            for sample in batch.samples {
                try Self.upsertSample(db, sample: sample, ingestedAt: syncedAt)
            }
            for series in batch.heartbeatSeries {
                try Self.upsertSeries(db, series: series, ingestedAt: syncedAt)
            }
            for ecg in batch.electrocardiograms {
                try Self.upsertECG(db, ecg: ecg, ingestedAt: syncedAt)
            }
            try Self.touchAnchor(
                db,
                typeIdentifier: typeIdentifier,
                anchor: batch.newAnchor,
                syncedAt: syncedAt
            )
        }
    }

    public func recordSyncError(typeIdentifier: String, message: String, at date: Date) throws {
        try queue.write { db in
            try db.execute(
                sql: """
                INSERT INTO sync_anchors (type_identifier, anchor_blob, last_sync_at, last_error)
                VALUES (?, NULL, ?, ?)
                ON CONFLICT(type_identifier) DO UPDATE SET
                    last_sync_at = excluded.last_sync_at,
                    last_error = excluded.last_error
                """,
                arguments: [typeIdentifier, ISO8601Time.string(from: date), message]
            )
        }
    }

    public func reports(for types: [VitalTypeDescriptor]) throws -> [TypeSyncReport] {
        try queue.read { db in
            try types.map { type in
                let table: String
                let filterByType: Bool
                switch type.kind {
                case .heartbeatSeries:
                    table = "heartbeat_series"
                    filterByType = false
                case .electrocardiogram:
                    table = "ecg_records"
                    filterByType = false
                case .quantity, .category, .workout:
                    table = "samples"
                    filterByType = true
                }
                let countSQL = filterByType
                    ? "SELECT COUNT(*) FROM \(table) WHERE type_identifier = ?"
                    : "SELECT COUNT(*) FROM \(table)"
                let maxSQL = filterByType
                    ? "SELECT MAX(start_date) FROM \(table) WHERE type_identifier = ?"
                    : "SELECT MAX(start_date) FROM \(table)"
                let arguments: StatementArguments = filterByType ? [type.identifier] : []
                let count = try Int.fetchOne(db, sql: countSQL, arguments: arguments) ?? 0
                let lastText = try String.fetchOne(db, sql: maxSQL, arguments: arguments)
                let anchor = try Row.fetchOne(
                    db,
                    sql: "SELECT last_sync_at, last_error FROM sync_anchors WHERE type_identifier = ?",
                    arguments: [type.identifier]
                )
                let lastSyncText: String?
                let lastError: String?
                if let anchor {
                    lastSyncText = anchor["last_sync_at"]
                    lastError = anchor["last_error"]
                } else {
                    lastSyncText = nil
                    lastError = nil
                }
                return TypeSyncReport(
                    typeIdentifier: type.identifier,
                    displayName: type.displayName,
                    sampleCount: count,
                    lastSampleStart: lastText.flatMap(ISO8601Time.date(from:)),
                    lastSyncAt: lastSyncText.flatMap(ISO8601Time.date(from:)),
                    lastError: lastError
                )
            }
        }
    }

    // MARK: - Events and daily features

    @discardableResult
    public func save(event: UserEvent) throws -> UserEvent {
        try UserEventValidation.validate(
            title: event.title,
            severity: event.severity,
            startedAt: event.startedAt,
            endedAt: event.endedAt
        )
        let stored = UserEvent(
            rowID: event.rowID,
            clientUUID: event.clientUUID,
            kind: event.kind,
            title: event.title.trimmingCharacters(in: .whitespacesAndNewlines),
            notes: event.notes,
            severity: event.severity,
            startedAt: event.startedAt,
            endedAt: event.endedAt,
            createdAt: event.createdAt,
            updatedAt: event.updatedAt
        )
        return try queue.write { db in
            let existing = try Int64.fetchOne(
                db,
                sql: "SELECT id FROM user_events WHERE client_uuid = ?",
                arguments: [stored.clientUUID]
            )
            if let existing {
                try db.execute(
                    sql: """
                    UPDATE user_events
                    SET kind = ?, title = ?, notes = ?, severity = ?, started_at = ?, ended_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    arguments: [
                        stored.kind.rawValue,
                        stored.title,
                        stored.notes,
                        stored.severity,
                        ISO8601Time.string(from: stored.startedAt),
                        stored.endedAt.map(ISO8601Time.string(from:)),
                        ISO8601Time.string(from: stored.updatedAt),
                        existing,
                    ]
                )
                var updated = stored
                updated.rowID = existing
                return updated
            }
            try db.execute(
                sql: """
                INSERT INTO user_events (
                    client_uuid, kind, title, notes, severity, started_at, ended_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                arguments: [
                    stored.clientUUID,
                    stored.kind.rawValue,
                    stored.title,
                    stored.notes,
                    stored.severity,
                    ISO8601Time.string(from: stored.startedAt),
                    stored.endedAt.map(ISO8601Time.string(from:)),
                    ISO8601Time.string(from: stored.createdAt),
                    ISO8601Time.string(from: stored.updatedAt),
                ]
            )
            var inserted = stored
            inserted.rowID = db.lastInsertedRowID
            return inserted
        }
    }

    public func deleteEvent(rowID: Int64) throws {
        try queue.write { db in
            try db.execute(sql: "DELETE FROM user_events WHERE id = ?", arguments: [rowID])
        }
    }

    public func events() throws -> [UserEvent] {
        try queue.read { db in
            let rows = try Row.fetchAll(
                db,
                sql: """
                SELECT id, client_uuid, kind, title, notes, severity, started_at, ended_at, created_at, updated_at
                FROM user_events
                ORDER BY started_at DESC, client_uuid
                """
            )
            return try rows.map { try Self.event(from: $0) }
        }
    }

    public func upsertDailyFeature(_ feature: DailyFeature) throws {
        guard feature.day.count == 10 else {
            throw VitalsError.message("Daily feature day must be yyyy-MM-dd.")
        }
        try queue.write { db in
            try db.execute(
                sql: """
                INSERT INTO daily_features (day, feature_name, value, unit, computed_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(day, feature_name) DO UPDATE SET
                    value = excluded.value,
                    unit = excluded.unit,
                    computed_at = excluded.computed_at
                """,
                arguments: [
                    feature.day,
                    feature.featureName,
                    feature.value,
                    feature.unit,
                    ISO8601Time.string(from: feature.computedAt),
                ]
            )
        }
    }

    public func dailyFeatures() throws -> [DailyFeature] {
        try queue.read { db in
            let rows = try Row.fetchAll(
                db,
                sql: "SELECT day, feature_name, value, unit, computed_at FROM daily_features ORDER BY day, feature_name"
            )
            return try rows.map { row in
                let day: String = row["day"]
                let name: String = row["feature_name"]
                let value: Double? = row["value"]
                let unit: String? = row["unit"]
                let computed: String = row["computed_at"]
                guard let date = ISO8601Time.date(from: computed) else {
                    throw VitalsError.message("Unreadable daily feature time \(computed).")
                }
                return DailyFeature(day: day, featureName: name, value: value, unit: unit, computedAt: date)
            }
        }
    }

    public func samples(typeIdentifier: String) throws -> [SampleDraft] {
        try queue.read { db in
            let rows = try Row.fetchAll(
                db,
                sql: """
                SELECT hk_uuid, type_identifier, start_date, end_date, value, value_text, unit,
                       source_name, source_bundle_id, device_name, device_manufacturer, device_model,
                       device_hardware_version, device_software_version, metadata_json
                FROM samples
                WHERE type_identifier = ?
                ORDER BY start_date, hk_uuid
                """,
                arguments: [typeIdentifier]
            )
            return try rows.map { try Self.sample(from: $0) }
        }
    }

    /// Samples of one type whose start falls in [start, end]. Uses idx_samples_type_start.
    public func samples(typeIdentifier: String, from start: Date, to end: Date) throws -> [SampleDraft] {
        try queue.read { db in
            let rows = try Row.fetchAll(
                db,
                sql: """
                SELECT hk_uuid, type_identifier, start_date, end_date, value, value_text, unit,
                       source_name, source_bundle_id, device_name, device_manufacturer, device_model,
                       device_hardware_version, device_software_version, metadata_json
                FROM samples
                WHERE type_identifier = ? AND start_date >= ? AND start_date <= ?
                ORDER BY start_date, hk_uuid
                """,
                arguments: [typeIdentifier, ISO8601Time.string(from: start), ISO8601Time.string(from: end)]
            )
            return try rows.map { try Self.sample(from: $0) }
        }
    }

    public func beats(seriesUUID: String) throws -> [HeartbeatBeatDraft] {
        try queue.read { db in
            let rows = try Row.fetchAll(
                db,
                sql: """
                SELECT time_since_start, preceded_by_gap, rr_interval
                FROM heartbeat_beats
                WHERE series_hk_uuid = ?
                ORDER BY time_since_start, id
                """,
                arguments: [seriesUUID]
            )
            return rows.map { row in
                let time: Double = row["time_since_start"]
                let gap: Bool = row["preceded_by_gap"]
                let rr: Double? = row["rr_interval"]
                return HeartbeatBeatDraft(timeSinceStart: time, precededByGap: gap, rrInterval: rr)
            }
        }
    }

    public func voltages(ecgUUID: String) throws -> [ECGVoltageDraft] {
        try queue.read { db in
            let rows = try Row.fetchAll(
                db,
                sql: """
                SELECT time_since_start, voltage
                FROM ecg_voltages
                WHERE ecg_hk_uuid = ?
                ORDER BY time_since_start, id
                """,
                arguments: [ecgUUID]
            )
            return rows.map { row in
                ECGVoltageDraft(timeSinceStart: row["time_since_start"], voltage: row["voltage"])
            }
        }
    }

    public func deletions() throws -> [DeletionRecord] {
        try queue.read { db in
            let rows = try Row.fetchAll(
                db,
                sql: "SELECT hk_uuid, type_identifier, start_date, deleted_at FROM sample_deletions ORDER BY deleted_at, hk_uuid"
            )
            return try rows.map { row in
                let uuid: String = row["hk_uuid"]
                let type: String = row["type_identifier"]
                let startText: String? = row["start_date"]
                let deletedText: String = row["deleted_at"]
                guard let deletedAt = ISO8601Time.date(from: deletedText) else {
                    throw VitalsError.message("Unreadable deletion time \(deletedText).")
                }
                return DeletionRecord(
                    hkUUID: uuid,
                    typeIdentifier: type,
                    start: startText.flatMap(ISO8601Time.date(from:)),
                    deletedAt: deletedAt
                )
            }
        }
    }

    // MARK: - CSV writers (internal; Exporter calls these)

    func writeSamplesCSV(typeIdentifier: String, from start: Date, through end: Date, to url: URL) throws -> Int {
        let startText = ISO8601Time.string(from: start)
        let endText = ISO8601Time.string(from: end)
        return try writeQuery(
            to: url,
            header: Self.sampleHeader,
            sql: """
            SELECT hk_uuid, type_identifier, start_date, end_date, value, value_text, unit,
                   source_name, source_bundle_id, device_name, device_manufacturer, device_model,
                   device_hardware_version, device_software_version, metadata_json
            FROM samples
            WHERE type_identifier = ? AND start_date >= ? AND start_date <= ?
            ORDER BY start_date, hk_uuid
            """,
            arguments: [typeIdentifier, startText, endText]
        ) { row in
            [
                Self.text(row, "hk_uuid"),
                Self.text(row, "type_identifier"),
                Self.text(row, "start_date"),
                Self.text(row, "end_date"),
                Self.number(row, "value"),
                Self.text(row, "value_text"),
                Self.text(row, "unit"),
                Self.text(row, "source_name"),
                Self.text(row, "source_bundle_id"),
                Self.text(row, "device_name"),
                Self.text(row, "device_manufacturer"),
                Self.text(row, "device_model"),
                Self.text(row, "device_hardware_version"),
                Self.text(row, "device_software_version"),
                Self.text(row, "metadata_json"),
            ]
        }
    }

    func writeHeartbeatSeriesCSV(from start: Date, through end: Date, to url: URL) throws -> Int {
        try writeQuery(
            to: url,
            header: [
                "hk_uuid", "start", "end", "source_name", "source_bundle_id",
                "device_name", "device_manufacturer", "device_model",
                "device_hardware_version", "device_software_version", "metadata_json",
            ],
            sql: """
            SELECT hk_uuid, start_date, end_date, source_name, source_bundle_id,
                   device_name, device_manufacturer, device_model,
                   device_hardware_version, device_software_version, metadata_json
            FROM heartbeat_series
            WHERE start_date >= ? AND start_date <= ?
            ORDER BY start_date, hk_uuid
            """,
            arguments: [ISO8601Time.string(from: start), ISO8601Time.string(from: end)]
        ) { row in
            [
                Self.text(row, "hk_uuid"), Self.text(row, "start_date"), Self.text(row, "end_date"),
                Self.text(row, "source_name"), Self.text(row, "source_bundle_id"),
                Self.text(row, "device_name"), Self.text(row, "device_manufacturer"), Self.text(row, "device_model"),
                Self.text(row, "device_hardware_version"), Self.text(row, "device_software_version"),
                Self.text(row, "metadata_json"),
            ]
        }
    }

    func writeHeartbeatBeatsCSV(from start: Date, through end: Date, to url: URL) throws -> Int {
        try writeQuery(
            to: url,
            header: ["series_hk_uuid", "time_since_start", "preceded_by_gap", "rr_interval_seconds"],
            sql: """
            SELECT b.series_hk_uuid, b.time_since_start, b.preceded_by_gap, b.rr_interval
            FROM heartbeat_beats b
            JOIN heartbeat_series s ON s.hk_uuid = b.series_hk_uuid
            WHERE s.start_date >= ? AND s.start_date <= ?
            ORDER BY b.series_hk_uuid, b.time_since_start, b.id
            """,
            arguments: [ISO8601Time.string(from: start), ISO8601Time.string(from: end)]
        ) { row in
            let gap: Bool = row["preceded_by_gap"]
            return [
                Self.text(row, "series_hk_uuid"),
                Self.number(row, "time_since_start"),
                gap ? "true" : "false",
                Self.number(row, "rr_interval"),
            ]
        }
    }

    func writeECGRecordsCSV(from start: Date, through end: Date, to url: URL) throws -> Int {
        try writeQuery(
            to: url,
            header: [
                "hk_uuid", "start", "end", "classification", "average_heart_rate_count_per_min",
                "sampling_frequency_hz", "symptoms_status", "source_name", "source_bundle_id",
                "device_name", "metadata_json",
            ],
            sql: """
            SELECT hk_uuid, start_date, end_date, classification, average_heart_rate,
                   sampling_frequency, symptoms_status, source_name, source_bundle_id,
                   device_name, metadata_json
            FROM ecg_records
            WHERE start_date >= ? AND start_date <= ?
            ORDER BY start_date, hk_uuid
            """,
            arguments: [ISO8601Time.string(from: start), ISO8601Time.string(from: end)]
        ) { row in
            [
                Self.text(row, "hk_uuid"), Self.text(row, "start_date"), Self.text(row, "end_date"),
                Self.text(row, "classification"), Self.number(row, "average_heart_rate"),
                Self.number(row, "sampling_frequency"), Self.text(row, "symptoms_status"),
                Self.text(row, "source_name"), Self.text(row, "source_bundle_id"),
                Self.text(row, "device_name"), Self.text(row, "metadata_json"),
            ]
        }
    }

    func writeECGVoltagesCSV(from start: Date, through end: Date, to url: URL) throws -> Int {
        try writeQuery(
            to: url,
            header: ["ecg_hk_uuid", "time_since_start", "voltage_volts"],
            sql: """
            SELECT v.ecg_hk_uuid, v.time_since_start, v.voltage
            FROM ecg_voltages v
            JOIN ecg_records e ON e.hk_uuid = v.ecg_hk_uuid
            WHERE e.start_date >= ? AND e.start_date <= ?
            ORDER BY v.ecg_hk_uuid, v.time_since_start, v.id
            """,
            arguments: [ISO8601Time.string(from: start), ISO8601Time.string(from: end)]
        ) { row in
            [
                Self.text(row, "ecg_hk_uuid"),
                Self.number(row, "time_since_start"),
                Self.number(row, "voltage"),
            ]
        }
    }

    func writeEventsCSV(from start: Date, through end: Date, to url: URL) throws -> Int {
        try writeQuery(
            to: url,
            header: ["client_uuid", "kind", "title", "notes", "severity", "started_at", "ended_at", "created_at", "updated_at"],
            sql: """
            SELECT client_uuid, kind, title, notes, severity, started_at, ended_at, created_at, updated_at
            FROM user_events
            WHERE started_at >= ? AND started_at <= ?
            ORDER BY started_at, client_uuid
            """,
            arguments: [ISO8601Time.string(from: start), ISO8601Time.string(from: end)]
        ) { row in
            let severity: Int? = row["severity"]
            return [
                Self.text(row, "client_uuid"), Self.text(row, "kind"), Self.text(row, "title"),
                Self.text(row, "notes"), severity.map(String.init) ?? "",
                Self.text(row, "started_at"), Self.text(row, "ended_at"),
                Self.text(row, "created_at"), Self.text(row, "updated_at"),
            ]
        }
    }

    func writeDailyFeaturesCSV(from start: Date, through end: Date, to url: URL) throws -> Int {
        try writeQuery(
            to: url,
            header: ["day", "feature_name", "value", "unit", "computed_at"],
            sql: """
            SELECT day, feature_name, value, unit, computed_at
            FROM daily_features
            WHERE day >= ? AND day <= ?
            ORDER BY day, feature_name
            """,
            arguments: [ISO8601Time.dayString(from: start), ISO8601Time.dayString(from: end)]
        ) { row in
            [
                Self.text(row, "day"), Self.text(row, "feature_name"), Self.number(row, "value"),
                Self.text(row, "unit"), Self.text(row, "computed_at"),
            ]
        }
    }

    func writeDeletionsCSV(typeIdentifiers: [String], from start: Date, through end: Date, to url: URL) throws -> Int {
        guard !typeIdentifiers.isEmpty else {
            try LineWriter(url: url, header: ["hk_uuid", "type_identifier", "start", "deleted_at"]).close()
            return 0
        }
        let placeholders = Array(repeating: "?", count: typeIdentifiers.count).joined(separator: ",")
        let startText = ISO8601Time.string(from: start)
        let endText = ISO8601Time.string(from: end)
        var arguments = StatementArguments(typeIdentifiers)
        arguments += StatementArguments([startText, endText, startText, endText])
        return try writeQuery(
            to: url,
            header: ["hk_uuid", "type_identifier", "start", "deleted_at"],
            sql: """
            SELECT hk_uuid, type_identifier, start_date, deleted_at
            FROM sample_deletions
            WHERE type_identifier IN (\(placeholders))
              AND (
                    (start_date IS NOT NULL AND start_date >= ? AND start_date <= ?)
                 OR (start_date IS NULL AND deleted_at >= ? AND deleted_at <= ?)
              )
            ORDER BY deleted_at, hk_uuid
            """,
            arguments: arguments
        ) { row in
            [
                Self.text(row, "hk_uuid"), Self.text(row, "type_identifier"),
                Self.text(row, "start_date"), Self.text(row, "deleted_at"),
            ]
        }
    }

    // MARK: - Private SQL

    private static let migrator: DatabaseMigrator = {
        var migrator = DatabaseMigrator()
        migrator.registerMigration("v1_initial") { db in
            try db.execute(sql: Schema.v1)
        }
        migrator.registerMigration("v2_raw_sensors") { db in
            try db.execute(sql: Schema.v2)
        }
        return migrator
    }()

    private static let sampleHeader = [
        "hk_uuid", "type_identifier", "start", "end", "value", "value_text", "unit",
        "source_name", "source_bundle_id", "device_name", "device_manufacturer",
        "device_model", "device_hardware_version", "device_software_version", "metadata_json",
    ]

    func writeQuery(
        to url: URL,
        header: [String],
        sql: String,
        arguments: StatementArguments,
        fields: @escaping (Row) -> [String]
    ) throws -> Int {
        let control = ExportControl.current
        try control?.checkCancellation()
        return try queue.read { db in
            let writer = try LineWriter(url: url, header: header)
            let cursor = try Row.fetchCursor(db, sql: sql, arguments: arguments)
            var count = 0
            // Stream the cursor in bounded batches; each batch drains its autoreleased
            // SQLite/Foundation objects so memory does not grow with the table size.
            while true {
                var exhausted = false
                try exportAutoreleasePool {
                    for _ in 0..<Self.exportBatchSize {
                        guard let row = try cursor.next() else {
                            exhausted = true
                            break
                        }
                        try writer.write(fields(row))
                        count += 1
                    }
                }
                try control?.checkCancellation()
                control?.report(rows: count)
                if exhausted { break }
            }
            try writer.close()
            return count
        }
    }

    static let exportBatchSize = 2_000

    private static func upsertSample(_ db: Database, sample: SampleDraft, ingestedAt: Date) throws {
        guard !sample.hkUUID.isEmpty, !sample.typeIdentifier.isEmpty else {
            throw VitalsError.invalidSample("missing uuid or type")
        }
        try db.execute(
            sql: """
            INSERT INTO samples (
                hk_uuid, type_identifier, start_date, end_date, value, value_text, unit,
                source_name, source_bundle_id, device_name, device_manufacturer, device_model,
                device_hardware_version, device_software_version, metadata_json, ingested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(hk_uuid) DO UPDATE SET
                type_identifier = excluded.type_identifier,
                start_date = excluded.start_date,
                end_date = excluded.end_date,
                value = excluded.value,
                value_text = excluded.value_text,
                unit = excluded.unit,
                source_name = excluded.source_name,
                source_bundle_id = excluded.source_bundle_id,
                device_name = excluded.device_name,
                device_manufacturer = excluded.device_manufacturer,
                device_model = excluded.device_model,
                device_hardware_version = excluded.device_hardware_version,
                device_software_version = excluded.device_software_version,
                metadata_json = excluded.metadata_json,
                ingested_at = excluded.ingested_at
            """,
            arguments: [
                sample.hkUUID,
                sample.typeIdentifier,
                ISO8601Time.string(from: sample.start),
                ISO8601Time.string(from: sample.end),
                sample.value,
                sample.valueText,
                sample.unit,
                sample.sourceName,
                sample.sourceBundleID,
                sample.deviceName,
                sample.deviceManufacturer,
                sample.deviceModel,
                sample.deviceHardwareVersion,
                sample.deviceSoftwareVersion,
                sample.metadataJSON,
                ISO8601Time.string(from: ingestedAt),
            ]
        )
        try db.execute(sql: "DELETE FROM sample_deletions WHERE hk_uuid = ?", arguments: [sample.hkUUID])
    }

    private static func upsertSeries(_ db: Database, series: HeartbeatSeriesDraft, ingestedAt: Date) throws {
        guard !series.hkUUID.isEmpty else {
            throw VitalsError.invalidSample("missing heartbeat series uuid")
        }
        try db.execute(
            sql: """
            INSERT INTO heartbeat_series (
                hk_uuid, start_date, end_date, source_name, source_bundle_id,
                device_name, device_manufacturer, device_model,
                device_hardware_version, device_software_version, metadata_json, ingested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(hk_uuid) DO UPDATE SET
                start_date = excluded.start_date,
                end_date = excluded.end_date,
                source_name = excluded.source_name,
                source_bundle_id = excluded.source_bundle_id,
                device_name = excluded.device_name,
                device_manufacturer = excluded.device_manufacturer,
                device_model = excluded.device_model,
                device_hardware_version = excluded.device_hardware_version,
                device_software_version = excluded.device_software_version,
                metadata_json = excluded.metadata_json,
                ingested_at = excluded.ingested_at
            """,
            arguments: [
                series.hkUUID,
                ISO8601Time.string(from: series.start),
                ISO8601Time.string(from: series.end),
                series.sourceName,
                series.sourceBundleID,
                series.deviceName,
                series.deviceManufacturer,
                series.deviceModel,
                series.deviceHardwareVersion,
                series.deviceSoftwareVersion,
                series.metadataJSON,
                ISO8601Time.string(from: ingestedAt),
            ]
        )
        try db.execute(sql: "DELETE FROM heartbeat_beats WHERE series_hk_uuid = ?", arguments: [series.hkUUID])
        for beat in HeartbeatRhythm.withRRIntervals(series.beats) {
            try db.execute(
                sql: """
                INSERT INTO heartbeat_beats (series_hk_uuid, time_since_start, preceded_by_gap, rr_interval)
                VALUES (?, ?, ?, ?)
                """,
                arguments: [series.hkUUID, beat.timeSinceStart, beat.precededByGap, beat.rrInterval]
            )
        }
        try db.execute(sql: "DELETE FROM sample_deletions WHERE hk_uuid = ?", arguments: [series.hkUUID])
    }

    private static func upsertECG(_ db: Database, ecg: ElectrocardiogramDraft, ingestedAt: Date) throws {
        guard !ecg.hkUUID.isEmpty else {
            throw VitalsError.invalidSample("missing ECG uuid")
        }
        try db.execute(
            sql: """
            INSERT INTO ecg_records (
                hk_uuid, start_date, end_date, classification, average_heart_rate, sampling_frequency,
                symptoms_status, source_name, source_bundle_id, device_name, device_manufacturer,
                device_model, device_hardware_version, device_software_version, metadata_json, ingested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(hk_uuid) DO UPDATE SET
                start_date = excluded.start_date,
                end_date = excluded.end_date,
                classification = excluded.classification,
                average_heart_rate = excluded.average_heart_rate,
                sampling_frequency = excluded.sampling_frequency,
                symptoms_status = excluded.symptoms_status,
                source_name = excluded.source_name,
                source_bundle_id = excluded.source_bundle_id,
                device_name = excluded.device_name,
                device_manufacturer = excluded.device_manufacturer,
                device_model = excluded.device_model,
                device_hardware_version = excluded.device_hardware_version,
                device_software_version = excluded.device_software_version,
                metadata_json = excluded.metadata_json,
                ingested_at = excluded.ingested_at
            """,
            arguments: [
                ecg.hkUUID,
                ISO8601Time.string(from: ecg.start),
                ISO8601Time.string(from: ecg.end),
                ecg.classification,
                ecg.averageHeartRate,
                ecg.samplingFrequency,
                ecg.symptomsStatus,
                ecg.sourceName,
                ecg.sourceBundleID,
                ecg.deviceName,
                ecg.deviceManufacturer,
                ecg.deviceModel,
                ecg.deviceHardwareVersion,
                ecg.deviceSoftwareVersion,
                ecg.metadataJSON,
                ISO8601Time.string(from: ingestedAt),
            ]
        )
        try db.execute(sql: "DELETE FROM ecg_voltages WHERE ecg_hk_uuid = ?", arguments: [ecg.hkUUID])
        for voltage in ecg.voltages {
            try db.execute(
                sql: "INSERT INTO ecg_voltages (ecg_hk_uuid, time_since_start, voltage) VALUES (?, ?, ?)",
                arguments: [ecg.hkUUID, voltage.timeSinceStart, voltage.voltage]
            )
        }
        try db.execute(sql: "DELETE FROM sample_deletions WHERE hk_uuid = ?", arguments: [ecg.hkUUID])
    }

    private static func tombstone(_ db: Database, uuid: String, fallbackType: String, deletedAt: Date) throws {
        let start = try String.fetchOne(
            db,
            sql: """
            SELECT start_date FROM samples WHERE hk_uuid = ?
            UNION ALL
            SELECT start_date FROM heartbeat_series WHERE hk_uuid = ?
            UNION ALL
            SELECT start_date FROM ecg_records WHERE hk_uuid = ?
            LIMIT 1
            """,
            arguments: [uuid, uuid, uuid]
        )
        try db.execute(sql: "DELETE FROM samples WHERE hk_uuid = ?", arguments: [uuid])
        try db.execute(sql: "DELETE FROM heartbeat_series WHERE hk_uuid = ?", arguments: [uuid])
        try db.execute(sql: "DELETE FROM ecg_records WHERE hk_uuid = ?", arguments: [uuid])
        try db.execute(
            sql: """
            INSERT INTO sample_deletions (hk_uuid, type_identifier, start_date, deleted_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(hk_uuid) DO UPDATE SET
                type_identifier = excluded.type_identifier,
                start_date = COALESCE(excluded.start_date, sample_deletions.start_date),
                deleted_at = excluded.deleted_at
            """,
            arguments: [uuid, fallbackType, start, ISO8601Time.string(from: deletedAt)]
        )
    }

    private static func touchAnchor(_ db: Database, typeIdentifier: String, anchor: Data?, syncedAt: Date) throws {
        try db.execute(
            sql: """
            INSERT INTO sync_anchors (type_identifier, anchor_blob, last_sync_at, last_error)
            VALUES (?, ?, ?, NULL)
            ON CONFLICT(type_identifier) DO UPDATE SET
                anchor_blob = COALESCE(excluded.anchor_blob, sync_anchors.anchor_blob),
                last_sync_at = excluded.last_sync_at,
                last_error = NULL
            """,
            arguments: [typeIdentifier, anchor, ISO8601Time.string(from: syncedAt)]
        )
    }

    private static func sample(from row: Row) throws -> SampleDraft {
        let start: String = row["start_date"]
        let end: String = row["end_date"]
        guard let startDate = ISO8601Time.date(from: start), let endDate = ISO8601Time.date(from: end) else {
            throw VitalsError.message("Unreadable sample time.")
        }
        return SampleDraft(
            hkUUID: row["hk_uuid"],
            typeIdentifier: row["type_identifier"],
            start: startDate,
            end: endDate,
            value: row["value"],
            valueText: row["value_text"],
            unit: row["unit"],
            sourceName: row["source_name"],
            sourceBundleID: row["source_bundle_id"],
            deviceName: row["device_name"],
            deviceManufacturer: row["device_manufacturer"],
            deviceModel: row["device_model"],
            deviceHardwareVersion: row["device_hardware_version"],
            deviceSoftwareVersion: row["device_software_version"],
            metadataJSON: row["metadata_json"]
        )
    }

    private static func event(from row: Row) throws -> UserEvent {
        let kindRaw: String = row["kind"]
        guard let kind = UserEventKind(rawValue: kindRaw) else {
            throw VitalsError.message("Unknown stored event kind \(kindRaw).")
        }
        let started: String = row["started_at"]
        let created: String = row["created_at"]
        let updated: String = row["updated_at"]
        guard
            let startedAt = ISO8601Time.date(from: started),
            let createdAt = ISO8601Time.date(from: created),
            let updatedAt = ISO8601Time.date(from: updated)
        else {
            throw VitalsError.message("Unreadable event time.")
        }
        let endedText: String? = row["ended_at"]
        return UserEvent(
            rowID: row["id"],
            clientUUID: row["client_uuid"],
            kind: kind,
            title: row["title"],
            notes: row["notes"],
            severity: row["severity"],
            startedAt: startedAt,
            endedAt: endedText.flatMap(ISO8601Time.date(from:)),
            createdAt: createdAt,
            updatedAt: updatedAt
        )
    }

    static func text(_ row: Row, _ column: String) -> String {
        let value: String? = row[column]
        return value ?? ""
    }

    static func number(_ row: Row, _ column: String) -> String {
        let value: Double? = row[column]
        return NumberText.string(value)
    }
}

public struct DeletionRecord: Sendable, Equatable {
    public var hkUUID: String
    public var typeIdentifier: String
    public var start: Date?
    public var deletedAt: Date

    public init(hkUUID: String, typeIdentifier: String, start: Date?, deletedAt: Date) {
        self.hkUUID = hkUUID
        self.typeIdentifier = typeIdentifier
        self.start = start
        self.deletedAt = deletedAt
    }
}

private enum Schema {
    static let v1 = """
    CREATE TABLE samples (
        hk_uuid TEXT PRIMARY KEY NOT NULL,
        type_identifier TEXT NOT NULL,
        start_date TEXT NOT NULL,
        end_date TEXT NOT NULL,
        value REAL,
        value_text TEXT,
        unit TEXT,
        source_name TEXT,
        source_bundle_id TEXT,
        device_name TEXT,
        device_manufacturer TEXT,
        device_model TEXT,
        device_hardware_version TEXT,
        device_software_version TEXT,
        metadata_json TEXT,
        ingested_at TEXT NOT NULL
    );
    CREATE INDEX idx_samples_type_start ON samples(type_identifier, start_date);

    CREATE TABLE heartbeat_series (
        hk_uuid TEXT PRIMARY KEY NOT NULL,
        start_date TEXT NOT NULL,
        end_date TEXT NOT NULL,
        source_name TEXT,
        source_bundle_id TEXT,
        device_name TEXT,
        device_manufacturer TEXT,
        device_model TEXT,
        device_hardware_version TEXT,
        device_software_version TEXT,
        metadata_json TEXT,
        ingested_at TEXT NOT NULL
    );
    CREATE INDEX idx_heartbeat_series_start ON heartbeat_series(start_date);

    CREATE TABLE heartbeat_beats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        series_hk_uuid TEXT NOT NULL REFERENCES heartbeat_series(hk_uuid) ON DELETE CASCADE,
        time_since_start REAL NOT NULL,
        preceded_by_gap INTEGER NOT NULL,
        rr_interval REAL
    );
    CREATE INDEX idx_heartbeat_beats_series ON heartbeat_beats(series_hk_uuid);

    CREATE TABLE ecg_records (
        hk_uuid TEXT PRIMARY KEY NOT NULL,
        start_date TEXT NOT NULL,
        end_date TEXT NOT NULL,
        classification TEXT NOT NULL,
        average_heart_rate REAL,
        sampling_frequency REAL,
        symptoms_status TEXT,
        source_name TEXT,
        source_bundle_id TEXT,
        device_name TEXT,
        device_manufacturer TEXT,
        device_model TEXT,
        device_hardware_version TEXT,
        device_software_version TEXT,
        metadata_json TEXT,
        ingested_at TEXT NOT NULL
    );
    CREATE INDEX idx_ecg_records_start ON ecg_records(start_date);

    CREATE TABLE ecg_voltages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ecg_hk_uuid TEXT NOT NULL REFERENCES ecg_records(hk_uuid) ON DELETE CASCADE,
        time_since_start REAL NOT NULL,
        voltage REAL NOT NULL
    );
    CREATE INDEX idx_ecg_voltages_ecg ON ecg_voltages(ecg_hk_uuid);

    CREATE TABLE user_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client_uuid TEXT NOT NULL UNIQUE,
        kind TEXT NOT NULL,
        title TEXT NOT NULL,
        notes TEXT,
        severity INTEGER,
        started_at TEXT NOT NULL,
        ended_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX idx_user_events_started ON user_events(started_at);

    CREATE TABLE daily_features (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        day TEXT NOT NULL,
        feature_name TEXT NOT NULL,
        value REAL,
        unit TEXT,
        computed_at TEXT NOT NULL,
        UNIQUE(day, feature_name)
    );

    CREATE TABLE sample_deletions (
        hk_uuid TEXT PRIMARY KEY NOT NULL,
        type_identifier TEXT NOT NULL,
        start_date TEXT,
        deleted_at TEXT NOT NULL
    );

    CREATE TABLE sync_anchors (
        type_identifier TEXT PRIMARY KEY NOT NULL,
        anchor_blob BLOB,
        last_sync_at TEXT,
        last_error TEXT
    );
    """

    static let v2 = """
    CREATE TABLE raw_sensor_sessions (
        session_id TEXT PRIMARY KEY NOT NULL,
        started_at TEXT NOT NULL,
        ended_at TEXT,
        device_name TEXT,
        device_model TEXT,
        hardware_version TEXT,
        software_version TEXT,
        channels_json TEXT NOT NULL,
        activity TEXT,
        imu_source TEXT,
        sample_count INTEGER NOT NULL DEFAULT 0,
        chunk_count INTEGER NOT NULL DEFAULT 0,
        transfer_status TEXT NOT NULL,
        ingested_at TEXT,
        notes TEXT
    );
    CREATE INDEX idx_raw_sessions_start ON raw_sensor_sessions(started_at);

    CREATE TABLE raw_sensor_chunks (
        chunk_id TEXT PRIMARY KEY NOT NULL,
        session_id TEXT NOT NULL REFERENCES raw_sensor_sessions(session_id) ON DELETE CASCADE,
        channel TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        nominal_sample_rate_hz REAL,
        unit TEXT,
        axes TEXT,
        sample_count INTEGER NOT NULL,
        started_at TEXT NOT NULL,
        ended_at TEXT NOT NULL,
        ingested_at TEXT NOT NULL,
        UNIQUE(session_id, channel, sequence)
    );
    CREATE INDEX idx_raw_chunks_session ON raw_sensor_chunks(session_id, channel, sequence);

    CREATE TABLE raw_sensor_samples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id TEXT NOT NULL,
        chunk_id TEXT NOT NULL REFERENCES raw_sensor_chunks(chunk_id) ON DELETE CASCADE,
        channel TEXT NOT NULL,
        timestamp TEXT NOT NULL,
        t_seconds REAL NOT NULL,
        v0 REAL,
        v1 REAL,
        v2 REAL,
        v3 REAL,
        value_text TEXT
    );
    CREATE INDEX idx_raw_samples_session_channel ON raw_sensor_samples(session_id, channel, t_seconds);
    """
}

final class LineWriter {
    private let handle: FileHandle
    private var buffer = Data()
    private static let flushThreshold = 256 * 1024

    init(url: URL, header: [String]) throws {
        _ = FileManager.default.createFile(atPath: url.path, contents: nil)
        handle = try FileHandle(forWritingTo: url)
        buffer.reserveCapacity(Self.flushThreshold + 4096)
        try write(header)
    }

    func write(_ fields: [String]) throws {
        buffer.append(contentsOf: (CSV.line(fields) + "\n").utf8)
        if buffer.count >= Self.flushThreshold {
            try flush()
        }
    }

    private func flush() throws {
        guard !buffer.isEmpty else { return }
        try handle.write(contentsOf: buffer)
        buffer.removeAll(keepingCapacity: true)
    }

    func close() throws {
        try flush()
        try handle.close()
    }
}

