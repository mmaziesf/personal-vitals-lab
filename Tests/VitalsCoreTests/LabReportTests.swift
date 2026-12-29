import Foundation
import XCTest
@testable import VitalsCore

/// Synthetic fixture only (no personal data). Kept identical to
/// analysis/evidence/fixtures/app_report_synthetic.json by analysis/test_evidence_app_report.py.
let syntheticReportJSON = """
    {
     "schema_version": 1,
     "generated_at": "2030-03-01T12:00:00Z",
     "source_generated": "2030-03-01T04:00:00",
     "disclaimer": "Research resemblance only, for personal experiments. Not a diagnosis or medical advice.",
     "detector": {
      "operating_point": "kofn_k2|p91|x0.5|L10|W30",
      "baseline_nights": 30,
      "entry_percentile": 91.0,
      "exit_sd": 0.5,
      "max_nights": 10,
      "signals_needed": 2,
      "plain": [
       "Each night is compared with your own last 30 nights with data.",
       "A night scores high when at least 2 signals are unusual at once.",
       "A stretch starts when the score is in your top 9% on 2 of 3 nights.",
       "It ends after 2 nights back within 0.5 SD of normal, and lasts at most 10 nights."
      ],
      "scored_nights": 400
     },
     "matching": {
      "threshold": 0.724,
      "false_match_rate": 0.05,
      "random_windows": 200,
      "floor": 0.5,
      "evidence_entries": 26,
      "matchable_entries": 22,
      "plain": "A stretch counts as resembling a study only at similarity 0.724 or more. Only 5% of 200 random quiet stretches of your own data reach that bar."
     },
     "watch_tier": {
      "percentile": 70.0,
      "starts": 5,
      "with_match": 1,
      "classes": {
       "alcohol": 1
      },
      "plain": "Single unusual nights below the alert bar. Internal only; never an alert by itself."
     },
     "stretches": [
      {
       "start": "2030-02-10",
       "end": "2030-02-16",
       "nights": 7,
       "kind": "base",
       "kind_plain": "Flagged by the main detector",
       "result": "match",
       "best_similarity": 0.781,
       "top_match": {
        "evidence_id": "mason2022_tempredict",
        "condition_class": "covid19",
        "label_plain": "A pattern seen before COVID-19 symptoms (Mason 2022)",
        "similarity": 0.781,
        "phase": "start",
        "agreeing": [
         {
          "signal": "wrist_temp",
          "label": "Wrist temperature",
          "expected": "up",
          "observed": "up"
         },
         {
          "signal": "night_hr",
          "label": "Heart rate during sleep",
          "expected": "up",
          "observed": "up"
         },
         {
          "signal": "hrv_sdnn_night",
          "label": "HRV (SDNN) during sleep",
          "expected": "down",
          "observed": "down"
         }
        ],
        "disagreeing": [
         {
          "signal": "steps",
          "label": "Steps",
          "expected": "down",
          "observed": "flat"
         }
        ],
        "missing": [
         {
          "signal": "resp_rate_night",
          "label": "Breathing rate during sleep"
         }
        ],
        "citation": {
         "authors": "Mason AE, Hecht FM, Davis SK, et al.",
         "first_author": "Mason",
         "year": 2022,
         "title": "Detection of COVID-19 using multimodal data from a wearable device: results from the first TemPredict Study.",
         "venue": "Sci Rep",
         "doi": "10.1038/s41598-022-07314-0",
         "url": "https://doi.org/10.1038/s41598-022-07314-0",
         "n": 63153,
         "population": "Oura users; 73 PCR-confirmed for training",
         "device": "Oura ring",
         "applies_to_apple_watch": true,
         "grade": "A",
         "note": "Full multi-signal infection signature; ring temperature, not wrist."
        }
       },
       "confounders": {
        "gym_last_2d": false,
        "travel_day": false,
        "away": null
       },
       "signals_missing": [
        "Blood oxygen during sleep"
       ],
       "watch_tier_before": {
        "starts_7d_before": 1,
        "matched_classes": [
         "alcohol"
        ]
       }
      },
      {
       "start": "2030-02-20",
       "end": "2030-02-21",
       "nights": 2,
       "kind": "dipping",
       "kind_plain": "Flagged after adding the night heart-rate dipping channel",
       "result": "no_strong_match",
       "best_similarity": 0.41,
       "top_match": null,
       "confounders": {
        "gym_last_2d": true,
        "travel_day": false,
        "away": null
       },
       "signals_missing": [
        "Blood oxygen during sleep"
       ],
       "watch_tier_before": {
        "starts_7d_before": 0,
        "matched_classes": []
       }
      }
     ]
    }
    """

final class LabReportTests: XCTestCase {
    private func tempStore() throws -> LabReportStore {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("lab-report-tests-\(UUID().uuidString)", isDirectory: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
        return LabReportStore(directory: dir)
    }

    func testDecodesSyntheticFixture() throws {
        let report = try LabReport.decode(Data(syntheticReportJSON.utf8))
        XCTAssertEqual(report.schemaVersion, 1)
        XCTAssertEqual(report.stretches.count, 2)
        XCTAssertEqual(report.matchedCount, 1)
        XCTAssertEqual(report.matching.threshold, 0.724, accuracy: 1e-9)
        XCTAssertEqual(report.matching.randomWindows, 200)
        XCTAssertEqual(report.detector.baselineNights, 30)
        XCTAssertEqual(report.detector.entryPercentile, 91)
        XCTAssertFalse(report.detector.plain.isEmpty)
        XCTAssertEqual(report.watchTier.classes["alcohol"], 1)
        XCTAssertNotNil(report.generatedDate)
        XCTAssertTrue(report.disclaimer.contains("Not a diagnosis"))

        let first = report.stretches[0]
        XCTAssertEqual(first.start, "2030-02-10")
        XCTAssertEqual(first.nights, 7)
        let match = try XCTUnwrap(first.topMatch)
        XCTAssertEqual(match.evidenceID, "mason2022_tempredict")
        XCTAssertTrue(first.resemblanceText.hasPrefix("Resembles: A pattern seen before COVID-19 symptoms"))
        XCTAssertEqual(match.agreeing.map(\.observed), [.up, .up, .down])
        XCTAssertEqual(match.disagreeing.first?.observed, .flat)
        XCTAssertEqual(match.citation.shortText, "Mason et al., 2022 · Sci Rep · n=63,153")
        XCTAssertEqual(match.citation.link?.absoluteString, "https://doi.org/10.1038/s41598-022-07314-0")
        XCTAssertEqual(first.watchTierBefore?.starts7dBefore, 1)
        XCTAssertTrue(first.confounders.allKnownAndClear == false)

        let second = report.stretches[1]
        XCTAssertNil(second.topMatch)
        XCTAssertEqual(second.resemblanceText, "No strong match to published patterns")
        XCTAssertEqual(second.displayedSimilarity ?? 0, 0.41, accuracy: 1e-9)
        XCTAssertEqual(second.confounders.chips, ["Gym in the last 2 days"])
    }

    func testRejectsWrongVersionAndGarbage() {
        let v2 = syntheticReportJSON.replacingOccurrences(of: "\"schema_version\": 1", with: "\"schema_version\": 2")
        XCTAssertThrowsError(try LabReport.decode(Data(v2.utf8))) { error in
            XCTAssertEqual(error as? LabReportError, .unsupportedVersion(2))
        }
        XCTAssertThrowsError(try LabReport.decode(Data("{\"hello\": 1}".utf8)))
        XCTAssertThrowsError(try LabReport.decode(Data("not json".utf8)))
    }

    func testUnknownDirectionDecodesAsUnknown() throws {
        let odd = syntheticReportJSON.replacingOccurrences(of: "\"observed\": \"flat\"", with: "\"observed\": \"sideways\"")
        let report = try LabReport.decode(Data(odd.utf8))
        XCTAssertEqual(report.stretches[0].topMatch?.disagreeing.first?.observed, .unknown)
    }

    func testEmptyStateImportAndDelete() throws {
        let store = try tempStore()
        XCTAssertEqual(InsightsReportState.resolve(store: store), .empty)
        XCTAssertTrue(InsightsReportState.resolve(store: store).isEmpty)
        XCTAssertEqual(InsightsReportState.emptySteps.count, 3)

        XCTAssertThrowsError(try store.importReport(data: Data("{}".utf8)))
        XCTAssertEqual(InsightsReportState.resolve(store: store), .empty, "a bad file must not replace the state")

        let imported = try store.importReport(data: Data(syntheticReportJSON.utf8))
        XCTAssertTrue(store.hasReport)
        XCTAssertEqual(InsightsReportState.resolve(store: store), .loaded(imported))

        try store.delete()
        XCTAssertFalse(store.hasReport)
        XCTAssertEqual(InsightsReportState.resolve(store: store), .empty)
        XCTAssertNoThrow(try store.delete())
    }

    func testImportFromFileURL() throws {
        let store = try tempStore()
        let source = store.directory.deletingLastPathComponent()
            .appendingPathComponent("picked-\(UUID().uuidString).json")
        try Data(syntheticReportJSON.utf8).write(to: source)
        defer { try? FileManager.default.removeItem(at: source) }
        let report = try store.importReport(from: source)
        XCTAssertEqual(report.stretches.count, 2)
        XCTAssertEqual(try store.load(), report)
    }

    func testCorruptStoredFileShowsFailure() throws {
        let store = try tempStore()
        try FileManager.default.createDirectory(at: store.directory, withIntermediateDirectories: true)
        try Data("oops".utf8).write(to: store.fileURL)
        if case .failed = InsightsReportState.resolve(store: store) {} else {
            XCTFail("expected failed state")
        }
    }

    func testDayParsingAndGrouping() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "America/Vancouver")!
        let day = LabReport.day("2026-03-01", calendar: calendar)
        XCTAssertEqual(day.map { calendar.component(.day, from: $0) }, 1)
        XCTAssertNil(LabReport.day("March 1", calendar: calendar))
        XCTAssertEqual(LabReport.groupedInteger(1234567), "1,234,567")
        XCTAssertEqual(LabReport.groupedInteger(73), "73")
    }
}
