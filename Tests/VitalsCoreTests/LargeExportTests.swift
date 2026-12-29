import XCTest
import GRDB
@testable import VitalsCore

final class LargeExportTests: XCTestCase {
    private static let heart = "HKQuantityTypeIdentifierHeartRate"
    private static let resting = "HKQuantityTypeIdentifierRestingHeartRate"
    private static let sampleRows = 300_000
    private static let voltageRows = 60_000

    private func makeDatabase() throws -> (VitalsDatabase, URL) {
        let dir = URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
            .appendingPathComponent("large-export-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        let database = try VitalsDatabase(path: dir.appendingPathComponent("vitals.sqlite").path)
        let base = ISO8601Time.date(from: "2022-01-01T00:00:00.000Z")!
        try database.queue.write { db in
            let insert = try db.makeStatement(sql: """
            INSERT INTO samples (hk_uuid, type_identifier, start_date, end_date, value, unit, source_name, metadata_json, ingested_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """)
            for i in 0..<Self.sampleRows {
                let start = ISO8601Time.string(from: base.addingTimeInterval(Double(i) * 300))
                let type = i % 10 == 0 ? Self.resting : Self.heart
                try insert.execute(arguments: ["uuid-\(i)", type, start, start, 55.0 + Double(i % 40), "count/min", "Watch", "{\"k\":\"v, \\\"q\\\"\"}", start])
            }
            let ecgStart = ISO8601Time.string(from: base)
            try db.execute(
                sql: "INSERT INTO ecg_records (hk_uuid, start_date, end_date, classification, sampling_frequency, ingested_at) VALUES (?, ?, ?, ?, ?, ?)",
                arguments: ["ecg-1", ecgStart, ecgStart, "sinusRhythm", 512, ecgStart]
            )
            let voltage = try db.makeStatement(sql: "INSERT INTO ecg_voltages (ecg_hk_uuid, time_since_start, voltage) VALUES (?, ?, ?)")
            for i in 0..<Self.voltageRows {
                try voltage.execute(arguments: ["ecg-1", Double(i) / 512.0, Double(i % 1000) / 1_000_000.0])
            }
        }
        return (database, dir)
    }

    static func residentBytes() -> Int? {
        #if os(Linux)
        guard let status = try? String(contentsOfFile: "/proc/self/status", encoding: .utf8) else { return nil }
        for line in status.split(separator: "\n") where line.hasPrefix("VmRSS:") {
            let parts = line.split(separator: " ", omittingEmptySubsequences: true)
            if parts.count >= 2, let kb = Int(parts[1]) { return kb * 1024 }
        }
        #endif
        return nil
    }

    private static func lineCount(_ url: URL) throws -> Int {
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        var lines = 0
        while let chunk = try handle.read(upToCount: 1 << 20), !chunk.isEmpty {
            lines += chunk.reduce(0) { $1 == 0x0A ? $0 + 1 : $0 }
        }
        return lines
    }

    func testLargeExportStreamsWithBoundedMemoryAndMatchingCounts() throws {
        let (database, dir) = try makeDatabase()
        defer { try? FileManager.default.removeItem(at: dir) }
        let parent = dir.appendingPathComponent("out", isDirectory: true)
        try FileManager.default.createDirectory(at: parent, withIntermediateDirectories: true)

        let baseline = Self.residentBytes()
        let sampler = MemorySampler()
        sampler.start()
        let progressCount = Counter()
        let request = ExportRequest(
            typeIdentifiers: [Self.heart, Self.resting, "HKDataTypeIdentifierElectrocardiogram"],
            start: ISO8601Time.date(from: "2005-01-01T00:00:00.000Z")!,
            end: ISO8601Time.date(from: "2030-01-01T00:00:00.000Z")!,
            includeEvents: true,
            includeDailyFeatures: true,
            includeRawWaveforms: false
        )
        let started = Date()
        let result = try Exporter(database: database).export(
            request,
            into: parent,
            cancellation: nil,
            progress: { _ in progressCount.increment() }
        )
        let elapsed = Date().timeIntervalSince(started)
        let peak = sampler.stop()

        let expectedHeart = Self.sampleRows - Self.sampleRows / 10
        let expectedResting = Self.sampleRows / 10
        let byPath = Dictionary(uniqueKeysWithValues: result.files.map { ($0.path, $0.rows) })
        XCTAssertEqual(byPath["samples/\(Self.heart).csv"], expectedHeart)
        XCTAssertEqual(byPath["samples/\(Self.resting).csv"], expectedResting)
        XCTAssertEqual(byPath["series/ecg_voltages.csv"], Self.voltageRows)

        // Files on disk match the reported counts (header line excluded).
        for file in result.files {
            let lines = try Self.lineCount(result.directory.appendingPathComponent(file.path))
            XCTAssertEqual(lines - 1, file.rows, file.path)
        }

        // Manifest counts match.
        let manifestData = try Data(contentsOf: result.directory.appendingPathComponent("manifest.json"))
        let manifest = try XCTUnwrap(JSONSerialization.jsonObject(with: manifestData) as? [String: Any])
        let manifestFiles = try XCTUnwrap(manifest["files"] as? [[String: Any]])
        for entry in manifestFiles {
            let path = try XCTUnwrap(entry["path"] as? String)
            XCTAssertEqual(entry["rows"] as? Int, byPath[path], path)
        }
        XCTAssertEqual(manifestFiles.count, result.files.count)

        // Zip layout: manifest.json plus every file at its relative path, readable by Python.
        let zipData = try Data(contentsOf: result.zipURL)
        XCTAssertEqual([UInt8](zipData.prefix(4)), [0x50, 0x4B, 0x03, 0x04])
        #if os(macOS) || os(Linux)
        try assertZipMatchesDirectory(zip: result.zipURL, directory: result.directory, files: ["manifest.json"] + result.files.map(\.path))
        #endif
        XCTAssertGreaterThan(progressCount.value, 0)
        print("LargeExport: \(Self.sampleRows + Self.voltageRows) rows in \(String(format: "%.1f", elapsed)) s; RSS baseline \(baseline ?? -1) peak \(peak ?? -1)")
        if let baseline, let peak {
            // Streaming keeps memory flat; the old in-memory zip held every CSV plus the archive.
            XCTAssertLessThan(peak - baseline, 150 * 1024 * 1024, "export memory grew by \(peak - baseline) bytes")
        }
    }

    func testStreamingZipMatchesInMemoryZipByteForByte() throws {
        let dir = URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
            .appendingPathComponent("zip-compare-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        var entries: [(name: String, data: Data)] = []
        for (index, name) in ["manifest.json", "samples/a.csv", "series/ecg_voltages.csv", "empty.csv"].enumerated() {
            let size = index == 3 ? 0 : (index + 1) * 700_000 + 13
            var data = Data(count: size)
            for i in 0..<size { data[i] = UInt8((i * 31 + index) % 251) }
            let url = dir.appendingPathComponent(name.replacingOccurrences(of: "/", with: "_"))
            try data.write(to: url)
            entries.append((name, data))
        }
        let oldURL = dir.appendingPathComponent("old.zip")
        let newURL = dir.appendingPathComponent("new.zip")
        try ZipStore.write(files: entries, to: oldURL)
        let diskEntries = entries.map { (name: $0.name, url: dir.appendingPathComponent($0.name.replacingOccurrences(of: "/", with: "_"))) }
        try ZipStore.writeArchive(entries: diskEntries, to: newURL)
        XCTAssertEqual(try Data(contentsOf: oldURL), try Data(contentsOf: newURL))
    }

    func testCancelledExportThrowsAndLeavesNoPartialOutput() throws {
        let (database, dir) = try makeDatabase()
        defer { try? FileManager.default.removeItem(at: dir) }
        let parent = dir.appendingPathComponent("cancel", isDirectory: true)
        try FileManager.default.createDirectory(at: parent, withIntermediateDirectories: true)
        let cancellation = ExportCancellation()
        let request = ExportRequest(
            typeIdentifiers: [Self.heart],
            start: ISO8601Time.date(from: "2005-01-01T00:00:00.000Z")!,
            end: ISO8601Time.date(from: "2030-01-01T00:00:00.000Z")!
        )
        XCTAssertThrowsError(try Exporter(database: database).export(
            request,
            into: parent,
            cancellation: cancellation,
            progress: { _ in cancellation.cancel() }
        )) { error in
            XCTAssertEqual(error as? ExportError, .cancelled)
        }
        let leftovers = try FileManager.default.contentsOfDirectory(atPath: parent.path)
        XCTAssertTrue(leftovers.isEmpty, "\(leftovers)")
    }

    #if os(macOS) || os(Linux)
    private func assertZipMatchesDirectory(zip: URL, directory: URL, files: [String]) throws {
        let python = ["/usr/bin/python3", "/usr/local/bin/python3"].first { FileManager.default.isExecutableFile(atPath: $0) }
        try XCTSkipIf(python == nil, "python3 is not installed")
        let process = Process()
        process.executableURL = URL(fileURLWithPath: python!)
        process.arguments = [
            "-c",
            """
            import sys, zipfile, os
            zip_path, root = sys.argv[1], sys.argv[2]
            expected = sys.argv[3:]
            with zipfile.ZipFile(zip_path) as zf:
                bad = zf.testzip()
                assert bad is None, bad
                names = zf.namelist()
                assert names == expected, (names, expected)
                for name in names:
                    with open(os.path.join(root, name), "rb") as f:
                        assert zf.read(name) == f.read(), name
            """,
            zip.path,
            directory.path,
        ] + files
        let pipe = Pipe()
        process.standardError = pipe
        try process.run()
        process.waitUntilExit()
        let error = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        XCTAssertEqual(process.terminationStatus, 0, error)
    }
    #endif
}

private final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var count = 0
    func increment() { lock.lock(); count += 1; lock.unlock() }
    var value: Int { lock.lock(); defer { lock.unlock() }; return count }
}

/// Samples resident memory on a background thread and records the peak.
private final class MemorySampler: @unchecked Sendable {
    private let lock = NSLock()
    private var peak: Int?
    private var running = false

    func start() {
        lock.lock(); running = true; lock.unlock()
        Thread.detachNewThread { [self] in
            while true {
                lock.lock()
                let go = running
                if let rss = LargeExportTests.residentBytes() { peak = max(peak ?? 0, rss) }
                lock.unlock()
                if !go { break }
                Thread.sleep(forTimeInterval: 0.05)
            }
        }
    }

    func stop() -> Int? {
        lock.lock(); running = false; let value = peak; lock.unlock()
        return value
    }
}
