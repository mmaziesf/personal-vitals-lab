import SwiftUI
import VitalsCore

/// "What the app measures": one plain-English card per metric.
struct MeasurementsGuideView: View {
    @ObservedObject var insights: InsightsModel

    var body: some View {
        List {
            Section {
                Text("What each measurement is, how Apple Watch takes it, and what published studies link it to. Study findings describe groups of people, not you.")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            ForEach(MeasurementGuide.entries) { entry in
                Section {
                    MeasurementCard(entry: entry, trend: insights.trend(for: entry.trendMetric))
                }
            }
            Section {
                DisclaimerText()
            }
        }
        .navigationTitle("What the app measures")
        .navigationBarTitleDisplayMode(.inline)
    }
}

struct MeasurementCard: View {
    let entry: MeasurementGuideEntry
    let trend: MetricTrend?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(entry.title, systemImage: entry.systemImage)
                .font(.headline)
            Text(entry.whatItIs)
                .font(.subheadline)
                .fixedSize(horizontal: false, vertical: true)
            GuideLine(title: "How it is measured", text: entry.howMeasured)
            if entry.trendMetric != nil {
                GuideLine(title: "Your usual range", text: usualRange)
            }
            GuideLine(title: "In research", text: entry.researchDirection)
            GuideLine(title: "Why the lab uses it", text: entry.whyTheLabUsesIt)
            Text(entry.identifiers.joined(separator: "\n"))
                .font(.caption2.monospaced())
                .foregroundStyle(.tertiary)
                .textSelection(.enabled)
        }
        .padding(.vertical, 4)
    }

    private var usualRange: String {
        guard let trend, let result = trend.result else {
            return "Not enough synced nights yet (needs 10 of the last 28)."
        }
        let metric = trend.metric
        return "\(metric.format(result.baselineLow))–\(metric.format(result.baselineHigh)) \(metric.unit), middle half of your last 28 nights (from this iPhone)."
    }
}

struct GuideLine: View {
    let title: String
    let text: String

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
            Text(text)
                .font(.subheadline)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// "How your data flows": Watch -> Health -> this app -> home computer -> Jetson -> report -> import.
struct PipelineExplainerView: View {
    var body: some View {
        List {
            Section {
                ForEach(PipelineSteps.steps) { step in
                    HStack(alignment: .top, spacing: 12) {
                        VStack(spacing: 4) {
                            Image(systemName: step.systemImage)
                                .font(.title3)
                                .foregroundStyle(Color.indigo)
                                .frame(minWidth: 32)
                            if step.id < PipelineSteps.steps.count {
                                Image(systemName: "arrow.down")
                                    .font(.caption)
                                    .foregroundStyle(.tertiary)
                            }
                        }
                        VStack(alignment: .leading, spacing: 2) {
                            Text("\(step.id). \(step.title)")
                                .font(.headline)
                            Text(step.detail)
                                .font(.subheadline)
                                .foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .accessibilityElement(children: .combine)
                }
            } header: {
                Text("Steps")
            }
            Section("What stays private") {
                Text(PipelineSteps.staysPrivate)
                    .font(.subheadline)
            }
            Section("Where the research comes from") {
                Text(PipelineSteps.evidenceSource)
                    .font(.subheadline)
            }
            Section {
                DisclaimerText()
            }
        }
        .navigationTitle("How your data flows")
        .navigationBarTitleDisplayMode(.inline)
    }
}

#Preview("Measurements guide") {
    NavigationStack {
        MeasurementsGuideView(insights: InsightsModel())
    }
}

#Preview("Pipeline") {
    NavigationStack {
        PipelineExplainerView()
    }
}
