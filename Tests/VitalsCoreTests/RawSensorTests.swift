import XCTest
@testable import VitalsCore

final class RawSensorTests: XCTestCase {
    private func date(_ text: String) -> Date {
        ISO8601Time.date(from: text)!
    }

    func testChunkCodecRoundTripAndRejectsUnknownFormat() throws {
        let start = date("2026-04-01T12:00:00.000Z")
        let chunk = RawSensorChunk(
            chunkID: "chunk-1",
            sessionID: "session-1",
            channel: RawSensorChannel.accelerometer.rawValue,
            sequence: 0,
            nominalSampleRateHz: 800,
            unit: "g",
            axes: "x,y,z",
            samples: [
                RawSensorSample(timestamp: start, tSeconds: 0, values: [0.01, -0.02, 1.0]),
                RawSensorSample(timestamp: start.addingTimeInterval(0.00125), tSeconds: 0.00125, values: [0.02, -0.01, 0.99]),
            ]
        )
        let data = try RawSensorChunkCodec.encode(chunk)
        let decoded = try RawSensorChunkCodec.decode(data)
        XCTAssertEqual(decoded.chunkID, chunk.chunkID)
        XCTAssertEqual(decoded.samples.count, 2)
        XCTAssertEqual(decoded.samples[1].tSeconds, 0.00125, accuracy: 1e-12)
        XCTAssertEqual(decoded.samples[1].timestamp.timeIntervalSince1970, chunk.samples[1].timestamp.timeIntervalSince1970, accuracy: 1e-9)
        XCTAssertEqual(decoded.samples[1].values, chunk.samples[1].values)
        XCTAssertThrowsError(try RawSensorChunkCodec.decode(Data("{\"format\":\"nope\"}".utf8)))
    }

    func testSessionManifestRoundTrip() throws {
        let start = date("2026-04-01T12:00:00.000Z")
        let manifest = RawSensorSessionManifest(
            sessionID: "session-1",
            startedAt: start,
            endedAt: start.addingTimeInterval(12),
            deviceName: "Apple Watch",
            deviceModel: "Watch",
            hardwareVersion: "Watch7,1",
            softwareVersion: "11.0",
            channels: [RawSensorChannel.accelerometer.rawValue, RawSensorChannel.heartRate.rawValue],
            activity: "running",
            imuSource: "batched",
            sampleCount: 10,
            chunkCount: 2,
            notes: "lab"
        )
        let data = try RawSensorSessionCodec.encode(manifest)
        XCTAssertEqual(try RawSensorSessionCodec.decode(data), manifest)
    }

    func testMotionTimestampUsesUptimeAnchor() {
        let wall = date("2026-04-01T12:00:10.000Z")
        let converted = RawSensorTime.wallClock(motionTimestamp: 110, uptime: 100, now: wall)
        XCTAssertEqual(converted.timeIntervalSince(wall), 10, accuracy: 0.000_1)
    }

    func testIngestIsIdempotentAndCountsSamples() throws {
        let database = try VitalsDatabase.inMemory()
        let start = date("2026-04-01T12:00:00.000Z")
        let session = RawSensorSessionManifest(
            sessionID: "session-1",
            startedAt: start,
            endedAt: start.addingTimeInterval(2),
            deviceName: "Watch",
            deviceModel: "Watch",
            hardwareVersion: nil,
            softwareVersion: nil,
            channels: [RawSensorChannel.accelerometer.rawValue],
            activity: "other",
            imuSource: "motionManager",
            sampleCount: 2,
            chunkCount: 1,
            notes: nil
        )
        try database.ingestRawSession(session, ingestedAt: start)
        let chunk = RawSensorChunk(
            chunkID: "chunk-1",
            sessionID: "session-1",
            channel: RawSensorChannel.accelerometer.rawValue,
            sequence: 0,
            nominalSampleRateHz: 100,
            unit: "g",
            axes: "x,y,z",
            samples: [
                RawSensorSample(timestamp: start, tSeconds: 0, values: [0, 0, 1]),
                RawSensorSample(timestamp: start.addingTimeInterval(0.01), tSeconds: 0.01, values: [0.1, 0, 0.9]),
            ]
        )
        try database.ingestRawChunk(chunk, ingestedAt: start)
        try database.ingestRawChunk(chunk, ingestedAt: start.addingTimeInterval(1))
        try database.ingestRawSession(session, ingestedAt: start.addingTimeInterval(1))

        let sessions = try database.rawSensorSessions()
        XCTAssertEqual(sessions.count, 1)
        XCTAssertEqual(sessions[0].sampleCount, 2)
        XCTAssertEqual(sessions[0].chunkCount, 1)
        XCTAssertEqual(try database.rawSensorSampleCount(sessionID: "session-1"), 2)
        XCTAssertEqual(try database.rawSensorChunks(sessionID: "session-1").count, 1)
    }

    func testIngestRejectsEmptyIDsAndUnknownChannel() throws {
        let database = try VitalsDatabase.inMemory()
        let start = date("2026-04-01T12:00:00.000Z")
        XCTAssertThrowsError(try database.ingestRawSession(
            RawSensorSessionManifest(
                sessionID: "",
                startedAt: start,
                endedAt: nil,
                deviceName: nil,
                deviceModel: nil,
                hardwareVersion: nil,
                softwareVersion: nil,
                channels: [],
                activity: nil,
                imuSource: nil,
                sampleCount: 0,
                chunkCount: 0,
                notes: nil
            ),
            ingestedAt: start
        ))
        try database.ingestRawSession(
            RawSensorSessionManifest(
                sessionID: "session-1",
                startedAt: start,
                endedAt: nil,
                deviceName: nil,
                deviceModel: nil,
                hardwareVersion: nil,
                softwareVersion: nil,
                channels: ["accelerometer"],
                activity: nil,
                imuSource: nil,
                sampleCount: 0,
                chunkCount: 0,
                notes: nil
            ),
            ingestedAt: start
        )
        XCTAssertThrowsError(try database.ingestRawChunk(
            RawSensorChunk(
                chunkID: "c",
                sessionID: "session-1",
                channel: "not-a-channel",
                sequence: 0,
                nominalSampleRateHz: 1,
                unit: nil,
                axes: nil,
                samples: [RawSensorSample(timestamp: start, tSeconds: 0, values: [1])]
            ),
            ingestedAt: start
        ))
    }

    func testExportIncludesRawWaveformsInRange() throws {
        let database = try VitalsDatabase.inMemory()
        let inside = date("2026-04-02T08:00:00.000Z")
        let outside = date("2026-03-01T08:00:00.000Z")
        try database.ingestRawSession(
            RawSensorSessionManifest(
                sessionID: "in",
                startedAt: inside,
                endedAt: inside.addingTimeInterval(1),
                deviceName: "Watch",
                deviceModel: "Watch",
                hardwareVersion: nil,
                softwareVersion: nil,
                channels: ["altimeter"],
                activity: "other",
                imuSource: nil,
                sampleCount: 1,
                chunkCount: 1,
                notes: nil
            ),
            ingestedAt: inside
        )
        try database.ingestRawChunk(
            RawSensorChunk(
                chunkID: "in-chunk",
                sessionID: "in",
                channel: RawSensorChannel.altimeter.rawValue,
                sequence: 0,
                nominalSampleRateHz: 1,
                unit: "kPa,m",
                axes: "pressure,relativeAltitude",
                samples: [RawSensorSample(timestamp: inside, tSeconds: 0, values: [101.3, 0.2])]
            ),
            ingestedAt: inside
        )
        try database.ingestRawSession(
            RawSensorSessionManifest(
                sessionID: "out",
                startedAt: outside,
                endedAt: outside.addingTimeInterval(1),
                deviceName: nil,
                deviceModel: nil,
                hardwareVersion: nil,
                softwareVersion: nil,
                channels: ["altimeter"],
                activity: nil,
                imuSource: nil,
                sampleCount: 1,
                chunkCount: 1,
                notes: nil
            ),
            ingestedAt: outside
        )
        try database.ingestRawChunk(
            RawSensorChunk(
                chunkID: "out-chunk",
                sessionID: "out",
                channel: RawSensorChannel.altimeter.rawValue,
                sequence: 0,
                nominalSampleRateHz: 1,
                unit: "kPa,m",
                axes: "pressure,relativeAltitude",
                samples: [RawSensorSample(timestamp: outside, tSeconds: 0, values: [100, 0])]
            ),
            ingestedAt: outside
        )

        let parent = URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
            .appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: parent, withIntermediateDirectories: true)
        let result = try Exporter(database: database).export(
            ExportRequest(
                typeIdentifiers: [],
                start: date("2026-04-01T00:00:00.000Z"),
                end: date("2026-04-30T23:59:59.000Z"),
                includeEvents: false,
                includeDailyFeatures: false,
                includeRawWaveforms: true
            ),
            into: parent,
            now: date("2026-05-01T00:00:00.000Z")
        )
        let sessions = try String(contentsOf: result.directory.appendingPathComponent("raw/sessions.csv"), encoding: .utf8)
        XCTAssertTrue(sessions.contains("in"))
        XCTAssertFalse(sessions.contains(",out,"))
        XCTAssertFalse(sessions.contains("\nout,"))
        let samples = try String(contentsOf: result.directory.appendingPathComponent("raw/samples.csv"), encoding: .utf8)
        XCTAssertTrue(samples.contains("101.3"))
        XCTAssertFalse(samples.contains("out-chunk"))
        let manifest = try String(contentsOf: result.directory.appendingPathComponent("manifest.json"), encoding: .utf8)
        XCTAssertTrue(manifest.contains("raw/sessions.csv"))
        XCTAssertTrue(manifest.contains("raw/samples.csv"))
        XCTAssertTrue(result.files.contains(where: { $0.path == "raw/chunks.csv" }))
    }

    func testTransferFileMetadataRoundTrip() throws {
        let metadata = RawSensorTransfer.fileMetadata(
            kind: .chunk,
            sessionID: "session-1",
            chunkID: "chunk-1"
        )
        let parsed = try RawSensorTransfer.parseMetadata(metadata)
        XCTAssertEqual(parsed.kind, .chunk)
        XCTAssertEqual(parsed.sessionID, "session-1")
        XCTAssertEqual(parsed.chunkID, "chunk-1")
        XCTAssertThrowsError(try RawSensorTransfer.parseMetadata(["kind": "nope"]))
    }

    func testChannelCatalogIsUniqueAndDocumentsNominalRates() {
        let ids = RawSensorChannel.allCases.map(\.rawValue)
        XCTAssertEqual(Set(ids).count, ids.count)
        XCTAssertEqual(RawSensorChannel.accelerometer.nominalSampleRateHz, 800)
        XCTAssertEqual(RawSensorChannel.gyroscope.nominalSampleRateHz, 100)
        XCTAssertEqual(RawSensorChannel.altimeter.unit, "kPa,m")
        XCTAssertTrue(RawSensorChannel.known(RawSensorChannel.heartRate.rawValue))
        XCTAssertFalse(RawSensorChannel.known("ppg"))
    }
}
