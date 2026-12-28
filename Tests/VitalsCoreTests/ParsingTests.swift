import XCTest
@testable import VitalsCore

final class ParsingTests: XCTestCase {
    func testCSVEscapesCommasQuotesAndNewlines() {
        let line = CSV.line(["plain", "a,b", "say \"hi\"", "line\nbreak"])
        XCTAssertEqual(line, "plain,\"a,b\",\"say \"\"hi\"\"\",\"line\nbreak\"")
        let document = CSV.document(header: ["h"], rows: [["x"]])
        XCTAssertEqual(document, "h\nx\n")
    }

    func testNumberTextTrimsZerosAndRejectsNonFinite() {
        XCTAssertEqual(NumberText.string(72), "72")
        XCTAssertEqual(NumberText.string(97.5), "97.5")
        XCTAssertEqual(NumberText.string(0.8125), "0.8125")
        XCTAssertEqual(NumberText.string(nil), "")
        XCTAssertEqual(NumberText.string(.nan), "")
        XCTAssertEqual(NumberText.string(.infinity), "")
    }

    func testPercentFractionScalesToDisplayPercent() {
        XCTAssertEqual(QuantityScaling.storedValue(healthKitValue: 0.98, percentFraction: true), 98, accuracy: 1e-9)
        XCTAssertEqual(QuantityScaling.storedValue(healthKitValue: 62, percentFraction: false), 62, accuracy: 1e-9)
    }

    func testRRIntervalsSkipGapsAndUnsortedInput() {
        let beats = [
            HeartbeatBeatDraft(timeSinceStart: 1.6, precededByGap: true),
            HeartbeatBeatDraft(timeSinceStart: 0, precededByGap: false),
            HeartbeatBeatDraft(timeSinceStart: 2.5, precededByGap: false),
            HeartbeatBeatDraft(timeSinceStart: 0.8, precededByGap: false),
        ]
        let filled = HeartbeatRhythm.withRRIntervals(beats)
        XCTAssertEqual(filled.map(\.timeSinceStart), [0, 0.8, 1.6, 2.5])
        XCTAssertNil(filled[0].rrInterval)
        XCTAssertEqual(filled[1].rrInterval ?? -1, 0.8, accuracy: 1e-12)
        XCTAssertNil(filled[2].rrInterval)
        XCTAssertEqual(filled[3].rrInterval ?? -1, 0.9, accuracy: 1e-12)
    }

    func testRRIntervalStaysNilWhenTimeDoesNotAdvance() {
        let beats = [
            HeartbeatBeatDraft(timeSinceStart: 1, precededByGap: false),
            HeartbeatBeatDraft(timeSinceStart: 1, precededByGap: false),
        ]
        let filled = HeartbeatRhythm.withRRIntervals(beats)
        XCTAssertEqual(filled.map(\.rrInterval), [nil, nil])
    }

    func testSleepAndECGRawValuesMatchAppleDocumentation() {
        XCTAssertEqual(CategoryValues.sleepStage(0), "inBed")
        XCTAssertEqual(CategoryValues.sleepStage(1), "asleepUnspecified")
        XCTAssertEqual(CategoryValues.sleepStage(2), "awake")
        XCTAssertEqual(CategoryValues.sleepStage(3), "asleepCore")
        XCTAssertEqual(CategoryValues.sleepStage(4), "asleepDeep")
        XCTAssertEqual(CategoryValues.sleepStage(5), "asleepREM")
        XCTAssertEqual(CategoryValues.sleepStage(9), "unknown(9)")
        XCTAssertEqual(CategoryValues.describe(typeIdentifier: "HKCategoryTypeIdentifierSleepAnalysis", rawValue: 4), "asleepDeep")
        XCTAssertEqual(CategoryValues.walkingSteadinessEvent(1), "initialLow")
        XCTAssertEqual(CategoryValues.walkingSteadinessEvent(4), "repeatVeryLow")
        XCTAssertEqual(CategoryValues.electrocardiogramClassification(1), "sinusRhythm")
        XCTAssertEqual(CategoryValues.electrocardiogramClassification(2), "atrialFibrillation")
        XCTAssertEqual(CategoryValues.electrocardiogramClassification(100), "unrecognized")
        XCTAssertEqual(CategoryValues.electrocardiogramSymptoms(2), "present")
        XCTAssertEqual(CategoryValues.describe(typeIdentifier: "HKCategoryTypeIdentifierHighHeartRateEvent", rawValue: 0), "value(0)")
    }

    func testMetadataJSONSortsKeysAndRoundTrips() throws {
        let text = try MetadataJSON.string(from: [
            "b": .bool(true),
            "a": .string("hello, \"world\""),
            "n": .int(3),
        ])
        let data = try XCTUnwrap(text).data(using: .utf8)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: data!) as? [String: Any])
        XCTAssertEqual(object["a"] as? String, "hello, \"world\"")
        XCTAssertEqual(object["b"] as? Bool, true)
        XCTAssertEqual(object["n"] as? Int, 3)
        XCTAssertNil(try MetadataJSON.string(from: [:]))
    }

    func testCatalogCoversRequestedTypesAndIsUnique() {
        let identifiers = VitalCatalog.all.map(\.identifier)
        XCTAssertEqual(Set(identifiers).count, identifiers.count)
        let required = [
            "HKQuantityTypeIdentifierHeartRate",
            "HKQuantityTypeIdentifierRestingHeartRate",
            "HKQuantityTypeIdentifierWalkingHeartRateAverage",
            "HKQuantityTypeIdentifierHeartRateVariabilitySDNN",
            "HKQuantityTypeIdentifierRespiratoryRate",
            "HKQuantityTypeIdentifierOxygenSaturation",
            "HKQuantityTypeIdentifierAppleSleepingWristTemperature",
            "HKCategoryTypeIdentifierSleepAnalysis",
            "HKDataTypeIdentifierHeartbeatSeries",
            "HKDataTypeIdentifierElectrocardiogram",
            "HKQuantityTypeIdentifierAtrialFibrillationBurden",
            "HKQuantityTypeIdentifierVO2Max",
            "HKQuantityTypeIdentifierAppleWalkingSteadiness",
            "HKQuantityTypeIdentifierWalkingSpeed",
            "HKQuantityTypeIdentifierWalkingStepLength",
            "HKQuantityTypeIdentifierWalkingAsymmetryPercentage",
            "HKQuantityTypeIdentifierWalkingDoubleSupportPercentage",
            "HKQuantityTypeIdentifierStepCount",
            "HKQuantityTypeIdentifierActiveEnergyBurned",
            "HKQuantityTypeIdentifierAppleExerciseTime",
            "HKQuantityTypeIdentifierEnvironmentalAudioExposure",
            "HKQuantityTypeIdentifierHeadphoneAudioExposure",
            "HKWorkoutTypeIdentifier",
        ]
        let present = Set(identifiers)
        for identifier in required {
            XCTAssertTrue(present.contains(identifier), identifier)
        }
        let oxygen = VitalCatalog.descriptor(for: "HKQuantityTypeIdentifierOxygenSaturation")
        XCTAssertEqual(oxygen?.healthKitPercentFraction, true)
        XCTAssertEqual(oxygen?.unit, "%")
        let heart = VitalCatalog.descriptor(for: "HKQuantityTypeIdentifierHeartRate")
        XCTAssertEqual(heart?.healthKitPercentFraction, false)
        XCTAssertEqual(heart?.unit, "count/min")
    }

    func testISO8601RoundTripSortsChronologically() {
        let earlier = ISO8601Time.date(from: "2024-01-02T03:04:05.006Z")!
        let later = ISO8601Time.date(from: "2024-01-02T03:04:05.100Z")!
        XCTAssertLessThan(ISO8601Time.string(from: earlier), ISO8601Time.string(from: later))
        XCTAssertEqual(ISO8601Time.string(from: earlier), "2024-01-02T03:04:05.006Z")
        XCTAssertEqual(ISO8601Time.dayString(from: earlier), "2024-01-02")
    }

    func testWatchEventCodingRoundTrip() throws {
        let start = ISO8601Time.date(from: "2024-05-01T12:00:00.000Z")!
        let envelope = WatchEventEnvelope(
            clientUUID: "abc",
            kind: "medication",
            title: "Ibuprofen",
            notes: "200 mg",
            severity: 3,
            startedAt: start,
            endedAt: nil
        )
        let data = try WatchEventCoding.encode(envelope)
        let decoded = try WatchEventCoding.decode(data)
        XCTAssertEqual(decoded, envelope)
        let event = try decoded.makeEvent(receivedAt: start)
        XCTAssertEqual(event.kind, .medication)
        XCTAssertThrowsError(try WatchEventEnvelope(
            clientUUID: "x",
            kind: "nope",
            title: "x",
            startedAt: start
        ).makeEvent(receivedAt: start))
    }

    func testCRC32MatchesTheCommonCheckValue() {
        XCTAssertEqual(CRC32.checksum(Data("123456789".utf8)), 0xCBF4_3926)
    }
}
