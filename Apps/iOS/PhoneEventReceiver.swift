import Foundation
import WatchConnectivity
import VitalsCore

/// Receives event logs and raw-sensor files from the watch.
/// Chunk ingest is idempotent on `chunkID`.
final class PhoneEventReceiver: NSObject, WCSessionDelegate {
    var onPayload: ((Data) -> Void)?
    var onRawFile: ((Data, [String: Any]) -> Void)?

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

    func session(_ session: WCSession, didReceive file: WCSessionFile) {
        guard let metadata = file.metadata else { return }
        guard let data = try? Data(contentsOf: file.fileURL) else { return }
        onRawFile?(data, metadata)
    }

    private func deliver(_ payload: [String: Any]) {
        guard let data = payload[WatchEventCoding.userInfoKey] as? Data else { return }
        onPayload?(data)
    }
}
