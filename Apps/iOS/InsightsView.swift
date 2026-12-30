import SwiftUI
import UniformTypeIdentifiers
import VitalsCore

/// Insights tab: on-device trend arrows, the imported lab report from the Jetson, and guides.
/// Research resemblance only, for personal experiments. Not a diagnosis or medical advice.
@MainActor
final class InsightsModel: ObservableObject {
    @Published var reportState: InsightsReportState = .empty
    @Published var trends: [MetricTrend] = []
    @Published var trendsLoading = false
    @Published var trendsUpdated: Date?
    @Published var message: String?

    private let store: LabReportStore?

    init() {
        let store = try? LabReportStore.applicationSupport()
        self.store = store
        if let store {
            reportState = InsightsReportState.resolve(store: store)
        }
    }

    func importReport(from url: URL) {
        guard let store else {
            message = "App storage is not available."
            return
        }
        let scoped = url.startAccessingSecurityScopedResource()
        defer {
            if scoped { url.stopAccessingSecurityScopedResource() }
        }
        do {
            let report = try store.importReport(from: url)
            reportState = .loaded(report)
            message = "Imported a lab report with \(report.stretches.count) flagged stretches."
        } catch {
            message = "Could not import: \(error.localizedDescription)"
        }
    }

    func deleteReport() {
        guard let store else { return }
        do {
            try store.delete()
            reportState = .empty
        } catch {
            message = "Could not delete: \(error.localizedDescription)"
        }
    }

    func refreshTrends(database: VitalsDatabase?) async {
        guard let database, !trendsLoading else { return }
        trendsLoading = true
        let now = Date()
        let calendar = Calendar.current
        let computed = await Task.detached(priority: .userInitiated) {
            try? MetricTrendCalculator.compute(database: database, now: now, calendar: calendar)
        }.value
        trends = computed ?? []
        trendsUpdated = now
        trendsLoading = false
    }

    func trend(for metric: TrendMetric?) -> MetricTrend? {
        guard let metric else { return nil }
        return trends.first { $0.metric == metric }
    }
}

struct InsightsView: View {
    @EnvironmentObject private var model: AppModel
    @StateObject private var insights = InsightsModel()
    @State private var importing = false
    @State private var confirmDelete = false

    var body: some View {
        NavigationStack {
            List {
                Section {
                    DisclaimerText()
                }
                Section {
                    NavigationLink {
                        MeasurementsGuideView(insights: insights)
                    } label: {
                        Label("What the app measures", systemImage: "book")
                    }
                    NavigationLink {
                        ResearchLibraryView()
                    } label: {
                        Label("Research library", systemImage: "books.vertical")
                    }
                    NavigationLink {
                        PipelineExplainerView()
                    } label: {
                        Label("How your data flows", systemImage: "arrow.triangle.branch")
                    }
                }
                trendSection
                reportSection
            }
            .navigationTitle("Insights")
            .toolbar {
                ToolbarItem(placement: .primaryAction) {
                    Button {
                        importing = true
                    } label: {
                        Label("Import lab report", systemImage: "square.and.arrow.down")
                    }
                }
            }
            .fileImporter(isPresented: $importing, allowedContentTypes: [.json]) { result in
                switch result {
                case .success(let url):
                    insights.importReport(from: url)
                case .failure(let error):
                    insights.message = error.localizedDescription
                }
            }
            .confirmationDialog("Delete the imported lab report from this iPhone?", isPresented: $confirmDelete, titleVisibility: .visible) {
                Button("Delete report", role: .destructive) {
                    insights.deleteReport()
                }
            }
            .alert("Insights", isPresented: Binding(
                get: { insights.message != nil },
                set: { if !$0 { insights.message = nil } }
            )) {
                Button("OK", role: .cancel) {}
            } message: {
                Text(insights.message ?? "")
            }
            .task { await insights.refreshTrends(database: model.vitalsDatabase) }
            .refreshable { await insights.refreshTrends(database: model.vitalsDatabase) }
        }
    }

    private var trendSection: some View {
        Section {
            if insights.trendsLoading && insights.trends.isEmpty {
                ProgressView("Reading synced data")
            } else if insights.trends.isEmpty {
                Text("No synced data yet. Sync on the Sync tab, then pull down to refresh.")
                    .foregroundStyle(.secondary)
            }
            ForEach(insights.trends) { trend in
                TrendRow(trend: trend)
            }
        } header: {
            Text("Last 7 nights vs your usual")
        } footer: {
            Text("Compares the middle of your last 7 nights with the 28 nights before. \"A bit\" means 1 to 2 times your normal spread, \"well\" means 2 or more (robust z, median and MAD; see Details). Computed on this iPhone from synced data.")
        }
    }

    @ViewBuilder
    private var reportSection: some View {
        switch insights.reportState {
        case .empty:
            Section("Lab report") {
                EmptyReportView { importing = true }
            }
        case .failed(let message):
            Section("Lab report") {
                Text("The saved report could not be read: \(message)")
                    .foregroundStyle(.secondary)
                Button("Import lab report") { importing = true }
                Button("Delete report", role: .destructive) { confirmDelete = true }
            }
        case .loaded(let report):
            Section {
                ReportSummaryView(report: report)
            } header: {
                Text("Lab report")
            }
            Section("Flagged stretches") {
                if report.stretches.isEmpty {
                    Text("No flagged stretches in this report.")
                        .foregroundStyle(.secondary)
                }
                ForEach(report.stretches) { stretch in
                    StretchCard(stretch: stretch, threshold: report.matching.threshold)
                }
            }
            if let trends = report.slowTrends {
                SlowTrendSections(trends: trends)
            }
            Section {
                Button("Import a newer report") { importing = true }
                Button("Delete report", role: .destructive) { confirmDelete = true }
            } footer: {
                Text("The report is stored only in this app on this iPhone, with complete file protection, and is not included in backups.")
            }
        }
    }
}

struct DisclaimerText: View {
    var body: some View {
        Label {
            Text(LabReport.disclaimer)
                .font(.footnote)
        } icon: {
            Image(systemName: "info.circle")
        }
        .foregroundStyle(.secondary)
    }
}

struct TrendArrow: View {
    let direction: TrendDirection

    var body: some View {
        Image(systemName: direction.systemImage)
            .font(.body.weight(.semibold))
            .foregroundStyle(direction == .flat || direction == .unknown ? Color.secondary : Color.indigo)
            .accessibilityLabel(Text(direction.word))
    }
}

struct TrendRow: View {
    let trend: MetricTrend

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                if let result = trend.result {
                    TrendArrow(direction: result.direction)
                } else {
                    Image(systemName: "minus")
                        .foregroundStyle(.tertiary)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(trend.metric.title)
                        .font(.body)
                    if let words = trend.plainWords {
                        Text(words)
                            .font(.subheadline.weight(.semibold))
                    }
                    Text(trend.valueText)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
            }
            .accessibilityElement(children: .combine)
            .accessibilityHint(Text(trend.detailText ?? ""))
            if let detail = trend.detailText {
                DisclosureGroup("Details") {
                    Text(detail)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .font(.caption)
            }
        }
    }
}

struct EmptyReportView: View {
    let onImport: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(InsightsReportState.emptyTitle)
                .font(.headline)
            Text("The research matcher runs on your Jetson, not on this iPhone. To see its results here:")
                .font(.subheadline)
                .foregroundStyle(.secondary)
            ForEach(Array(InsightsReportState.emptySteps.enumerated()), id: \.offset) { index, step in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text("\(index + 1).")
                        .font(.subheadline.monospacedDigit())
                    Text(step)
                        .font(.subheadline)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Button("Import lab report", action: onImport)
                .buttonStyle(.borderedProminent)
        }
        .padding(.vertical, 4)
    }
}

struct ReportSummaryView: View {
    let report: LabReport

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let date = report.generatedDate {
                Text("Report from \(date.formatted(date: .abbreviated, time: .shortened))")
                    .font(.headline)
            } else {
                Text("Report from \(report.generatedAt)")
                    .font(.headline)
            }
            Text("\(report.stretches.count) flagged stretches, \(report.matchedCount) resembling a published pattern.")
                .font(.subheadline)
            if let manifest = report.manifest {
                Label(manifest.integrityLine, systemImage: manifest.integrityPassed ? "checkmark.shield" : "exclamationmark.shield")
                    .font(.footnote)
                    .foregroundStyle(manifest.integrity == "pass" ? Color.green : manifest.integrityPassed ? Color.orange : Color.red)
                    .fixedSize(horizontal: false, vertical: true)
                Text(manifest.shortLine)
                    .font(.caption.monospaced())
                    .foregroundStyle(.secondary)
            }
            Text("How stretches are flagged")
                .font(.subheadline.weight(.semibold))
                .padding(.top, 4)
            ForEach(report.detector.plain, id: \.self) { line in
                Text("• \(line)")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Text("How resemblance is scored")
                .font(.subheadline.weight(.semibold))
                .padding(.top, 4)
            Text(report.matching.plain)
                .font(.footnote)
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            if report.watchTier.starts > 0 {
                Text("Watch tier: \(report.watchTier.starts) single unusual nights, \(report.watchTier.withMatch) resembling a published pattern. \(report.watchTier.plain)")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            DisclaimerText()
                .padding(.top, 4)
        }
        .padding(.vertical, 4)
    }
}

#Preview("Insights, empty") {
    InsightsView()
        .environmentObject(AppModel())
}
