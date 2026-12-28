import SwiftUI

@main
struct PersonalVitalsWatchApp: App {
    @StateObject private var model = WatchModel()

    var body: some Scene {
        WindowGroup {
            WatchRootView()
                .environmentObject(model)
                .task { model.start() }
        }
    }
}
