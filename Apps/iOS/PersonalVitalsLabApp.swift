import SwiftUI
import VitalsCore

@main
struct PersonalVitalsLabApp: App {
    @StateObject private var model = AppModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
                .task { await model.onLaunch() }
                .onChange(of: scenePhase) { _, phase in
                    if phase == .active {
                        Task {
                            await model.syncIfAuthorized()
                            model.reloadRawSessions()
                        }
                    }
                }
        }
    }
}
