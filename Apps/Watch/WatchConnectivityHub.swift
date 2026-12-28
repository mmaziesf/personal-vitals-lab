import Foundation
import WatchConnectivity
import VitalsCore

/// One `WCSession` delegate for event logs and raw-sensor file transfers.
final class WatchConnectivityHub: NSObject, WCSessionDelegate {
    var onPendingCountChange: ((Int) -> Void)?

    private let fileManager = FileManager.default
    private var pendingFiles: [URL] = []

    var pendingCount: Int { pendingFiles.count }

    func start() {
        guard WCSession.isSupported() else { return }
        let session = WCSession.default
        session.delegate = self
        session.activate()
        reloadPending()
        flushFiles()
    }

    func send(event envelope: WatchEventEnvelope) {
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

    func enqueueSession(_ manifest: RawSensorSessionManifest) throws {
        let url = try outboxDirectory().appendingPathComponent("\(manifest.sessionID)-session.json")
        try RawSensorSessionCodec.encode(manifest).write(to: url, options: .atomic)
        pendingFiles.append(url)
        notify()
        flushFiles()
    }

    func enqueueChunk(_ chunk: RawSensorChunk) throws {
        let url = try outboxDirectory().appendingPathComponent("\(chunk.chunkID).json")
        try RawSensorChunkCodec.encode(chunk).write(to: url, options: .atomic)
        pendingFiles.append(url)
        notify()
        flushFiles()
    }

    func flushFiles() {
        guard WCSession.isSupported() else { return }
        let session = WCSession.default
        guard session.activationState == .activated else { return }
        let outstanding = Set(session.outstandingFileTransfers.map(\.file.fileURL))
        for url in pendingFiles where !outstanding.contains(url) {
            session.transferFile(url, metadata: metadata(for: url))
        }
    }

    func session(
        _ session: WCSession,
        activationDidCompleteWith activationState: WCSessionActivationState,
        error: Error?
    ) {
        flushFiles()
    }

    func session(_ session: WCSession, didFinish fileTransfer: WCSessionFileTransfer, error: Error?) {
        guard error == nil else { return }
        let url = fileTransfer.file.fileURL
        try? fileManager.removeItem(at: url)
        pendingFiles.removeAll { $0 == url }
        notify()
    }

    private func metadata(for url: URL) -> [String: Any] {
        let name = url.deletingPathExtension().lastPathComponent
        if name.hasSuffix("-session") {
            let sessionID = String(name.dropLast("-session".count))
            return RawSensorTransfer.fileMetadata(kind: .session, sessionID: sessionID, chunkID: nil)
        }
        let sessionID = (try? RawSensorChunkCodec.decode(Data(contentsOf: url)))?.sessionID ?? ""
        return RawSensorTransfer.fileMetadata(kind: .chunk, sessionID: sessionID, chunkID: name)
    }

    private func outboxDirectory() throws -> URL {
        let base = try fileManager.url(
            for: .applicationSupportDirectory,
            in: .userDomainMask,
            appropriateFor: nil,
            create: true
        )
        let directory = base.appendingPathComponent("PersonalVitalsLab/raw-outbox", isDirectory: true)
        try fileManager.createDirectory(at: directory, withIntermediateDirectories: true)
        return directory
    }

    private func reloadPending() {
        pendingFiles = ((try? fileManager.contentsOfDirectory(at: outboxDirectory(), includingPropertiesForKeys: nil)) ?? [])
            .filter { $0.pathExtension == "json" }
    }

    private func notify() {
        let count = pendingFiles.count
        DispatchQueue.main.async { [weak self] in
            self?.onPendingCountChange?(count)
        }
    }
}
