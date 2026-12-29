import SwiftUI
import VitalsCore

struct RootView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        Group {
            if let loadError = model.loadError {
                ContentUnavailableView("Database unavailable", systemImage: "externaldrive.badge.xmark", description: Text(loadError))
            } else if !model.authorizationRequested {
                OnboardingView()
            } else {
                TabView {
                    SyncStatusView()
                        .tabItem { Label("Sync", systemImage: "heart.text.square") }
                    EventLogView()
                        .tabItem { Label("Log", systemImage: "list.bullet.clipboard") }
                    RawSessionView()
                        .tabItem { Label("Raw", systemImage: "waveform.path.ecg") }
                    ExportView()
                        .tabItem { Label("Export", systemImage: "square.and.arrow.up") }
                    InsightsView()
                        .tabItem { Label("Insights", systemImage: "lightbulb") }
                }
            }
        }
        .alert("Personal Vitals", isPresented: Binding(
            get: { model.banner != nil },
            set: { if !$0 { model.banner = nil } }
        )) {
            Button("OK", role: .cancel) {}
        } message: {
            Text(model.banner ?? "")
        }
    }
}

struct OnboardingView: View {
    @EnvironmentObject private var model: AppModel

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text("Personal Vitals Lab")
                        .font(.largeTitle.bold())
                    Text(VitalsCopy.notAMedicalDevice)
                        .font(.body)
                    Text("This copy stays on your devices. Sync runs when you open the iPhone app. Background delivery is off in this build.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                    VStack(alignment: .leading, spacing: 8) {
                        Text("Health access covers")
                            .font(.headline)
                        Text("Heart rate, resting and walking heart rate, HRV, beat-to-beat intervals, respiratory rate, oxygen saturation, wrist temperature, sleep stages, ECG, AFib burden, VO2 max, walking steadiness and gait, steps, energy, exercise time, and audio exposure.")
                            .font(.subheadline)
                            .foregroundStyle(.secondary)
                    }
                    if model.healthAvailable {
                        Button("Enable Health access") {
                            Task { await model.requestHealthAccess() }
                        }
                        .buttonStyle(.borderedProminent)
                    } else {
                        Text("Health data is not available on this device. You can still log events.")
                            .font(.callout)
                    }
                    Button("Continue without Health") {
                        model.continueWithoutHealth()
                    }
                }
                .padding()
                .frame(maxWidth: 560, alignment: .leading)
            }
            .navigationTitle("Welcome")
            .navigationBarTitleDisplayMode(.inline)
        }
    }
}
