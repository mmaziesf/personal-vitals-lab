import Foundation

/// On-device trend arrows: last 7 nights vs the 28 nights before them, robust z (median / MAD).
///
/// Uses only samples already synced into the local database by the existing HealthKit read layer.
/// Nothing here leaves the phone. Personal experiment, not a medical device.
public enum TrendMetric: String, CaseIterable, Sendable, Identifiable {
    case restingHeartRate
    case sleepingHeartRate
    case hrv
    case respiratoryRate
    case wristTemperature
    case oxygenSaturation
    case sleepDuration
    case steps

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .restingHeartRate: return "Resting heart rate"
        case .sleepingHeartRate: return "Heart rate during sleep"
        case .hrv: return "HRV (SDNN)"
        case .respiratoryRate: return "Breathing rate"
        case .wristTemperature: return "Wrist temperature"
        case .oxygenSaturation: return "Blood oxygen"
        case .sleepDuration: return "Sleep duration"
        case .steps: return "Steps"
        }
    }

    public var unit: String {
        switch self {
        case .restingHeartRate, .sleepingHeartRate: return "bpm"
        case .hrv: return "ms"
        case .respiratoryRate: return "br/min"
        case .wristTemperature: return "°C"
        case .oxygenSaturation: return "%"
        case .sleepDuration: return "h"
        case .steps: return "steps"
        }
    }

    public var decimals: Int {
        switch self {
        case .restingHeartRate, .sleepingHeartRate, .hrv, .steps: return 0
        case .respiratoryRate, .oxygenSaturation, .sleepDuration: return 1
        case .wristTemperature: return 2
        }
    }

    /// The HealthKit type this metric is read from (already in VitalCatalog; no new types).
    public var typeIdentifier: String {
        switch self {
        case .restingHeartRate: return "HKQuantityTypeIdentifierRestingHeartRate"
        case .sleepingHeartRate: return "HKQuantityTypeIdentifierHeartRate"
        case .hrv: return "HKQuantityTypeIdentifierHeartRateVariabilitySDNN"
        case .respiratoryRate: return "HKQuantityTypeIdentifierRespiratoryRate"
        case .wristTemperature: return "HKQuantityTypeIdentifierAppleSleepingWristTemperature"
        case .oxygenSaturation: return "HKQuantityTypeIdentifierOxygenSaturation"
        case .sleepDuration: return TrendMath.sleepIdentifier
        case .steps: return "HKQuantityTypeIdentifierStepCount"
        }
    }

    /// How one night's (or day's) samples become one number.
    enum Rule {
        case dailyMedian          // one or few samples per day (resting HR)
        case sleepMedian          // samples inside sleep, median per night
        case sleepMedianOrNight   // inside sleep when available, else all samples keyed to the night
        case perNightMedian       // samples measured overnight by design (wrist temperature)
        case sleepHours
        case dailySum
    }

    var rule: Rule {
        switch self {
        case .restingHeartRate: return .dailyMedian
        case .sleepingHeartRate, .respiratoryRate, .oxygenSaturation: return .sleepMedian
        case .hrv: return .sleepMedianOrNight
        case .wristTemperature: return .perNightMedian
        case .sleepDuration: return .sleepHours
        case .steps: return .dailySum
        }
    }

    public func format(_ value: Double) -> String {
        String(format: "%.\(decimals)f", locale: Locale(identifier: "en_US_POSIX"), value)
    }
}

public struct RobustZResult: Equatable, Sendable {
    public var recent: Double            // median of the recent nights
    public var baselineMedian: Double
    public var baselineLow: Double       // 25th percentile of the baseline nights
    public var baselineHigh: Double      // 75th percentile
    public var z: Double?                // nil when the baseline has no spread
    public var direction: TrendDirection
    public var recentNights: Int
    public var baselineNights: Int
}

public struct MetricTrend: Equatable, Sendable, Identifiable {
    public var metric: TrendMetric
    public var result: RobustZResult?
    public var id: String { metric.rawValue }

    public init(metric: TrendMetric, result: RobustZResult?) {
        self.metric = metric
        self.result = result
    }

    /// e.g. "57 bpm · usual 53–56"
    public var valueText: String {
        guard let result else { return "Not enough nights yet" }
        return "\(metric.format(result.recent)) \(metric.unit) · usual \(metric.format(result.baselineLow))–\(metric.format(result.baselineHigh))"
    }

    /// "Within your usual", "A bit above usual", "Well below usual". Nil when there is no result.
    public var plainWords: String? {
        guard let result else { return nil }
        return TrendMath.plainWords(z: result.z, direction: result.direction)
    }

    /// For the details disclosure only, e.g. "Robust z +2.7 · 7 recent nights, 28 baseline nights".
    public var detailText: String? {
        guard let result else { return nil }
        let nights = "\(result.recentNights) recent nights, \(result.baselineNights) baseline nights"
        guard let z = result.z else { return "No spread in your baseline · " + nights }
        return String(format: "Robust z %+.1f", locale: Locale(identifier: "en_US_POSIX"), z) + " · " + nights
    }
}

public enum TrendMath {
    public static let sleepIdentifier = "HKCategoryTypeIdentifierSleepAnalysis"
    /// |z| below this is shown as a flat arrow.
    public static let flatBand = 1.0
    public static let recentNights = 7
    public static let baselineNights = 28
    public static let minRecent = 3
    public static let minBaseline = 10
    /// `HKCategoryValueSleepAnalysis` asleep values: unspecified, core, deep, REM.
    public static let asleepValues: Set<Int> = [1, 3, 4, 5]

    /// Plain words for a robust z: |z| < 1 within your usual, 1 to 2 a bit above/below, 2 or more well above/below.
    public static func plainWords(z: Double?, direction: TrendDirection) -> String {
        guard let z, z.isFinite else {
            switch direction {
            case .up: return "Above usual"
            case .down: return "Below usual"
            default: return "Within your usual"
            }
        }
        let size = abs(z)
        if size < 1 { return "Within your usual" }
        let side = z > 0 ? "above" : "below"
        return size < 2 ? "A bit \(side) usual" : "Well \(side) usual"
    }

    public static func median(_ values: [Double]) -> Double? {
        quantile(values, 0.5)
    }

    public static func quantile(_ values: [Double], _ q: Double) -> Double? {
        let sorted = values.filter(\.isFinite).sorted()
        guard !sorted.isEmpty else { return nil }
        let position = q * Double(sorted.count - 1)
        let lower = Int(position.rounded(.down))
        let upper = min(lower + 1, sorted.count - 1)
        let weight = position - Double(lower)
        return sorted[lower] * (1 - weight) + sorted[upper] * weight
    }

    /// Median absolute deviation (unscaled).
    public static func mad(_ values: [Double]) -> Double? {
        guard let center = median(values) else { return nil }
        return median(values.map { abs($0 - center) })
    }

    public static func robustZ(
        recent: [Double],
        baseline: [Double],
        minRecent: Int = TrendMath.minRecent,
        minBaseline: Int = TrendMath.minBaseline,
        flatBand: Double = TrendMath.flatBand
    ) -> RobustZResult? {
        let recent = recent.filter(\.isFinite)
        let baseline = baseline.filter(\.isFinite)
        guard recent.count >= minRecent, baseline.count >= minBaseline,
              let recentMedian = median(recent), let center = median(baseline),
              let low = quantile(baseline, 0.25), let high = quantile(baseline, 0.75),
              let mad = mad(baseline) else { return nil }
        let scale = 1.4826 * mad
        var z: Double?
        var direction = TrendDirection.flat
        if scale > 1e-9 {
            let value = (recentMedian - center) / scale
            z = value
            if value >= flatBand { direction = .up } else if value <= -flatBand { direction = .down }
        } else if abs(recentMedian - center) > 1e-9 {
            direction = recentMedian > center ? .up : .down
        }
        return RobustZResult(
            recent: recentMedian,
            baselineMedian: center,
            baselineLow: low,
            baselineHigh: high,
            z: z,
            direction: direction,
            recentNights: recent.count,
            baselineNights: baseline.count
        )
    }

    /// Night key: the local day of (time - 12 h), so 23:00 Monday to 07:00 Tuesday is Monday's night.
    public static func nightKey(_ date: Date, calendar: Calendar) -> Date {
        calendar.startOfDay(for: date.addingTimeInterval(-12 * 3600))
    }

    public static func dayKey(_ date: Date, calendar: Calendar) -> Date {
        calendar.startOfDay(for: date)
    }

    /// Union of asleep intervals across sources, sorted and merged.
    public static func sleepIntervals(_ sleep: [SampleDraft]) -> [DateInterval] {
        let asleep = sleep
            .filter { sample in sample.value.map { asleepValues.contains(Int($0)) } ?? false }
            .filter { $0.end > $0.start }
            .sorted { $0.start < $1.start }
        var merged: [DateInterval] = []
        for sample in asleep {
            if let last = merged.last, sample.start <= last.end {
                merged[merged.count - 1] = DateInterval(start: last.start, end: max(last.end, sample.end))
            } else {
                merged.append(DateInterval(start: sample.start, end: sample.end))
            }
        }
        return merged
    }

    /// Samples whose start falls inside a merged sleep interval.
    static func insideSleep(_ samples: [SampleDraft], _ intervals: [DateInterval]) -> [SampleDraft] {
        guard !intervals.isEmpty else { return [] }
        let sorted = samples.sorted { $0.start < $1.start }
        var out: [SampleDraft] = []
        var index = 0
        for sample in sorted {
            while index < intervals.count && intervals[index].end < sample.start { index += 1 }
            if index == intervals.count { break }
            if intervals[index].start <= sample.start && sample.start <= intervals[index].end {
                out.append(sample)
            }
        }
        return out
    }

    /// One value per night (or per day for daily metrics), keyed by local start-of-day.
    public static func series(
        metric: TrendMetric,
        samples: [SampleDraft],
        sleep: [DateInterval],
        calendar: Calendar
    ) -> [Date: Double] {
        func grouped(_ items: [SampleDraft], key: (Date) -> Date) -> [Date: [Double]] {
            var out: [Date: [Double]] = [:]
            for item in items {
                guard let value = item.value, value.isFinite else { continue }
                out[key(item.start), default: []].append(value)
            }
            return out
        }
        let night = { (date: Date) in nightKey(date, calendar: calendar) }
        let day = { (date: Date) in dayKey(date, calendar: calendar) }
        switch metric.rule {
        case .dailyMedian:
            return grouped(samples, key: day).compactMapValues { median($0) }
        case .sleepMedian:
            return grouped(insideSleep(samples, sleep), key: night).compactMapValues { median($0) }
        case .sleepMedianOrNight:
            let inside = grouped(insideSleep(samples, sleep), key: night).compactMapValues { median($0) }
            let all = grouped(samples, key: night).compactMapValues { median($0) }
            return all.merging(inside) { _, sleeping in sleeping }
        case .perNightMedian:
            return grouped(samples, key: night).compactMapValues { median($0) }
        case .sleepHours:
            var out: [Date: Double] = [:]
            for interval in sleep {
                out[night(interval.start), default: 0] += interval.duration / 3600
            }
            return out
        case .dailySum:
            return grouped(samples, key: day).mapValues { $0.reduce(0, +) }
        }
    }

    /// Splits a keyed series into the recent window and the baseline window before it.
    /// The recent window is the 7 nights ending with last night (night key = yesterday).
    public static func windows(
        _ series: [Date: Double],
        now: Date,
        calendar: Calendar,
        recent: Int = TrendMath.recentNights,
        baseline: Int = TrendMath.baselineNights
    ) -> (recent: [Double], baseline: [Double]) {
        let today = calendar.startOfDay(for: now)
        guard let lastNight = calendar.date(byAdding: .day, value: -1, to: today),
              let recentStart = calendar.date(byAdding: .day, value: -(recent - 1), to: lastNight),
              let baselineStart = calendar.date(byAdding: .day, value: -baseline, to: recentStart) else {
            return ([], [])
        }
        var recentValues: [Double] = []
        var baselineValues: [Double] = []
        for (key, value) in series {
            if key >= recentStart && key <= lastNight {
                recentValues.append(value)
            } else if key >= baselineStart && key < recentStart {
                baselineValues.append(value)
            }
        }
        return (recentValues, baselineValues)
    }

    /// Pure entry point: samples by type identifier -> one trend per metric.
    public static func trends(
        samplesByType: [String: [SampleDraft]],
        now: Date,
        calendar: Calendar
    ) -> [MetricTrend] {
        let sleep = sleepIntervals(samplesByType[sleepIdentifier] ?? [])
        return TrendMetric.allCases.map { metric in
            let samples = metric == .sleepDuration ? [] : (samplesByType[metric.typeIdentifier] ?? [])
            let keyed = series(metric: metric, samples: samples, sleep: sleep, calendar: calendar)
            let split = windows(keyed, now: now, calendar: calendar)
            return MetricTrend(metric: metric, result: robustZ(recent: split.recent, baseline: split.baseline))
        }
    }
}

public enum MetricTrendCalculator {
    /// Reads only the last ~37 days of the metric types from the local database.
    public static func compute(database: VitalsDatabase, now: Date, calendar: Calendar) throws -> [MetricTrend] {
        let days = TrendMath.recentNights + TrendMath.baselineNights + 2
        let start = calendar.startOfDay(for: now).addingTimeInterval(-Double(days) * 86_400)
        var byType: [String: [SampleDraft]] = [:]
        let identifiers = Set(TrendMetric.allCases.map(\.typeIdentifier))
        for identifier in identifiers {
            byType[identifier] = try database.samples(typeIdentifier: identifier, from: start, to: now)
        }
        return TrendMath.trends(samplesByType: byType, now: now, calendar: calendar)
    }
}
