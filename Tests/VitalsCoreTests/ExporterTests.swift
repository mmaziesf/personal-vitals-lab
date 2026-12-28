import XCTest
@testable import VitalsCore

final class ExporterTests: XCTestCase {
    func testExportFiltersByTypeAndDateAndQuotesMetadata() async throws {
        let database = try VitalsDatabase.inMemory()
        let heart = "HKQuantityTypeIdentifierRestingHeartRate"
        let spo2 = "HKQuantityTypeIdentifierOxygenSaturation"
        let inside = ISO8601Time.date(from: "2024-02-10T08:00:00.000Z")!
        let outside = ISO8601Time.date(from: "2023-01-01T00:00:00.000Z")!
        let metadata = try XCTUnwrap(try MetadataJSON.string(from: ["note": .string("a, \"b\"")]))
        try database.apply(
            batch: IngestBatch(
                samples: [
                    SampleDraft(hkUUID: "in", typeIdentifier: heart, start: inside, end: inside, value: 54, unit: "count/min"),
                    SampleDraft(hkUUID: "out", typeIdentifier: heart, start: outside, end: outside, value: 99, unit: "count/min"),
                    SampleDraft(hkUUID: "o2", typeIdentifier: spo2, start: inside, end: inside, value: 97, unit: "%", metadataJSON: metadata),
                ],
                newAnchor: Data([1]),
                exhausted: true
            ),
            typeIdentifier: heart,
            syncedAt: inside
        )
        let eventStart = ISO8601Time.date(from: "2024-02-11T09:00:00.000Z")!
        _ = try database.save(event: UserEvent(
            clientUUID: "event-1",
            kind: .illness,
            title: "Cold, mild",
            notes: "day 2",
            severity: 3,
            startedAt: eventStart,
            createdAt: eventStart,
            updatedAt: eventStart
        ))
        try database.upsertDailyFeature(DailyFeature(
            day: "2024-02-10",
            featureName: "resting_hr_mean",
            value: 54,
            unit: "count/min",
            computedAt: inside
        ))
        try database.apply(
            batch: IngestBatch(deletedUUIDs: ["in"], newAnchor: Data([2]), exhausted: true),
            typeIdentifier: heart,
            syncedAt: ISO8601Time.date(from: "2024-02-12T00:00:00.000Z")!
        )

        let parent = URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
            .appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: parent, withIntermediateDirectories: true)
        let result = try Exporter(database: database).export(
            ExportRequest(
                typeIdentifiers: [heart, spo2],
                start: ISO8601Time.date(from: "2024-02-01T00:00:00.000Z")!,
                end: ISO8601Time.date(from: "2024-02-28T23:59:59.000Z")!
            ),
            into: parent,
            now: ISO8601Time.date(from: "2024-03-01T00:00:00.000Z")!
        )
        let heartCSV = try String(contentsOf: result.directory.appendingPathComponent("samples/\(heart).csv"), encoding: .utf8)
        XCTAssertTrue(heartCSV.contains("hk_uuid,type_identifier,start"))
        XCTAssertFalse(heartCSV.contains("out"))
        XCTAssertFalse(heartCSV.contains(",in,"))
        let spo2CSV = try String(contentsOf: result.directory.appendingPathComponent("samples/\(spo2).csv"), encoding: .utf8)
        XCTAssertTrue(spo2CSV.contains("o2"))
        XCTAssertTrue(spo2CSV.contains("97"))
        let parsed = CSVTable.parse(spo2CSV)
        XCTAssertEqual(parsed.count, 2, spo2CSV)
        XCTAssertEqual(parsed[1].last, metadata, spo2CSV)
        let events = try String(contentsOf: result.directory.appendingPathComponent("user_events.csv"), encoding: .utf8)
        XCTAssertTrue(events.contains("\"Cold, mild\""))
        XCTAssertTrue(events.contains("illness"))
        let features = try String(contentsOf: result.directory.appendingPathComponent("daily_features.csv"), encoding: .utf8)
        XCTAssertTrue(features.contains("resting_hr_mean"))
        let deletions = try String(contentsOf: result.directory.appendingPathComponent("deletions.csv"), encoding: .utf8)
        XCTAssertTrue(deletions.contains("in"))
        let manifest = try String(contentsOf: result.directory.appendingPathComponent("manifest.json"), encoding: .utf8)
        XCTAssertTrue(manifest.contains("PersonalVitalsLab"))
        XCTAssertTrue(FileManager.default.fileExists(atPath: result.zipURL.path))
        let zip = try Data(contentsOf: result.zipURL)
        XCTAssertEqual([UInt8](zip.prefix(4)), [0x50, 0x4B, 0x03, 0x04])
        #if os(macOS) || os(Linux)
        try assertPythonCanRead(zip: result.zipURL)
        #endif
        XCTAssertThrowsError(try Exporter(database: database).export(
            ExportRequest(typeIdentifiers: [heart], start: inside, end: outside),
            into: parent
        ))
    }

    #if os(macOS) || os(Linux)
    private func assertPythonCanRead(zip url: URL) throws {
        let python = ["/usr/bin/python3", "/usr/local/bin/python3"].first {
            FileManager.default.isExecutableFile(atPath: $0)
        }
        try XCTSkipIf(python == nil, "python3 is not installed")
        let process = Process()
        process.executableURL = URL(fileURLWithPath: python!)
        process.arguments = [
            "-c",
            """
            import sys, zipfile
            with zipfile.ZipFile(sys.argv[1]) as zf:
                bad = zf.testzip()
                assert bad is None, bad
                names = set(zf.namelist())
                assert "manifest.json" in names
                manifest = zf.read("manifest.json")
                assert b"PersonalVitalsLab" in manifest
            """,
            url.path,
        ]
        let pipe = Pipe()
        process.standardError = pipe
        try process.run()
        process.waitUntilExit()
        let error = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        XCTAssertEqual(process.terminationStatus, 0, error)
    }
    #endif
}

enum CSVTable {
    static func parse(_ text: String) -> [[String]] {
        var rows: [[String]] = []
        var row: [String] = []
        var field = ""
        var quoted = false
        var index = text.startIndex
        while index < text.endIndex {
            let character = text[index]
            if quoted {
                if character == "\"" {
                    let next = text.index(after: index)
                    if next < text.endIndex && text[next] == "\"" {
                        field.append("\"")
                        index = text.index(after: next)
                        continue
                    }
                    quoted = false
                } else {
                    field.append(character)
                }
            } else if character == "\"" && field.isEmpty {
                quoted = true
            } else if character == "," {
                row.append(field)
                field = ""
            } else if character == "\n" {
                row.append(field)
                rows.append(row)
                row = []
                field = ""
            } else if character != "\r" {
                field.append(character)
            }
            index = text.index(after: index)
        }
        if !field.isEmpty || !row.isEmpty {
            row.append(field)
            rows.append(row)
        }
        return rows
    }
}
