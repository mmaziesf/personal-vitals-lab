import SwiftUI
import VitalsCore

/// Weeks-to-months drifts from the lab report (schema v2). Research resemblance only; not a diagnosis.
struct SlowTrendSections: View {
    let trends: LabReport.SlowTrends

    var body: some View {
        Section {
            ForEach(trends.current) { window in
                TrendWindowCard(title: "Last \(window.weeks) weeks", drifting: window.drifting, match: window.topMatch,
                                confounders: window.confounders, changepoints: window.changepoints)
            }
        } header: {
            Text("Slow trends (weeks to months)")
        } footer: {
            Text(trends.plain)
        }
        Section("Earlier drift episodes") {
            if trends.episodes.isEmpty {
                Text("No earlier drifts reached the bar.")
                    .foregroundStyle(.secondary)
            }
            ForEach(trends.episodes) { episode in
                TrendWindowCard(title: "\(episode.start) to \(episode.end)", drifting: episode.drifting,
                                match: episode.topMatch, confounders: episode.confounders,
                                changepoints: episode.changepoints)
            }
        }
    }
}

struct TrendWindowCard: View {
    let title: String
    let drifting: [LabReport.TrendSignal]
    let match: LabReport.TrendMatch?
    let confounders: LabReport.TrendConfounders
    let changepoints: [String]

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.subheadline.weight(.semibold))
            if drifting.isEmpty {
                Text("No clear drift against your longer baseline.")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            ForEach(drifting) { signal in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    TrendArrow(direction: signal.direction)
                    Text(signal.text)
                        .font(.subheadline)
                }
                .accessibilityElement(children: .combine)
            }
            if let match {
                Text("Resembles: \(match.labelPlain)")
                    .font(.subheadline.weight(.medium))
                Text(String(format: "%@ · similarity %.2f", match.evidenceTypePlain, match.similarity))
                    .font(.caption)
                    .foregroundStyle(match.isAssociationOnly ? Color.orange : Color.secondary)
                if let link = match.citation.link {
                    Link(destination: link) {
                        Label(match.citation.shortText, systemImage: "link")
                            .font(.caption)
                    }
                }
            }
            Text(confounders.chips.joined(separator: " · "))
                .font(.caption)
                .foregroundStyle(.secondary)
            if !changepoints.isEmpty {
                Text("Baseline shift around \(changepoints.joined(separator: ", "))")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 4)
    }
}
