import XCTest
@testable import VitalsCore

final class DatabaseTests: XCTestCase {
    private func date(_ text: String) -> Date {
        ISO8601Time.date(from: text)!
    }

    func testSamplesUpsertByUUIDAndReportCounts() throws {
        let database = try VitalsDatabase.inMemory()
        let type = "HKQuantityTypeIdentifierRestingHeartRate"
        let synced = date("2024-06-01T00:00:00.000Z")
        try database.apply(
            batch: IngestBatch(
                samples: [
                    SampleDraft(
                        hkUUID: "hr-1",
                        typeIdentifier: type,
                        start: date("2024-06-01T07:00:00.000Z"),
                        end: date("2024-06-01T07:00:00.000Z"),
                        value: 58,
                        unit: "count/min",
                        sourceName: "Watch",
                        metadataJSON: "{\"a\":1}"
                    ),
                ],
                newAnchor: Data("anchor-1".utf8),
                exhausted: true
            ),
            typeIdentifier: type,
            syncedAt: synced
        )
        try database.apply(
            batch: IngestBatch(
                samples: [
                    SampleDraft(
                        hkUUID: "hr-1",
                        typeIdentifier: type,
                        start: date("2024-06-01T07:00:00.000Z"),
                        end: date("2024-06-01T07:00:00.000Z"),
                        value: 57,
                        unit: "count/min"
                    ),
                ],
                newAnchor: Data("anchor-2".utf8),
                exhausted: true
            ),
            typeIdentifier: type,
            syncedAt: synced
        )
        let samples = try database.samples(typeIdentifier: type)
        XCTAssertEqual(samples.count, 1)
        XCTAssertEqual(samples[0].value, 57)
        XCTAssertEqual(samples[0].sourceName, nil)
        XCTAssertEqual(try database.anchorBlob(for: type), Data("anchor-2".utf8))
        let report = try database.reports(for: [VitalCatalog.descriptor(for: type)!]).first
        XCTAssertEqual(report?.sampleCount, 1)
        XCTAssertEqual(report?.lastSampleStart, date("2024-06-01T07:00:00.000Z"))
        XCTAssertNil(report?.lastError)
    }

    func testDeletionTombstoneAndReinsert() throws {
        let database = try VitalsDatabase.inMemory()
        let type = "HKQuantityTypeIdentifierHeartRate"
        let start = date("2024-06-02T08:15:00.000Z")
        try database.apply(
            batch: IngestBatch(
                samples: [SampleDraft(hkUUID: "gone", typeIdentifier: type, start: start, end: start, value: 80, unit: "count/min")],
                newAnchor: Data([1]),
                exhausted: true
            ),
            typeIdentifier: type,
            syncedAt: start
        )
        try database.apply(
            batch: IngestBatch(deletedUUIDs: ["gone"], newAnchor: Data([2]), exhausted: true),
            typeIdentifier: type,
            syncedAt: date("2024-06-03T00:00:00.000Z")
        )
        XCTAssertTrue(try database.samples(typeIdentifier: type).isEmpty)
        let deletions = try database.deletions()
        XCTAssertEqual(deletions.count, 1)
        XCTAssertEqual(deletions[0].start, start)
        XCTAssertEqual(deletions[0].typeIdentifier, type)
        try database.apply(
            batch: IngestBatch(
                samples: [SampleDraft(hkUUID: "gone", typeIdentifier: type, start: start, end: start, value: 81, unit: "count/min")],
                newAnchor: Data([3]),
                exhausted: true
            ),
            typeIdentifier: type,
            syncedAt: start
        )
        XCTAssertTrue(try database.deletions().isEmpty)
        XCTAssertEqual(try database.samples(typeIdentifier: type).count, 1)
    }

    func testHeartbeatSeriesComputesRRAndCascadesOnDelete() throws {
        let database = try VitalsDatabase.inMemory()
        let start = date("2024-07-01T00:00:00.000Z")
        let series = HeartbeatSeriesDraft(
            hkUUID: "series-1",
            start: start,
            end: date("2024-07-01T00:00:03.000Z"),
            beats: [
                HeartbeatBeatDraft(timeSinceStart: 0, precededByGap: false),
                HeartbeatBeatDraft(timeSinceStart: 0.8, precededByGap: false),
                HeartbeatBeatDraft(timeSinceStart: 1.7, precededByGap: true),
                HeartbeatBeatDraft(timeSinceStart: 2.5, precededByGap: false),
            ]
        )
        try database.apply(
            batch: IngestBatch(heartbeatSeries: [series], newAnchor: Data([9]), exhausted: true),
            typeIdentifier: VitalCatalog.heartbeatSeriesIdentifier,
            syncedAt: start
        )
        let beats = try database.beats(seriesUUID: "series-1")
        XCTAssertEqual(beats.map(\.rrInterval), [nil, 0.8, nil, 0.8])
        let report = try database.reports(for: [VitalCatalog.descriptor(for: VitalCatalog.heartbeatSeriesIdentifier)!])
        XCTAssertEqual(report.first?.sampleCount, 1)
        try database.apply(
            batch: IngestBatch(deletedUUIDs: ["series-1"], newAnchor: Data([10]), exhausted: true),
            typeIdentifier: VitalCatalog.heartbeatSeriesIdentifier,
            syncedAt: start
        )
        XCTAssertTrue(try database.beats(seriesUUID: "series-1").isEmpty)
        XCTAssertEqual(try database.reports(for: [VitalCatalog.descriptor(for: VitalCatalog.heartbeatSeriesIdentifier)!]).first?.sampleCount, 0)
    }

    func testECGVoltagesReplaceOnUpsert() throws {
        let database = try VitalsDatabase.inMemory()
        let start = date("2024-08-01T10:00:00.000Z")
        func ecg(_ voltage: Double) -> ElectrocardiogramDraft {
            ElectrocardiogramDraft(
                hkUUID: "ecg-1",
                start: start,
                end: date("2024-08-01T10:00:30.000Z"),
                classification: "sinusRhythm",
                averageHeartRate: 64,
                samplingFrequency: 512,
                symptomsStatus: "none",
                voltages: [ECGVoltageDraft(timeSinceStart: 0, voltage: voltage)]
            )
        }
        try database.apply(
            batch: IngestBatch(electrocardiograms: [ecg(0.001)], newAnchor: Data([1]), exhausted: true),
            typeIdentifier: VitalCatalog.electrocardiogramIdentifier,
            syncedAt: start
        )
        try database.apply(
            batch: IngestBatch(electrocardiograms: [ecg(-0.002)], newAnchor: Data([2]), exhausted: true),
            typeIdentifier: VitalCatalog.electrocardiogramIdentifier,
            syncedAt: start
        )
        let voltages = try database.voltages(ecgUUID: "ecg-1")
        XCTAssertEqual(voltages.count, 1)
        XCTAssertEqual(voltages[0].voltage, -0.002, accuracy: 1e-9)
    }

    func testEventsValidateAndUpsertByClientUUID() throws {
        let database = try VitalsDatabase.inMemory()
        let start = date("2024-09-01T12:00:00.000Z")
        let later = date("2024-09-01T13:00:00.000Z")
        XCTAssertThrowsError(try database.save(event: UserEvent(
            clientUUID: "e1", kind: .symptom, title: "   ", startedAt: start, createdAt: start, updatedAt: start
        )))
        XCTAssertThrowsError(try database.save(event: UserEvent(
            clientUUID: "e1", kind: .symptom, title: "Headache", severity: 11, startedAt: start, createdAt: start, updatedAt: start
        )))
        XCTAssertThrowsError(try database.save(event: UserEvent(
            clientUUID: "e1", kind: .symptom, title: "Headache", startedAt: later, endedAt: start, createdAt: start, updatedAt: start
        )))
        let saved = try database.save(event: UserEvent(
            clientUUID: "e1", kind: .symptom, title: " Headache ", notes: "left side", severity: 4,
            startedAt: start, createdAt: start, updatedAt: start
        ))
        let again = try database.save(event: UserEvent(
            clientUUID: "e1", kind: .medication, title: "Ibuprofen", severity: 2,
            startedAt: later, createdAt: start, updatedAt: later
        ))
        XCTAssertEqual(saved.rowID, again.rowID)
        let events = try database.events()
        XCTAssertEqual(events.count, 1)
        XCTAssertEqual(events[0].title, "Ibuprofen")
        XCTAssertEqual(events[0].kind, .medication)
        try database.deleteEvent(rowID: try XCTUnwrap(again.rowID))
        XCTAssertTrue(try database.events().isEmpty)
    }

    func testDailyFeatureUpsertAndSyncErrorKeepsAnchor() throws {
        let database = try VitalsDatabase.inMemory()
        let type = "HKQuantityTypeIdentifierRespiratoryRate"
        try database.apply(
            batch: IngestBatch(newAnchor: Data("keep".utf8), exhausted: true),
            typeIdentifier: type,
            syncedAt: date("2024-01-01T00:00:00.000Z")
        )
        try database.recordSyncError(typeIdentifier: type, message: "boom", at: date("2024-01-02T00:00:00.000Z"))
        XCTAssertEqual(try database.anchorBlob(for: type), Data("keep".utf8))
        let report = try XCTUnwrap(try database.reports(for: [VitalCatalog.descriptor(for: type)!]).first)
        XCTAssertEqual(report.lastError, "boom")
        XCTAssertEqual(report.sampleCount, 0)
        let day = DailyFeature(day: "2024-01-02", featureName: "resting_hr_mean", value: 55, unit: "count/min", computedAt: date("2024-01-03T00:00:00.000Z"))
        try database.upsertDailyFeature(day)
        try database.upsertDailyFeature(DailyFeature(day: "2024-01-02", featureName: "resting_hr_mean", value: 56, unit: "count/min", computedAt: date("2024-01-04T00:00:00.000Z")))
        let features = try database.dailyFeatures()
        XCTAssertEqual(features.count, 1)
        XCTAssertEqual(features[0].value, 56)
        XCTAssertThrowsError(try database.upsertDailyFeature(DailyFeature(day: "bad", featureName: "x", value: 1, unit: nil, computedAt: date("2024-01-01T00:00:00.000Z"))))
    }

    func testFileDatabaseReopens() throws {
        let directory = URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
            .appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let path = directory.appendingPathComponent("vitals.sqlite").path
        let type = "HKQuantityTypeIdentifierStepCount"
        let start = date("2024-03-01T00:00:00.000Z")
        do {
            let database = try VitalsDatabase(path: path)
            try database.apply(
                batch: IngestBatch(
                    samples: [SampleDraft(hkUUID: "steps", typeIdentifier: type, start: start, end: start, value: 100, unit: "count")],
                    newAnchor: Data("file-anchor".utf8),
                    exhausted: true
                ),
                typeIdentifier: type,
                syncedAt: start
            )
        }
        let reopened = try VitalsDatabase(path: path)
        XCTAssertEqual(try reopened.samples(typeIdentifier: type).first?.value, 100)
        XCTAssertEqual(try reopened.anchorBlob(for: type), Data("file-anchor".utf8))
    }

    func testEmptyUUIDIsRejected() throws {
        let database = try VitalsDatabase.inMemory()
        XCTAssertThrowsError(try database.apply(
            batch: IngestBatch(
                samples: [SampleDraft(hkUUID: "", typeIdentifier: "t", start: Date(), end: Date())],
                exhausted: true
            ),
            typeIdentifier: "t",
            syncedAt: Date()
        ))
    }
}
