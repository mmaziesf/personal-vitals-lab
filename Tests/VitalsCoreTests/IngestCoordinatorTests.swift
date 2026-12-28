import XCTest
@testable import VitalsCore

final class IngestCoordinatorTests: XCTestCase {
    func testBackfillThenIncrementalDeletion() async throws {
        let database = try VitalsDatabase.inMemory()
        let type = VitalCatalog.descriptor(for: "HKQuantityTypeIdentifierOxygenSaturation")!
        let start = ISO8601Time.date(from: "2024-04-01T00:00:00.000Z")!
        let later = ISO8601Time.date(from: "2024-04-02T00:00:00.000Z")!
        let source = FakeSource(pages: [
            type.identifier: [
                IngestBatch(
                    samples: [SampleDraft(hkUUID: "o2-1", typeIdentifier: type.identifier, start: start, end: start, value: 97, unit: "%")],
                    newAnchor: Data("a".utf8),
                    exhausted: false
                ),
                IngestBatch(
                    samples: [SampleDraft(hkUUID: "o2-2", typeIdentifier: type.identifier, start: later, end: later, value: 98, unit: "%")],
                    newAnchor: Data("b".utf8),
                    exhausted: true
                ),
                IngestBatch(
                    deletedUUIDs: ["o2-1"],
                    newAnchor: Data("c".utf8),
                    exhausted: true
                ),
            ],
        ])
        let coordinator = IngestCoordinator(database: database, source: source, now: { start })
        let first = await coordinator.sync(types: [type])
        XCTAssertEqual(first.first?.sampleCount, 2)
        XCTAssertEqual(first.first?.lastSampleStart, later)
        XCTAssertEqual(try database.anchorBlob(for: type.identifier), Data("b".utf8))
        let second = await coordinator.sync(types: [type])
        XCTAssertEqual(second.first?.sampleCount, 1)
        XCTAssertEqual(try database.samples(typeIdentifier: type.identifier).map(\.hkUUID), ["o2-2"])
        XCTAssertEqual(try database.deletions().map(\.hkUUID), ["o2-1"])
        XCTAssertEqual(source.anchorsSeen, [nil, Data("a".utf8), Data("b".utf8)])
    }

    func testStalledAnchorIsRecorded() async throws {
        let database = try VitalsDatabase.inMemory()
        let type = VitalCatalog.descriptor(for: "HKQuantityTypeIdentifierHeartRate")!
        let source = StuckAnchorSource(
            batch: IngestBatch(
                samples: [SampleDraft(hkUUID: "h", typeIdentifier: type.identifier, start: Date(timeIntervalSince1970: 10), end: Date(timeIntervalSince1970: 10), value: 70, unit: "count/min")],
                newAnchor: Data("same".utf8),
                exhausted: false
            )
        )
        let coordinator = IngestCoordinator(database: database, source: source)
        let reports = await coordinator.sync(types: [type])
        XCTAssertEqual(reports.first?.sampleCount, 1)
        XCTAssertTrue(reports.first?.lastError?.contains("did not advance") == true)
        XCTAssertEqual(try database.anchorBlob(for: type.identifier), Data("same".utf8))
    }

    func testSeriesPageIsStoredThroughTheCoordinator() async throws {
        let database = try VitalsDatabase.inMemory()
        let type = VitalCatalog.descriptor(for: VitalCatalog.heartbeatSeriesIdentifier)!
        let start = ISO8601Time.date(from: "2024-04-04T00:00:00.000Z")!
        let source = FakeSource(pages: [
            type.identifier: [
                IngestBatch(
                    heartbeatSeries: [
                        HeartbeatSeriesDraft(
                            hkUUID: "s",
                            start: start,
                            end: start,
                            beats: [
                                HeartbeatBeatDraft(timeSinceStart: 0, precededByGap: false),
                                HeartbeatBeatDraft(timeSinceStart: 1, precededByGap: false),
                            ]
                        ),
                    ],
                    newAnchor: Data("series".utf8),
                    exhausted: true
                ),
            ],
        ])
        let coordinator = IngestCoordinator(database: database, source: source)
        _ = await coordinator.sync(types: [type])
        XCTAssertEqual(try database.beats(seriesUUID: "s").map(\.rrInterval), [nil, 1])
    }
}

final class StuckAnchorSource: HealthIngestSource, @unchecked Sendable {
    private let batch: IngestBatch

    init(batch: IngestBatch) {
        self.batch = batch
    }

    func fetchNext(typeIdentifier: String, anchor: Data?) async throws -> IngestBatch {
        batch
    }
}

final class FakeSource: HealthIngestSource, @unchecked Sendable {
    private let lock = NSLock()
    private var pages: [String: [IngestBatch]]
    private(set) var anchorsSeen: [Data?] = []

    init(pages: [String: [IngestBatch]]) {
        self.pages = pages
    }

    func fetchNext(typeIdentifier: String, anchor: Data?) async throws -> IngestBatch {
        nextBatch(typeIdentifier: typeIdentifier, anchor: anchor)
    }

    private func nextBatch(typeIdentifier: String, anchor: Data?) -> IngestBatch {
        lock.lock()
        defer { lock.unlock() }
        anchorsSeen.append(anchor)
        guard var remaining = pages[typeIdentifier], !remaining.isEmpty else {
            return IngestBatch(newAnchor: anchor, exhausted: true)
        }
        let next = remaining.removeFirst()
        pages[typeIdentifier] = remaining
        return next
    }
}
