import SwiftUI
import VitalsCore

/// Research library: every published study in the bundled evidence list, in plain words.
/// Public citations only. Research resemblance only, for personal experiments. Not a diagnosis or medical advice.
struct ResearchLibraryView: View {
    @State private var library: EvidenceLibrary?
    @State private var loadError: String?
    @State private var query = ""
    @State private var signal: String?

    var body: some View {
        List {
            if let library {
                Section {
                    Text(library.updatedLine())
                        .font(.subheadline)
                    Text("\(library.entries.count) published studies, grouped by condition. Findings describe groups of people in each study, not you.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                    DisclaimerText()
                }
                let groups = library.grouped(signal: signal, query: query)
                if groups.isEmpty {
                    Section {
                        Text("No studies match this filter.")
                            .foregroundStyle(.secondary)
                    }
                }
                ForEach(groups) { item in
                    Section {
                        ForEach(item.entries) { entry in
                            EvidenceRow(entry: entry)
                        }
                    } header: {
                        Text("\(item.group.title) (\(item.entries.count))")
                    }
                }
            } else if let loadError {
                Text(loadError)
                    .foregroundStyle(.secondary)
            } else {
                ProgressView()
            }
        }
        .navigationTitle("Research library")
        .navigationBarTitleDisplayMode(.inline)
        .searchable(text: $query, prompt: "Search studies")
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    Picker("Signal", selection: $signal) {
                        Text("All signals").tag(String?.none)
                        ForEach(library?.filterSignals ?? []) { item in
                            Text(item.label).tag(String?.some(item.name))
                        }
                    }
                } label: {
                    Label("Filter by signal", systemImage: signal == nil ? "line.3.horizontal.decrease.circle" : "line.3.horizontal.decrease.circle.fill")
                }
            }
        }
        .task {
            guard library == nil else { return }
            do {
                library = try EvidenceLibrary.load(bundle: .main)
            } catch {
                loadError = error.localizedDescription
            }
        }
    }
}

struct EvidenceRow: View {
    let entry: EvidenceLibrary.Entry

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                Text(entry.citation.shortText)
                    .font(.footnote.weight(.semibold))
                Spacer(minLength: 8)
                StrengthBadge(strength: entry.strength, text: entry.strengthLabel)
            }
            Text(entry.summary)
                .font(.subheadline)
                .fixedSize(horizontal: false, vertical: true)
            if let verification = entry.verification, verification.isVerified {
                Label(verification.badge ?? "Verified: PubMed · source · Grok", systemImage: "checkmark.seal")
                    .font(.caption)
                    .foregroundStyle(.green)
            }
            VStack(alignment: .leading, spacing: 3) {
                ForEach(entry.signals) { signal in
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        TrendArrow(direction: signal.direction)
                        VStack(alignment: .leading, spacing: 0) {
                            Text(signal.label)
                                .font(.subheadline)
                            if entry.timing == nil, let timing = signal.timing {
                                Text(timing)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                    .accessibilityElement(children: .combine)
                }
            }
            if let typeText = entry.evidenceTypePlain {
                LibraryLine(title: entry.isAssociationOnly ? "Association only" : "Evidence type", text: typeText)
            }
            if let scale = entry.timescalePlain {
                LibraryLine(title: "Timescale", text: scale)
            }
            if let timing = entry.timing {
                LibraryLine(title: "Timing", text: timing)
            }
            if let population = entry.populationText {
                LibraryLine(title: "Who was studied", text: population)
            }
            if let device = entry.device {
                LibraryLine(title: "Device", text: device)
            }
            if let result = entry.result {
                LibraryLine(title: "Reported result", text: result)
            }
            if let notes = entry.notes {
                Text(notes)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let link = entry.citation.link {
                Link(destination: link) {
                    Label(entry.citation.doi.map { "doi:\($0)" } ?? "Open paper", systemImage: "link")
                        .font(.caption)
                }
            }
        }
        .padding(.vertical, 4)
    }
}

struct LibraryLine: View {
    let title: String
    let text: String

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(title)
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
            Text(text)
                .font(.caption)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

struct StrengthBadge: View {
    let strength: String
    let text: String

    var body: some View {
        Text(text)
            .font(.caption2.weight(.semibold))
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(Capsule().fill(Color.indigo.opacity(opacity)))
            .accessibilityLabel(Text(text))
    }

    private var opacity: Double {
        switch strength {
        case "strong": return 0.30
        case "moderate": return 0.18
        default: return 0.08
        }
    }
}

#Preview("Research library") {
    NavigationStack {
        ResearchLibraryView()
    }
}
