import Foundation

/// The Insights lab report produced on the Jetson by `python -m analysis.evidence app-report`.
///
/// Research resemblance only, for personal experiments. Not a diagnosis or medical advice.
/// The file holds stretch dates, directions and citations; never daily values or raw samples.
/// Schema: analysis/evidence/app_report.schema.json.
public struct LabReport: Codable, Equatable, Sendable {
    /// Newest version this build writes and understands; v1 reports (no slow trends) still load.
    public static let supportedSchemaVersion = 2
    public static let supportedSchemaVersions = 1...2
    public static let disclaimer = "Research resemblance only, for personal experiments. Not a diagnosis or medical advice."

    public var schemaVersion: Int
    public var generatedAt: String
    public var sourceGenerated: String?
    public var disclaimer: String
    public var detector: Detector
    public var matching: Matching
    public var watchTier: WatchTier
    public var stretches: [Stretch]
    /// Weeks-to-months drifts compared with long-term studies (schema v2; nil in v1 reports).
    public var slowTrends: SlowTrends?
    /// Run manifest short id and the data-integrity result (schema v2; nil in v1 reports).
    public var manifest: Manifest?

    enum CodingKeys: String, CodingKey {
        case schemaVersion = "schema_version"
        case generatedAt = "generated_at"
        case sourceGenerated = "source_generated"
        case disclaimer, detector, matching
        case watchTier = "watch_tier"
        case stretches
        case slowTrends = "slow_trends"
        case manifest
    }

    public var generatedDate: Date? {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.date(from: generatedAt)
    }

    public var matchedCount: Int { stretches.filter { $0.topMatch != nil }.count }

    public static func decode(_ data: Data) throws -> LabReport {
        let report: LabReport
        do {
            report = try JSONDecoder().decode(LabReport.self, from: data)
        } catch let error as DecodingError {
            throw LabReportError.unreadable(Self.describe(error))
        }
        guard supportedSchemaVersions.contains(report.schemaVersion) else {
            throw LabReportError.unsupportedVersion(report.schemaVersion)
        }
        return report
    }

    private static func describe(_ error: DecodingError) -> String {
        switch error {
        case .keyNotFound(let key, _): return "missing field \(key.stringValue)"
        case .typeMismatch(_, let context), .valueNotFound(_, let context):
            return "bad value at \(context.codingPath.map(\.stringValue).joined(separator: "."))"
        case .dataCorrupted: return "not valid JSON"
        @unknown default: return "unreadable"
        }
    }

    public struct Detector: Codable, Equatable, Sendable {
        public var operatingPoint: String?
        public var baselineNights: Int
        public var entryPercentile: Double?
        public var exitSD: Double?
        public var maxNights: Int?
        public var signalsNeeded: Int?
        public var scoredNights: Int?
        public var plain: [String]

        enum CodingKeys: String, CodingKey {
            case operatingPoint = "operating_point"
            case baselineNights = "baseline_nights"
            case entryPercentile = "entry_percentile"
            case exitSD = "exit_sd"
            case maxNights = "max_nights"
            case signalsNeeded = "signals_needed"
            case scoredNights = "scored_nights"
            case plain
        }
    }

    public struct Matching: Codable, Equatable, Sendable {
        public var threshold: Double
        public var falseMatchRate: Double?
        public var randomWindows: Int
        public var floor: Double?
        public var evidenceEntries: Int?
        public var matchableEntries: Int?
        public var plain: String

        enum CodingKeys: String, CodingKey {
            case threshold
            case falseMatchRate = "false_match_rate"
            case randomWindows = "random_windows"
            case floor
            case evidenceEntries = "evidence_entries"
            case matchableEntries = "matchable_entries"
            case plain
        }
    }

    public struct WatchTier: Codable, Equatable, Sendable {
        public var percentile: Double?
        public var starts: Int
        public var withMatch: Int
        public var classes: [String: Int]
        public var plain: String

        enum CodingKeys: String, CodingKey {
            case percentile, starts
            case withMatch = "with_match"
            case classes, plain
        }
    }

    public struct Stretch: Codable, Equatable, Sendable, Identifiable {
        public var start: String
        public var end: String
        public var nights: Int
        public var kind: String
        public var kindPlain: String?
        public var result: String
        public var bestSimilarity: Double?
        public var topMatch: Match?
        public var confounders: Confounders
        public var signalsMissing: [String]?
        public var watchTierBefore: WatchTierBefore?

        public var id: String { "\(start)|\(end)|\(kind)" }

        enum CodingKeys: String, CodingKey {
            case start, end, nights, kind
            case kindPlain = "kind_plain"
            case result
            case bestSimilarity = "best_similarity"
            case topMatch = "top_match"
            case confounders
            case signalsMissing = "signals_missing"
            case watchTierBefore = "watch_tier_before"
        }

        /// Similarity shown on the bar: the top match, or the best score that fell short.
        public var displayedSimilarity: Double? { topMatch?.similarity ?? bestSimilarity }

        public var resemblanceText: String {
            if let topMatch { return "Resembles: \(topMatch.labelPlain)" }
            return "No strong match to published patterns"
        }
    }

    public struct Match: Codable, Equatable, Sendable {
        public var evidenceID: String
        public var conditionClass: String
        public var labelPlain: String
        public var similarity: Double
        public var phase: String?
        public var agreeing: [Signal]
        public var disagreeing: [Signal]
        public var missing: [MissingSignal]?
        public var citation: Citation

        enum CodingKeys: String, CodingKey {
            case evidenceID = "evidence_id"
            case conditionClass = "condition_class"
            case labelPlain = "label_plain"
            case similarity, phase, agreeing, disagreeing, missing, citation
        }
    }

    public struct Signal: Codable, Equatable, Sendable, Identifiable {
        public var signal: String
        public var label: String
        public var expected: TrendDirection
        public var observed: TrendDirection
        public var id: String { signal }
    }

    public struct MissingSignal: Codable, Equatable, Sendable {
        public var signal: String
        public var label: String
    }

    public struct Citation: Codable, Equatable, Sendable {
        public var authors: String
        public var firstAuthor: String
        public var year: Int
        public var title: String?
        public var venue: String
        public var doi: String?
        public var url: String?
        public var n: Int?
        public var population: String?
        public var device: String?
        public var appliesToAppleWatch: Bool?
        public var grade: String?
        public var note: String?
        public var evidenceType: String?
        public var timescale: String?

        enum CodingKeys: String, CodingKey {
            case authors
            case firstAuthor = "first_author"
            case year, title, venue, doi, url, n, population, device
            case appliesToAppleWatch = "applies_to_apple_watch"
            case grade, note
            case evidenceType = "evidence_type"
            case timescale
        }

        /// e.g. "Mason et al., 2022 · Sci Rep · n=63,153"
        public var shortText: String {
            var parts = ["\(firstAuthor) et al., \(year)", venue]
            if let n { parts.append("n=\(LabReport.groupedInteger(n))") }
            return parts.joined(separator: " · ")
        }

        public var link: URL? {
            if let doi, !doi.isEmpty { return URL(string: "https://doi.org/\(doi)") }
            if let url { return URL(string: url) }
            return nil
        }
    }

    public struct Confounders: Codable, Equatable, Sendable {
        public var gymLast2d: Bool?
        public var travelDay: Bool?
        public var away: Bool?

        enum CodingKeys: String, CodingKey {
            case gymLast2d = "gym_last_2d"
            case travelDay = "travel_day"
            case away
        }

        /// Plain chips for the flags that are true. Empty when none apply.
        public var chips: [String] {
            var out: [String] = []
            if gymLast2d == true { out.append("Gym in the last 2 days") }
            if travelDay == true { out.append("Travel day") }
            if away == true { out.append("Away from home") }
            return out
        }

        public var allKnownAndClear: Bool {
            gymLast2d == false && travelDay == false && away == false
        }
    }

    public struct WatchTierBefore: Codable, Equatable, Sendable {
        public var starts7dBefore: Int
        public var matchedClasses: [String]

        enum CodingKeys: String, CodingKey {
            case starts7dBefore = "starts_7d_before"
            case matchedClasses = "matched_classes"
        }
    }

    static func groupedInteger(_ value: Int) -> String {
        let digits = String(abs(value))
        var out = ""
        for (index, character) in digits.reversed().enumerated() {
            if index > 0 && index % 3 == 0 { out.append(",") }
            out.append(character)
        }
        return (value < 0 ? "-" : "") + String(out.reversed())
    }

    /// `yyyy-MM-dd` in the report, read as a local calendar day for display.
    public static func day(_ text: String, calendar: Calendar = .current) -> Date? {
        let parts = text.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3 else { return nil }
        return calendar.date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2]))
    }
}

// MARK: - Slow trends (schema v2)

extension LabReport {
    public struct Manifest: Codable, Equatable, Sendable {
        public var id: String
        public var integrity: String
        public var integrityLine: String
        public var codeCommit: String?
        public var auditFile: String?

        enum CodingKeys: String, CodingKey {
            case id, integrity
            case integrityLine = "integrity_line"
            case codeCommit = "code_commit"
            case auditFile = "audit_file"
        }

        public var integrityPassed: Bool { integrity == "pass" || integrity == "warn" }
        /// e.g. "Run bbbbbbbb · Integrity warn"
        public var shortLine: String { "Run \(id.prefix(8)) · Integrity \(integrity)" }
    }

    public struct SlowTrends: Codable, Equatable, Sendable {
        public var threshold: Double
        public var falseMatchRate: Double?
        public var randomWindows: Int?
        public var chronicEntries: Int?
        public var baselineDays: Int?
        public var windowWeeks: [Int]
        public var plain: String
        public var current: [TrendWindow]
        public var episodes: [TrendEpisode]

        enum CodingKeys: String, CodingKey {
            case threshold
            case falseMatchRate = "false_match_rate"
            case randomWindows = "random_windows"
            case chronicEntries = "chronic_entries"
            case baselineDays = "baseline_days"
            case windowWeeks = "window_weeks"
            case plain, current, episodes
        }

        public var currentMatches: [TrendWindow] { current.filter { $0.topMatch != nil } }
    }

    public struct TrendSignal: Codable, Equatable, Sendable, Identifiable {
        public var signal: String
        public var label: String
        public var direction: TrendDirection
        public var shiftSD: Double
        public var change: Double
        public var unit: String?
        public var slopePerWeek: Double
        public var id: String { signal }

        enum CodingKeys: String, CodingKey {
            case signal, label, direction
            case shiftSD = "shift_sd"
            case change, unit
            case slopePerWeek = "slope_per_week"
        }

        /// e.g. "Resting heart rate up 2.5 bpm (1.1 SD)"
        public var text: String {
            let amount = abs(change)
            let value = amount >= 100 ? String(Int(amount.rounded())) : String(format: "%.1f", amount)
            let unitText = unit.map { " \($0 == "degC" ? "°C" : $0)" } ?? ""
            return "\(label) \(direction.word) \(value)\(unitText) (\(String(format: "%.1f", abs(shiftSD))) SD)"
        }
    }

    public struct TrendMatch: Codable, Equatable, Sendable {
        public var evidenceID: String
        public var conditionClass: String
        public var labelPlain: String
        public var similarity: Double
        public var evidenceType: String?
        public var evidenceTypePlain: String
        public var agreeing: [Signal]
        public var disagreeing: [Signal]
        public var citation: Citation

        enum CodingKeys: String, CodingKey {
            case evidenceID = "evidence_id"
            case conditionClass = "condition_class"
            case labelPlain = "label_plain"
            case similarity
            case evidenceType = "evidence_type"
            case evidenceTypePlain = "evidence_type_plain"
            case agreeing, disagreeing, citation
        }

        /// Cross-sectional studies compare groups of people; they say nothing about timing.
        public var isAssociationOnly: Bool { evidenceType == "cross_sectional_association" }
    }

    public struct TrendConfounders: Codable, Equatable, Sendable {
        public var season: String
        public var quarter: String
        public var gymPerWeek: Double?
        public var gymPerWeekBefore: Double?
        public var travelDaysAway: Int?

        enum CodingKeys: String, CodingKey {
            case season, quarter
            case gymPerWeek = "gym_per_week"
            case gymPerWeekBefore = "gym_per_week_before"
            case travelDaysAway = "travel_days_away"
        }

        public var chips: [String] {
            var out = ["\(season.prefix(1).uppercased())\(season.dropFirst()) · \(quarter)"]
            if let gym = gymPerWeek {
                let before = gymPerWeekBefore.map { String(format: " (was %.1f)", $0) } ?? ""
                out.append(String(format: "Gym %.1f/wk", gym) + before)
            }
            if let travel = travelDaysAway, travel > 0 { out.append("Travel \(travel) days") }
            return out
        }
    }

    public struct TrendWindow: Codable, Equatable, Sendable, Identifiable {
        public var weeks: Int
        public var start: String
        public var end: String
        public var drifting: [TrendSignal]
        public var topMatch: TrendMatch?
        public var bestSimilarity: Double?
        public var confounders: TrendConfounders
        public var changepoints: [String]
        public var id: Int { weeks }

        enum CodingKeys: String, CodingKey {
            case weeks, start, end, drifting
            case topMatch = "top_match"
            case bestSimilarity = "best_similarity"
            case confounders, changepoints
        }
    }

    public struct TrendEpisode: Codable, Equatable, Sendable, Identifiable {
        public var start: String
        public var end: String
        public var weeksWindow: Int
        public var similarity: Double
        public var drifting: [TrendSignal]
        public var topMatch: TrendMatch?
        public var confounders: TrendConfounders
        public var changepoints: [String]
        public var id: String { "\(start)|\(end)" }

        enum CodingKeys: String, CodingKey {
            case start, end
            case weeksWindow = "weeks_window"
            case similarity, drifting
            case topMatch = "top_match"
            case confounders, changepoints
        }
    }
}

public enum LabReportError: Error, Equatable, LocalizedError {
    case unreadable(String)
    case unsupportedVersion(Int)
    case tooLarge

    public var errorDescription: String? {
        switch self {
        case .unreadable(let detail): return "This is not a Personal Vitals lab report (\(detail))."
        case .unsupportedVersion(let version): return "Report version \(version) is not supported by this build."
        case .tooLarge: return "The file is too large to be a lab report."
        }
    }
}

/// Direction of a signal: an arrow on screen.
public enum TrendDirection: String, Codable, Sendable, Equatable {
    case up, down, flat, either, unknown

    public init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
        self = TrendDirection(rawValue: raw) ?? .unknown
    }

    public var systemImage: String {
        switch self {
        case .up: return "arrow.up.right"
        case .down: return "arrow.down.right"
        case .flat: return "arrow.right"
        case .either: return "arrow.up.arrow.down"
        case .unknown: return "questionmark"
        }
    }

    public var word: String {
        switch self {
        case .up: return "up"
        case .down: return "down"
        case .flat: return "flat"
        case .either: return "either way"
        case .unknown: return "unknown"
        }
    }
}

/// Keeps one imported report in the app sandbox (Application Support, complete file protection).
public struct LabReportStore: Sendable {
    public static let maxBytes = 2_000_000
    public let directory: URL

    public init(directory: URL) {
        self.directory = directory
    }

    public static func applicationSupport() throws -> LabReportStore {
        let base = try FileManager.default.url(
            for: .applicationSupportDirectory,
            in: .userDomainMask,
            appropriateFor: nil,
            create: true
        )
        return LabReportStore(directory: base
            .appendingPathComponent("PersonalVitalsLab", isDirectory: true)
            .appendingPathComponent("LabReports", isDirectory: true))
    }

    public var fileURL: URL { directory.appendingPathComponent("lab-report.json") }

    public var hasReport: Bool { FileManager.default.fileExists(atPath: fileURL.path) }

    /// nil when no report has been imported.
    public func load() throws -> LabReport? {
        guard hasReport else { return nil }
        return try LabReport.decode(Data(contentsOf: fileURL))
    }

    /// Validates the picked file, then copies it into the sandbox. The picked file is not kept open.
    @discardableResult
    public func importReport(from url: URL) throws -> LabReport {
        let data = try Data(contentsOf: url)
        return try importReport(data: data)
    }

    @discardableResult
    public func importReport(data: Data) throws -> LabReport {
        guard data.count <= Self.maxBytes else { throw LabReportError.tooLarge }
        let report = try LabReport.decode(data)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        #if os(iOS) || os(watchOS)
        try data.write(to: fileURL, options: [.atomic, .completeFileProtection])
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        var url = fileURL
        try? url.setResourceValues(values)
        #else
        try data.write(to: fileURL, options: [.atomic])
        #endif
        return report
    }

    public func delete() throws {
        guard hasReport else { return }
        try FileManager.default.removeItem(at: fileURL)
    }
}

/// What the Insights screen shows for the lab report.
public enum InsightsReportState: Equatable, Sendable {
    case empty
    case loaded(LabReport)
    case failed(String)

    public static func resolve(store: LabReportStore) -> InsightsReportState {
        do {
            if let report = try store.load() { return .loaded(report) }
            return .empty
        } catch {
            return .failed(error.localizedDescription)
        }
    }

    public var isEmpty: Bool { self == .empty }

    public static let emptyTitle = "No lab report yet"
    public static let emptySteps = [
        "Export a zip from the Export tab and move it to the Jetson over your home network.",
        "On the Jetson, run the detector and research matcher, then: python -m analysis.evidence app-report --match-dir <evidence-match folder> --out ~/vitals-data/app-report-latest.json",
        "Send app-report-latest.json to this iPhone (AirDrop from a Mac, or save it to Files), then tap Import lab report.",
    ]
}
