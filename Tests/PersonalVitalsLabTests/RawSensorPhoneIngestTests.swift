import XCTest
@testable import VitalsCore

/// Compiled by the iOS `PersonalVitalsLabTests` target. The same ingest path
/// runs on Linux through `VitalsCoreTests`; this file keeps the phone-side
/// transfer contract covered when `xcodebuild test` runs on a simulator.
final class RawSensorPhoneIngestTests: XCTestCase {
    func testPhoneIngestsTransferredChunkFileOnce() throws {
        let database = try VitalsDatabase.inMemory()
        let start = ISO8601Time.date(from: "2026-05-01T09:00:00.000Z")!
        let session = RawSensorSessionManifest(
            sessionID: "watch-session",
            startedAt: start,
            endedAt: start.addingTimeInterval(3),
            deviceName: "Apple Watch",
            deviceModel: "Watch",
            hardwareVersion: "Watch7,1",
            softwareVersion: "11.0",
            channels: [RawSensorChannel.gyroscope.rawValue],
            activity: "walking",
            imuSource: "motionManager",
            sampleCount: 1,
            chunkCount: 1,
            notes: nil
        )
        let chunk = RawSensorChunk(
            chunkID: "watch-chunk",
            sessionID: "watch-session",
            channel: RawSensorChannel.gyroscope.rawValue,
            sequence: 0,
            nominalSampleRateHz: 100,
            unit: "rad/s",
            axes: "x,y,z",
            samples: [
                RawSensorSample(timestamp: start, tSeconds: 0, values: [0.1, 0.2, 0.3]),
            ]
        )
        let sessionData = try RawSensorSessionCodec.encode(session)
        let chunkData = try RawSensorChunkCodec.encode(chunk)
        try RawSensorIngest.ingestFile(
            data: sessionData,
            metadata: RawSensorTransfer.fileMetadata(kind: .session, sessionID: session.sessionID, chunkID: nil),
            into: database,
            ingestedAt: start
        )
        try RawSensorIngest.ingestFile(
            data: chunkData,
            metadata: RawSensorTransfer.fileMetadata(kind: .chunk, sessionID: session.sessionID, chunkID: chunk.chunkID),
            into: database,
            ingestedAt: start
        )
        try RawSensorIngest.ingestFile(
            data: chunkData,
            metadata: RawSensorTransfer.fileMetadata(kind: .chunk, sessionID: session.sessionID, chunkID: chunk.chunkID),
            into: database,
            ingestedAt: start.addingTimeInterval(5)
        )
        let stored = try XCTUnwrap(try database.rawSensorSessions().first)
        XCTAssertEqual(stored.sessionID, "watch-session")
        XCTAssertEqual(stored.sampleCount, 1)
        XCTAssertEqual(try database.rawSensorSampleCount(sessionID: "watch-session"), 1)
    }
}
