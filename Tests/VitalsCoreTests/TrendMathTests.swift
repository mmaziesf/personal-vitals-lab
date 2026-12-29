import Foundation
import XCTest
@testable import VitalsCore

/// Synthetic values only.
final class TrendMathTests: XCTestCase {
    private var calendar: Calendar = {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "America/Vancouver")!
        return calendar
    }()

    func testMedianQuantileMAD() {
        XCTAssertEqual(TrendMath.median([3, 1, 2]), 2)
        XCTAssertEqual(TrendMath.median([1, 2, 3, 4]), 2.5)
        XCTAssertNil(TrendMath.median([]))
        XCTAssertEqual(TrendMath.quantile([1, 2, 3, 4, 5], 0.25), 2)
        XCTAssertEqual(TrendMath.mad([1, 1, 2, 2, 4, 6, 9]), 1)
    }

    func testRobustZDirections() throws {
        let baseline = (0..<28).map { 55.0 + Double($0 % 5) - 2 }   // median 55, MAD 1
        let up = try XCTUnwrap(TrendMath.robustZ(recent: Array(repeating: 58, count: 7), baseline: baseline))
        XCTAssertEqual(up.direction, .up)
        XCTAssertEqual(up.baselineMedian, 55)
        XCTAssertEqual(up.z ?? 0, 3 / 1.4826, accuracy: 1e-6)
        let down = try XCTUnwrap(TrendMath.robustZ(recent: [52, 52, 53, 52], baseline: baseline))
        XCTAssertEqual(down.direction, .down)
        let flat = try XCTUnwrap(TrendMath.robustZ(recent: [55, 56, 54], baseline: baseline))
        XCTAssertEqual(flat.direction, .flat)
        XCTAssertLessThan(abs(flat.z ?? 9), TrendMath.flatBand)
    }

    func testRobustZNeedsEnoughNightsAndHandlesZeroSpread() {
        XCTAssertNil(TrendMath.robustZ(recent: [1, 2], baseline: Array(repeating: 1, count: 28)))
        XCTAssertNil(TrendMath.robustZ(recent: [1, 2, 3], baseline: [1, 2, 3]))
        let constant = TrendMath.robustZ(recent: [8, 8, 8], baseline: Array(repeating: 7, count: 20))
        XCTAssertNil(constant?.z)
        XCTAssertEqual(constant?.direction, .up)
        let same = TrendMath.robustZ(recent: [7, 7, 7], baseline: Array(repeating: 7, count: 20))
        XCTAssertEqual(same?.direction, .flat)
    }

    func testRobustToOneOutlierInBaseline() throws {
        var baseline = (0..<28).map { 55.0 + Double($0 % 5) - 2 }
        baseline[3] = 140   // a single bad night should not move the baseline
        let result = try XCTUnwrap(TrendMath.robustZ(recent: Array(repeating: 58, count: 7), baseline: baseline))
        XCTAssertEqual(result.baselineMedian, 55)
        XCTAssertEqual(result.direction, .up)
    }

    func testNightKeyAndWindows() throws {
        let now = try XCTUnwrap(calendar.date(from: DateComponents(year: 2030, month: 3, day: 40 - 9, hour: 9)))
        let lateMonday = try XCTUnwrap(calendar.date(from: DateComponents(year: 2030, month: 3, day: 4, hour: 23)))
        let earlyTuesday = try XCTUnwrap(calendar.date(from: DateComponents(year: 2030, month: 3, day: 5, hour: 6)))
        XCTAssertEqual(TrendMath.nightKey(lateMonday, calendar: calendar), TrendMath.nightKey(earlyTuesday, calendar: calendar))

        var series: [Date: Double] = [:]
        let today = calendar.startOfDay(for: now)
        for back in 1...40 {
            series[calendar.date(byAdding: .day, value: -back, to: today)!] = Double(back)
        }
        let split = TrendMath.windows(series, now: now, calendar: calendar)
        XCTAssertEqual(split.recent.sorted(), (1...7).map(Double.init))
        XCTAssertEqual(split.baseline.sorted(), (8...35).map(Double.init))
    }

    private func sample(_ type: String, _ start: Date, _ end: Date? = nil, _ value: Double) -> SampleDraft {
        SampleDraft(hkUUID: UUID().uuidString, typeIdentifier: type, start: start, end: end ?? start, value: value)
    }

    /// End to end on synthetic samples: 35 normal nights, then 7 nights with higher sleeping HR.
    func testTrendsFromSamples() throws {
        let now = try XCTUnwrap(calendar.date(from: DateComponents(year: 2030, month: 6, day: 15, hour: 10)))
        let today = calendar.startOfDay(for: now)
        var sleep: [SampleDraft] = []
        var heart: [SampleDraft] = []
        var resting: [SampleDraft] = []
        var steps: [SampleDraft] = []
        for back in 1...35 {
            let night = calendar.date(byAdding: .day, value: -back, to: today)!
            let bed = night.addingTimeInterval(23 * 3600)
            let wake = bed.addingTimeInterval(7.5 * 3600)
            sleep.append(sample(TrendMath.sleepIdentifier, bed, wake, 3))         // asleepCore
            sleep.append(sample(TrendMath.sleepIdentifier, bed.addingTimeInterval(-1800), bed, 2)) // awake: ignored
            let elevated = back <= 7
            for minute in stride(from: 0.0, to: 7 * 60, by: 10) {
                let wobble = Double(Int(minute) % 3)
                heart.append(sample("HKQuantityTypeIdentifierHeartRate", bed.addingTimeInterval(minute * 60),
                                    nil, (elevated ? 60 : 52) + wobble))
            }
            heart.append(sample("HKQuantityTypeIdentifierHeartRate", night.addingTimeInterval(15 * 3600), nil, 120)) // daytime
            resting.append(sample("HKQuantityTypeIdentifierRestingHeartRate", night.addingTimeInterval(12 * 3600), nil,
                                  55 + Double(back % 3)))
            steps.append(sample("HKQuantityTypeIdentifierStepCount", night.addingTimeInterval(10 * 3600), nil, 4000))
            steps.append(sample("HKQuantityTypeIdentifierStepCount", night.addingTimeInterval(16 * 3600), nil, 4000 + Double(back % 4) * 100))
        }
        let trends = TrendMath.trends(samplesByType: [
            TrendMath.sleepIdentifier: sleep,
            "HKQuantityTypeIdentifierHeartRate": heart,
            "HKQuantityTypeIdentifierRestingHeartRate": resting,
            "HKQuantityTypeIdentifierStepCount": steps,
        ], now: now, calendar: calendar)
        let byMetric = Dictionary(uniqueKeysWithValues: trends.map { ($0.metric, $0) })
        XCTAssertEqual(trends.count, TrendMetric.allCases.count)

        let sleepHR = try XCTUnwrap(byMetric[.sleepingHeartRate]?.result)
        XCTAssertEqual(sleepHR.direction, .up)
        XCTAssertEqual(sleepHR.recent, 61, accuracy: 1e-9)          // daytime 120 excluded
        XCTAssertEqual(sleepHR.baselineMedian, 53, accuracy: 1e-9)
        XCTAssertEqual(sleepHR.recentNights, 7)
        XCTAssertEqual(sleepHR.baselineNights, 28)

        let duration = try XCTUnwrap(byMetric[.sleepDuration]?.result)
        XCTAssertEqual(duration.recent, 7.5, accuracy: 1e-9)       // awake segment not counted
        XCTAssertEqual(duration.direction, .flat)

        XCTAssertEqual(byMetric[.restingHeartRate]?.result?.direction, .flat)
        XCTAssertEqual(byMetric[.steps]?.result?.baselineMedian ?? 0, 8150, accuracy: 200)
        XCTAssertNil(byMetric[.wristTemperature]?.result)
        XCTAssertEqual(byMetric[.wristTemperature]?.valueText, "Not enough nights yet")
        XCTAssertTrue(byMetric[.sleepingHeartRate]?.valueText.hasPrefix("61 bpm · usual") ?? false)
    }

    func testOverlappingSleepSourcesAreMerged() {
        let start = Date(timeIntervalSince1970: 1_900_000_000)
        let a = SampleDraft(hkUUID: "a", typeIdentifier: TrendMath.sleepIdentifier, start: start, end: start.addingTimeInterval(3600), value: 3)
        let b = SampleDraft(hkUUID: "b", typeIdentifier: TrendMath.sleepIdentifier, start: start.addingTimeInterval(1800), end: start.addingTimeInterval(5400), value: 1)
        let intervals = TrendMath.sleepIntervals([b, a])
        XCTAssertEqual(intervals.count, 1)
        XCTAssertEqual(intervals[0].duration, 5400)
    }

    func testDatabaseRangeQuery() throws {
        let database = try VitalsDatabase.inMemory()
        let base = Date(timeIntervalSince1970: 1_900_000_000)
        let samples = (0..<10).map { index in
            SampleDraft(hkUUID: "s\(index)", typeIdentifier: "HKQuantityTypeIdentifierRestingHeartRate",
                        start: base.addingTimeInterval(Double(index) * 86_400),
                        end: base.addingTimeInterval(Double(index) * 86_400), value: 50 + Double(index), unit: "count/min")
        }
        try database.apply(batch: IngestBatch(samples: samples, exhausted: true),
                           typeIdentifier: "HKQuantityTypeIdentifierRestingHeartRate", syncedAt: base)
        let ranged = try database.samples(typeIdentifier: "HKQuantityTypeIdentifierRestingHeartRate",
                                          from: base.addingTimeInterval(3 * 86_400), to: base.addingTimeInterval(5 * 86_400))
        XCTAssertEqual(ranged.map(\.hkUUID), ["s3", "s4", "s5"])
        let trends = try MetricTrendCalculator.compute(database: database, now: base.addingTimeInterval(10 * 86_400), calendar: calendar)
        XCTAssertEqual(trends.count, TrendMetric.allCases.count)
    }
}

final class MeasurementGuideTests: XCTestCase {
    func testGuideUsesOnlyTypesTheAppAlreadyReads() {
        let known = Set(VitalCatalog.all.map(\.identifier))
        for identifier in MeasurementGuide.allIdentifiers {
            XCTAssertTrue(known.contains(identifier), "\(identifier) is not in VitalCatalog")
        }
        for metric in TrendMetric.allCases {
            XCTAssertTrue(known.contains(metric.typeIdentifier), "\(metric) reads an unknown type")
        }
    }

    func testGuideCoversEveryTrendMetricAndStaysShort() {
        let covered = Set(MeasurementGuide.entries.compactMap(\.trendMetric))
        XCTAssertEqual(covered, Set(TrendMetric.allCases))
        XCTAssertEqual(Set(MeasurementGuide.entries.map(\.id)).count, MeasurementGuide.entries.count)
        for entry in MeasurementGuide.entries {
            for text in [entry.whatItIs, entry.howMeasured, entry.researchDirection, entry.whyTheLabUsesIt] {
                XCTAssertLessThanOrEqual(text.count, 200, "\(entry.id) text too long for a phone card")
            }
        }
    }

    func testNoDiagnosticWording() {
        let texts = MeasurementGuide.entries.flatMap { [$0.whatItIs, $0.howMeasured, $0.researchDirection, $0.whyTheLabUsesIt] }
            + PipelineSteps.steps.map(\.detail) + [PipelineSteps.staysPrivate, PipelineSteps.evidenceSource]
        for text in texts {
            let lower = text.lowercased()
            for banned in ["you have", "diagnos", "you are sick", "predicts your"] where !lower.contains("diagnosed with afib") {
                XCTAssertFalse(lower.contains(banned), "\(text)")
            }
        }
    }

    func testPipelineOrder() {
        XCTAssertEqual(PipelineSteps.steps.map(\.id), Array(1...7))
        XCTAssertEqual(PipelineSteps.steps.first?.title, "Apple Watch")
        XCTAssertEqual(PipelineSteps.steps.last?.title, "Import here")
    }
}
