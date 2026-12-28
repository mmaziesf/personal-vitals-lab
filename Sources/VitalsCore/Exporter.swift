import Foundation

public struct ExportRequest: Sendable, Equatable {
    public var typeIdentifiers: [String]
    public var start: Date
    public var end: Date
    public var includeEvents: Bool
    public var includeDailyFeatures: Bool
    public var includeRawWaveforms: Bool

    public init(
        typeIdentifiers: [String],
        start: Date,
        end: Date,
        includeEvents: Bool = true,
        includeDailyFeatures: Bool = true,
        includeRawWaveforms: Bool = true
    ) {
        self.typeIdentifiers = typeIdentifiers
        self.start = start
        self.end = end
        self.includeEvents = includeEvents
        self.includeDailyFeatures = includeDailyFeatures
        self.includeRawWaveforms = includeRawWaveforms
    }
}

public struct ExportFile: Sendable, Equatable {
    public var path: String
    public var rows: Int

    public init(path: String, rows: Int) {
        self.path = path
        self.rows = rows
    }
}

public struct ExportResult: Sendable, Equatable {
    public var directory: URL
    public var zipURL: URL
    public var files: [ExportFile]

    public init(directory: URL, zipURL: URL, files: [ExportFile]) {
        self.directory = directory
        self.zipURL = zipURL
        self.files = files
    }
}

/// Writes one CSV per selected type, plus events, daily features, deletions, and a JSON manifest.
/// The share sheet receives the zip. Parquet is intentionally not used: there is no small
/// pure-Swift writer, and CSV loads in pandas without a native extension.
public struct Exporter: Sendable {
    private let database: VitalsDatabase

    public init(database: VitalsDatabase) {
        self.database = database
    }

    public func export(_ request: ExportRequest, into parentDirectory: URL, now: Date = Date()) throws -> ExportResult {
        guard request.end >= request.start else {
            throw VitalsError.endBeforeStart
        }
        let stamp = ISO8601Time.string(from: now)
            .replacingOccurrences(of: ":", with: "")
            .replacingOccurrences(of: "-", with: "")
        let folderName = "PersonalVitalsExport-\(stamp)"
        let directory = parentDirectory.appendingPathComponent(folderName, isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let samplesDir = directory.appendingPathComponent("samples", isDirectory: true)
        let seriesDir = directory.appendingPathComponent("series", isDirectory: true)
        let rawDir = directory.appendingPathComponent("raw", isDirectory: true)
        try FileManager.default.createDirectory(at: samplesDir, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: seriesDir, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: rawDir, withIntermediateDirectories: true)

        var files: [ExportFile] = []
        let selected = request.typeIdentifiers
        for identifier in selected {
            guard let descriptor = VitalCatalog.descriptor(for: identifier) ?? adHoc(identifier) else {
                continue
            }
            switch descriptor.kind {
            case .quantity, .category, .workout:
                let url = samplesDir.appendingPathComponent("\(identifier).csv")
                let rows = try database.writeSamplesCSV(
                    typeIdentifier: identifier,
                    from: request.start,
                    through: request.end,
                    to: url
                )
                files.append(ExportFile(path: "samples/\(identifier).csv", rows: rows))
            case .heartbeatSeries:
                let seriesURL = seriesDir.appendingPathComponent("heartbeat_series.csv")
                let beatsURL = seriesDir.appendingPathComponent("heartbeat_beats.csv")
                let seriesRows = try database.writeHeartbeatSeriesCSV(from: request.start, through: request.end, to: seriesURL)
                let beatRows = try database.writeHeartbeatBeatsCSV(from: request.start, through: request.end, to: beatsURL)
                files.append(ExportFile(path: "series/heartbeat_series.csv", rows: seriesRows))
                files.append(ExportFile(path: "series/heartbeat_beats.csv", rows: beatRows))
            case .electrocardiogram:
                let recordsURL = seriesDir.appendingPathComponent("ecg_records.csv")
                let voltagesURL = seriesDir.appendingPathComponent("ecg_voltages.csv")
                let recordRows = try database.writeECGRecordsCSV(from: request.start, through: request.end, to: recordsURL)
                let voltageRows = try database.writeECGVoltagesCSV(from: request.start, through: request.end, to: voltagesURL)
                files.append(ExportFile(path: "series/ecg_records.csv", rows: recordRows))
                files.append(ExportFile(path: "series/ecg_voltages.csv", rows: voltageRows))
            }
        }

        if request.includeEvents {
            let url = directory.appendingPathComponent("user_events.csv")
            let rows = try database.writeEventsCSV(from: request.start, through: request.end, to: url)
            files.append(ExportFile(path: "user_events.csv", rows: rows))
        }
        if request.includeDailyFeatures {
            let url = directory.appendingPathComponent("daily_features.csv")
            let rows = try database.writeDailyFeaturesCSV(from: request.start, through: request.end, to: url)
            files.append(ExportFile(path: "daily_features.csv", rows: rows))
        }
        if request.includeRawWaveforms {
            let sessionsURL = rawDir.appendingPathComponent("sessions.csv")
            let chunksURL = rawDir.appendingPathComponent("chunks.csv")
            let samplesURL = rawDir.appendingPathComponent("samples.csv")
            let sessionRows = try database.writeRawSessionsCSV(from: request.start, through: request.end, to: sessionsURL)
            let chunkRows = try database.writeRawChunksCSV(from: request.start, through: request.end, to: chunksURL)
            let sampleRows = try database.writeRawSamplesCSV(from: request.start, through: request.end, to: samplesURL)
            files.append(ExportFile(path: "raw/sessions.csv", rows: sessionRows))
            files.append(ExportFile(path: "raw/chunks.csv", rows: chunkRows))
            files.append(ExportFile(path: "raw/samples.csv", rows: sampleRows))
        }
        let deletionsURL = directory.appendingPathComponent("deletions.csv")
        let deletionRows = try database.writeDeletionsCSV(
            typeIdentifiers: selected,
            from: request.start,
            through: request.end,
            to: deletionsURL
        )
        files.append(ExportFile(path: "deletions.csv", rows: deletionRows))

        let manifest = Manifest(
            app: "PersonalVitalsLab",
            phase: 2,
            exportedAt: ISO8601Time.string(from: now),
            rangeStart: ISO8601Time.string(from: request.start),
            rangeEnd: ISO8601Time.string(from: request.end),
            timestampTimeZone: "UTC",
            note: "Sample rows are included when their start instant falls in the range. Raw waveform sessions are included when the session start falls in the range. Percent values are stored on a 0-100 scale. This export is personal research data, not a medical record.",
            files: files.map { ManifestFile(path: $0.path, rows: $0.rows) }
        )
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
        let manifestData = try encoder.encode(manifest)
        let manifestURL = directory.appendingPathComponent("manifest.json")
        try manifestData.write(to: manifestURL, options: .atomic)

        var zipEntries: [(name: String, data: Data)] = [("manifest.json", manifestData)]
        for file in files {
            let url = directory.appendingPathComponent(file.path)
            let data = try Data(contentsOf: url)
            zipEntries.append((file.path, data))
        }
        let zipURL = parentDirectory.appendingPathComponent("\(folderName).zip")
        try ZipStore.write(files: zipEntries, to: zipURL)
        return ExportResult(directory: directory, zipURL: zipURL, files: files)
    }

    /// Keeps a type the caller asked for even if it is not in the built-in catalog.
    private func adHoc(_ identifier: String) -> VitalTypeDescriptor? {
        guard !identifier.isEmpty else { return nil }
        return VitalTypeDescriptor(identifier: identifier, displayName: identifier, kind: .quantity, unit: nil)
    }
}

private struct Manifest: Encodable {
    var app: String
    var phase: Int
    var exportedAt: String
    var rangeStart: String
    var rangeEnd: String
    var timestampTimeZone: String
    var note: String
    var files: [ManifestFile]
}

private struct ManifestFile: Encodable {
    var path: String
    var rows: Int
}
