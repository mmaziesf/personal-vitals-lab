import SwiftUI
import VitalsCore

/// One flagged stretch from the imported lab report.
struct StretchCard: View {
    let stretch: LabReport.Stretch
    let threshold: Double

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text(dateRange)
                    .font(.headline)
                Text(nightsText)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }

            Text(stretch.resemblanceText)
                .font(.body.weight(.semibold))
                .fixedSize(horizontal: false, vertical: true)

            if let similarity = stretch.displayedSimilarity {
                SimilarityBar(similarity: similarity, threshold: threshold)
            }

            if let match = stretch.topMatch {
                if !match.agreeing.isEmpty {
                    SignalList(title: "Moved like the study", signals: match.agreeing)
                }
                if !match.disagreeing.isEmpty {
                    SignalList(title: "Did not match", signals: match.disagreeing)
                }
                if let missing = match.missing, !missing.isEmpty {
                    Text("No data for: \(missing.map(\.label).joined(separator: ", "))")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                CitationView(citation: match.citation)
            }

            ConfounderChips(confounders: stretch.confounders)

            if let watch = stretch.watchTierBefore, watch.starts7dBefore > 0 {
                Text(watchText(watch))
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            Text(LabReport.disclaimer)
                .font(.caption2)
                .foregroundStyle(.secondary)
        }
        .padding(.vertical, 6)
    }

    private var dateRange: String {
        guard let start = LabReport.day(stretch.start), let end = LabReport.day(stretch.end) else {
            return "\(stretch.start) – \(stretch.end)"
        }
        if start == end {
            return start.formatted(date: .abbreviated, time: .omitted)
        }
        return "\(start.formatted(date: .abbreviated, time: .omitted)) – \(end.formatted(date: .abbreviated, time: .omitted))"
    }

    private var nightsText: String {
        let nights = stretch.nights == 1 ? "1 night" : "\(stretch.nights) nights"
        if let kind = stretch.kindPlain { return "\(nights) · \(kind)" }
        return nights
    }

    private func watchText(_ watch: LabReport.WatchTierBefore) -> String {
        let count = watch.starts7dBefore == 1 ? "1 single unusual night" : "\(watch.starts7dBefore) single unusual nights"
        var text = "Watch tier: \(count) in the 7 days before."
        if !watch.matchedClasses.isEmpty {
            text += " Resembled: \(watch.matchedClasses.map { $0.replacingOccurrences(of: "_", with: " ") }.joined(separator: ", "))."
        }
        return text
    }
}

struct SimilarityBar: View {
    let similarity: Double
    let threshold: Double

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            GeometryReader { proxy in
                let width = proxy.size.width
                ZStack(alignment: .leading) {
                    Capsule()
                        .fill(Color.secondary.opacity(0.2))
                    Capsule()
                        .fill(Color.indigo.opacity(similarity >= threshold ? 0.8 : 0.4))
                        .frame(width: width * clamp(similarity))
                    Rectangle()
                        .fill(Color.primary)
                        .frame(width: 2)
                        .offset(x: width * clamp(threshold) - 1)
                }
            }
            .frame(height: 10)
            Text(String(format: "Similarity %.2f · match bar %.2f", similarity, threshold))
                .font(.caption)
                .foregroundStyle(.secondary)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Text(String(format: "Similarity %.2f. Match bar %.2f.", similarity, threshold)))
    }

    private func clamp(_ value: Double) -> CGFloat {
        CGFloat(min(max(value, 0), 1))
    }
}

struct SignalList: View {
    let title: String
    let signals: [LabReport.Signal]

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.subheadline.weight(.semibold))
            ForEach(signals) { signal in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    TrendArrow(direction: signal.observed)
                    VStack(alignment: .leading, spacing: 0) {
                        Text(signal.label)
                            .font(.subheadline)
                        Text("You: \(signal.observed.word) · study: \(signal.expected.word)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                .accessibilityElement(children: .combine)
            }
        }
    }
}

struct ConfounderChips: View {
    let confounders: LabReport.Confounders

    var body: some View {
        let chips = confounders.chips
        if !chips.isEmpty {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 6) { chipViews(chips) }
                VStack(alignment: .leading, spacing: 6) { chipViews(chips) }
            }
        } else if confounders.allKnownAndClear {
            Text("No gym session in the 2 days before, no travel nearby.")
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }

    @ViewBuilder
    private func chipViews(_ chips: [String]) -> some View {
        ForEach(chips, id: \.self) { chip in
            Text(chip)
                .font(.caption)
                .padding(.horizontal, 8)
                .padding(.vertical, 3)
                .background(Capsule().fill(Color.secondary.opacity(0.15)))
        }
    }
}

struct CitationView: View {
    let citation: LabReport.Citation

    var body: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(citation.shortText)
                .font(.footnote.weight(.semibold))
            if let population = citation.population {
                Text(population)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            if let note = citation.note {
                Text(note)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if citation.appliesToAppleWatch == false {
                Text("Measured with a different device than Apple Watch.")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            if let link = citation.link {
                Link(destination: link) {
                    Label(citation.doi.map { "doi:\($0)" } ?? "Open paper", systemImage: "link")
                        .font(.caption)
                }
            }
        }
    }
}
