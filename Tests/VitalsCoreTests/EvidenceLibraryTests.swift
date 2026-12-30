import Foundation
import XCTest
@testable import VitalsCore

final class EvidenceLibraryTests: XCTestCase {
    /// The bundled copy at Apps/iOS/Resources/evidence.json (public citations only).
    private func bundledLibrary() throws -> EvidenceLibrary {
        let root = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let url = root.appendingPathComponent("Apps/iOS/Resources/evidence.json")
        guard let data = try? Data(contentsOf: url) else {
            throw XCTSkip("Source tree not readable from this test host")
        }
        return try EvidenceLibrary.decode(data)
    }

    func testBundledLibraryDecodesAllEntries() throws {
        let library = try bundledLibrary()
        XCTAssertEqual(library.entries.count, 48)
        XCTAssertEqual(library.groups.map(\.title), ["COVID-19", "Flu", "Other infections", "Autoimmune / inflammatory flare",
                                                    "Low-grade inflammation", "Long COVID / post-viral", "Vaccination", "Alcohol",
                                                    "Overtraining", "Sleep / circadian", "Sleep breathing", "Metabolic",
                                                    "Mood", "Heart and fitness (long-term)", "Heart rhythm"])
        XCTAssertEqual(library.grouped().reduce(0) { $0 + $1.entries.count }, 48)
        for entry in library.entries {
            XCTAssertTrue(["strong", "moderate", "early"].contains(entry.strength), entry.id)
            XCTAssertFalse(entry.signals.isEmpty, entry.id)
            XCTAssertNotNil(entry.citation.link, entry.id)
            XCTAssertFalse(entry.signals.contains { $0.direction == .unknown }, entry.id)
            XCTAssertTrue(["prediction", "within_person_change", "cross_sectional_association"].contains(entry.evidenceType ?? ""), entry.id)
            XCTAssertTrue(["acute", "chronic"].contains(entry.timescale ?? ""), entry.id)
            XCTAssertNotNil(entry.evidenceTypePlain, entry.id)
            XCTAssertEqual(entry.verification?.isVerified, true, entry.id)
            XCTAssertEqual(entry.verification?.badge, "Verified: PubMed · source · Grok", entry.id)
        }
        XCTAssertTrue(library.entries.contains { $0.isAssociationOnly })
        XCTAssertTrue(library.disclaimer.contains("Not a diagnosis"))
        XCTAssertTrue(library.updatedLine().hasPrefix("Last updated"))
        XCTAssertTrue(library.updatedLine().hasSuffix("refreshed weekly from PubMed after review"))
    }

    func testFilterBySignalAndSearch() throws {
        let library = try bundledLibrary()
        let temp = library.grouped(signal: "wrist_temp")
        XCTAssertFalse(temp.isEmpty)
        XCTAssertTrue(temp.allSatisfy { $0.entries.allSatisfy { $0.signals.contains { $0.name == "wrist_temp" } } })
        XCTAssertTrue(library.filterSignals.contains { $0.name == "resting_hr" })
        XCTAssertEqual(library.grouped(query: "Mason").flatMap(\.entries).map(\.id), ["mason2022_tempredict"])
        XCTAssertTrue(library.grouped(signal: "wrist_temp", query: "no such study").isEmpty)
    }

    func testRejectsWrongVersion() {
        let json = #"{"schema_version": 9, "refresh_note": "x", "disclaimer": "x", "groups": [], "entries": []}"#
        XCTAssertThrowsError(try EvidenceLibrary.decode(Data(json.utf8)))
    }

    func testUpdatedLineFormatting() throws {
        let json = #"{"schema_version": 1, "last_updated": "2030-01-05", "refresh_note": "Refreshed weekly from PubMed after review", "disclaimer": "x", "groups": [], "entries": []}"#
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        calendar.locale = Locale(identifier: "en_US_POSIX")
        let line = try EvidenceLibrary.decode(Data(json.utf8)).updatedLine(calendar: calendar)
        XCTAssertTrue(line.hasPrefix("Last updated "))
        XCTAssertTrue(line.contains("2030"))
        XCTAssertTrue(line.hasSuffix(", refreshed weekly from PubMed after review"))
    }
}

final class TrendWordingTests: XCTestCase {
    func testPlainWordThresholds() {
        XCTAssertEqual(TrendMath.plainWords(z: 0.0, direction: .flat), "Within your usual")
        XCTAssertEqual(TrendMath.plainWords(z: 0.99, direction: .flat), "Within your usual")
        XCTAssertEqual(TrendMath.plainWords(z: -0.99, direction: .flat), "Within your usual")
        XCTAssertEqual(TrendMath.plainWords(z: 1.0, direction: .up), "A bit above usual")
        XCTAssertEqual(TrendMath.plainWords(z: 1.99, direction: .up), "A bit above usual")
        XCTAssertEqual(TrendMath.plainWords(z: -1.5, direction: .down), "A bit below usual")
        XCTAssertEqual(TrendMath.plainWords(z: 2.0, direction: .up), "Well above usual")
        XCTAssertEqual(TrendMath.plainWords(z: -2.7, direction: .down), "Well below usual")
        XCTAssertEqual(TrendMath.plainWords(z: nil, direction: .up), "Above usual")
        XCTAssertEqual(TrendMath.plainWords(z: nil, direction: .flat), "Within your usual")
    }

    func testMainRowHasNoZScoreButDetailsDo() throws {
        let baseline = (0..<28).map { 55.0 + Double($0 % 5) - 2 }
        let result = try XCTUnwrap(TrendMath.robustZ(recent: Array(repeating: 59, count: 7), baseline: baseline))
        let trend = MetricTrend(metric: .restingHeartRate, result: result)
        XCTAssertEqual(trend.plainWords, "Well above usual")
        XCTAssertFalse(trend.valueText.contains("z"))
        XCTAssertTrue(trend.valueText.hasPrefix("59 bpm · usual"))
        let detail = try XCTUnwrap(trend.detailText)
        XCTAssertTrue(detail.hasPrefix("Robust z +2.7"))
        XCTAssertTrue(detail.contains("7 recent nights, 28 baseline nights"))
        XCTAssertNil(MetricTrend(metric: .steps, result: nil).plainWords)
        XCTAssertNil(MetricTrend(metric: .steps, result: nil).detailText)
    }
}
