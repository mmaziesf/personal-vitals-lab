import Foundation

/// The bundled research library (Apps/iOS/Resources/evidence.json), generated from
/// analysis/evidence/evidence.yaml by `python -m analysis.evidence library`. Public citations only.
/// Research resemblance only, for personal experiments. Not a diagnosis or medical advice.
public struct EvidenceLibrary: Codable, Equatable, Sendable {
    public static let supportedSchemaVersion = 1
    public static let resourceName = "evidence"

    public var schemaVersion: Int
    public var source: String?
    public var lastUpdated: String?
    public var refreshNote: String
    public var disclaimer: String
    public var groups: [Group]
    public var entries: [Entry]

    enum CodingKeys: String, CodingKey {
        case schemaVersion = "schema_version"
        case source
        case lastUpdated = "last_updated"
        case refreshNote = "refresh_note"
        case disclaimer, groups, entries
    }

    public struct Group: Codable, Equatable, Sendable, Identifiable {
        public var id: String
        public var title: String
    }

    public struct Entry: Codable, Equatable, Sendable, Identifiable {
        public var id: String
        public var conditionClass: String
        public var group: String
        public var summary: String
        public var timing: String?
        public var signals: [Signal]
        public var population: String?
        public var n: Int?
        public var device: String?
        public var studyType: String?
        public var grade: String
        public var strength: String
        public var result: String?
        public var notes: String?
        public var appliesToAppleWatch: Bool?
        public var matchable: Bool
        public var citation: Citation
        /// prediction / within_person_change / cross_sectional_association (nil in older bundles).
        public var evidenceType: String?
        public var evidenceTypePlain: String?
        /// acute (days) or chronic (weeks to months).
        public var timescale: String?
        public var timescalePlain: String?
        /// Audit result: only fully verified entries are bundled.
        public var verification: Verification?

        enum CodingKeys: String, CodingKey {
            case id
            case conditionClass = "condition_class"
            case group, summary, timing, signals, population, n, device
            case studyType = "study_type"
            case grade, strength, result, notes
            case appliesToAppleWatch = "applies_to_apple_watch"
            case matchable, citation
            case evidenceType = "evidence_type"
            case evidenceTypePlain = "evidence_type_plain"
            case timescale
            case timescalePlain = "timescale_plain"
            case verification
        }

        public struct Verification: Codable, Equatable, Sendable {
            public var status: String
            public var badge: String?
            public var audited: String?
            public var pubmed: Bool
            public var source: Bool
            public var grok: Bool

            public var isVerified: Bool { status == "verified" && pubmed && source && grok }
        }

        public var isAssociationOnly: Bool { evidenceType == "cross_sectional_association" }

        /// e.g. "Oura users; 73 PCR-confirmed for training · n=63,153"
        public var populationText: String? {
            switch (population, n) {
            case let (text?, n?): return "\(text) · n=\(LabReport.groupedInteger(n))"
            case let (text?, nil): return text
            case let (nil, n?): return "n=\(LabReport.groupedInteger(n))"
            default: return nil
            }
        }

        /// Badge text: strong / moderate / early evidence.
        public var strengthLabel: String { "\(strength.prefix(1).uppercased())\(strength.dropFirst()) evidence" }

        public func matches(signal: String?, query: String) -> Bool {
            if let signal, !signals.contains(where: { $0.name == signal }) { return false }
            let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            guard !trimmed.isEmpty else { return true }
            let haystack = ([summary, group, citation.firstAuthor, citation.venue, population ?? "", device ?? ""]
                + signals.map(\.label)).joined(separator: " ").lowercased()
            return haystack.contains(trimmed)
        }
    }

    public struct Signal: Codable, Equatable, Sendable, Identifiable {
        public var name: String
        public var label: String
        public var direction: TrendDirection
        public var reportedMetric: String?
        public var magnitude: String?
        public var timing: String?
        public var id: String { name }

        enum CodingKeys: String, CodingKey {
            case name, label, direction
            case reportedMetric = "reported_metric"
            case magnitude, timing
        }
    }

    public struct Citation: Codable, Equatable, Sendable {
        public var authors: String
        public var firstAuthor: String
        public var year: Int
        public var title: String?
        public var venue: String
        public var doi: String?
        public var pmid: String?
        public var url: String?

        enum CodingKeys: String, CodingKey {
            case authors
            case firstAuthor = "first_author"
            case year, title, venue, doi, pmid, url
        }

        public var shortText: String { "\(firstAuthor) et al., \(year) · \(venue)" }

        public var link: URL? {
            if let doi, !doi.isEmpty { return URL(string: "https://doi.org/\(doi)") }
            if let url { return URL(string: url) }
            return nil
        }
    }

    public static func decode(_ data: Data) throws -> EvidenceLibrary {
        let library: EvidenceLibrary
        do {
            library = try JSONDecoder().decode(EvidenceLibrary.self, from: data)
        } catch {
            throw LabReportError.unreadable("research library")
        }
        guard library.schemaVersion == supportedSchemaVersion else {
            throw LabReportError.unsupportedVersion(library.schemaVersion)
        }
        return library
    }

    public static func load(bundle: Bundle) throws -> EvidenceLibrary {
        guard let url = bundle.url(forResource: resourceName, withExtension: "json") else {
            throw LabReportError.unreadable("research library missing from the app")
        }
        return try decode(Data(contentsOf: url))
    }

    /// "Last updated Dec 29, 2026, refreshed weekly from PubMed after review"
    public func updatedLine(calendar: Calendar = .current) -> String {
        var when = "Last updated"
        if let lastUpdated, let day = LabReport.day(lastUpdated, calendar: calendar) {
            let formatter = DateFormatter()
            formatter.calendar = calendar
            formatter.timeZone = calendar.timeZone
            formatter.dateStyle = .medium
            formatter.timeStyle = .none
            when += " \(formatter.string(from: day))"
        } else if let lastUpdated {
            when += " \(lastUpdated)"
        }
        let note = refreshNote.prefix(1).lowercased() + refreshNote.dropFirst()
        return "\(when), \(note)"
    }

    /// Signals that appear in at least one entry, for the filter menu (label order).
    public struct FilterSignal: Equatable, Sendable, Identifiable {
        public var name: String
        public var label: String
        public var id: String { name }
    }

    public struct GroupedEntries: Equatable, Sendable, Identifiable {
        public var group: Group
        public var entries: [Entry]
        public var id: String { group.id }
    }

    public var filterSignals: [FilterSignal] {
        var seen: [String: String] = [:]
        for entry in entries {
            for signal in entry.signals where seen[signal.name] == nil {
                seen[signal.name] = signal.label
            }
        }
        return seen.map { FilterSignal(name: $0.key, label: $0.value) }.sorted { $0.label < $1.label }
    }

    /// Entries grouped in the library's group order; empty groups are dropped.
    public func grouped(signal: String? = nil, query: String = "") -> [GroupedEntries] {
        groups.compactMap { group in
            let rows = entries.filter { $0.conditionClass == group.id && $0.matches(signal: signal, query: query) }
            return rows.isEmpty ? nil : GroupedEntries(group: group, entries: rows)
        }
    }
}
