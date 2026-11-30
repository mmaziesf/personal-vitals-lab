import Foundation
import WatchConnectivity
import VitalsCore

/// Receives event logs queued by the watch. Delivery is idempotent on `clientUUID`.
final class PhoneEventReceiver: NSObject, WCSessionDelegate {
    var onPayload: ((Data) -> Void)?

    func start() {
        guard WCSession.isSupported() else { return }
        let session = WCSession.default
        session.delegate = self
        session.activate()
    }

    func session(
        _ session: WCSession,
        activationDidCompleteWith activationState: WCSessionActivationState,
        error: Error?
    ) {}

    func sessionDidBecomeInactive(_ session: WCSession) {}

    func sessionDidDeactivate(_ session: WCSession) {
        WCSession.default.activate()
    }

    func session(_ session: WCSession, didReceiveUserInfo userInfo: [String: Any] = [:]) {
        deliver(userInfo)
    }

    func session(_ session: WCSession, didReceiveMessage message: [String: Any]) {
        deliver(message)
    }

    private func deliver(_ payload: [String: Any]) {
        guard let data = payload[WatchEventCoding.userInfoKey] as? Data else { return }
        onPayload?(data)
    }
}
