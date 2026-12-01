import Foundation
import WatchConnectivity
import VitalsCore

final class WatchEventSender: NSObject, WCSessionDelegate {
    func start() {
        guard WCSession.isSupported() else { return }
        let session = WCSession.default
        session.delegate = self
        session.activate()
    }

    func send(_ envelope: WatchEventEnvelope) {
        guard WCSession.isSupported(), let data = try? WatchEventCoding.encode(envelope) else { return }
        let payload = [WatchEventCoding.userInfoKey: data]
        let session = WCSession.default
        if session.activationState == .activated && session.isReachable {
            session.sendMessage(payload, replyHandler: nil) { _ in
                session.transferUserInfo(payload)
            }
        } else {
            session.transferUserInfo(payload)
        }
    }

    func session(
        _ session: WCSession,
        activationDidCompleteWith activationState: WCSessionActivationState,
        error: Error?
    ) {}
}
