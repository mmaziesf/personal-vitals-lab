import Foundation

/// Progress snapshot for a running export.
public struct ExportProgress: Sendable, Equatable {
    /// Relative path of the file being written, or "zip" while the archive is built.
    public var currentFile: String
    /// Rows written to the current file so far.
    public var rowsWritten: Int
    /// Rows written across all files so far.
    public var totalRows: Int
    public var filesCompleted: Int
    public var filesTotal: Int

    public init(currentFile: String, rowsWritten: Int, totalRows: Int, filesCompleted: Int, filesTotal: Int) {
        self.currentFile = currentFile
        self.rowsWritten = rowsWritten
        self.totalRows = totalRows
        self.filesCompleted = filesCompleted
        self.filesTotal = filesTotal
    }
}

/// Thread-safe cancel flag shared between the UI and a background export.
public final class ExportCancellation: @unchecked Sendable {
    private let lock = NSLock()
    private var cancelled = false

    public init() {}

    public func cancel() {
        lock.lock()
        cancelled = true
        lock.unlock()
    }

    public var isCancelled: Bool {
        lock.lock()
        defer { lock.unlock() }
        return cancelled
    }
}

public enum ExportError: Error, Equatable, LocalizedError {
    case cancelled

    public var errorDescription: String? {
        switch self {
        case .cancelled: return "Export cancelled."
        }
    }
}

/// Per-export state (progress + cancellation) visible to the CSV writers through a task-local,
/// so the streaming writers can report rows and stop early without changing every signature.
final class ExportControl: @unchecked Sendable {
    @TaskLocal static var current: ExportControl?

    private let cancellation: ExportCancellation?
    private let onProgress: (@Sendable (ExportProgress) -> Void)?
    private let lock = NSLock()
    private var currentFile = ""
    private var rowsInFile = 0
    private var completedRows = 0
    private var filesCompleted = 0
    private var filesTotal = 0
    private var lastPublish = Date.distantPast
    private var fileOpen = false

    init(cancellation: ExportCancellation?, onProgress: (@Sendable (ExportProgress) -> Void)?) {
        self.cancellation = cancellation
        self.onProgress = onProgress
    }

    func setFilesTotal(_ total: Int) {
        lock.lock()
        filesTotal = total
        lock.unlock()
    }

    func checkCancellation() throws {
        if cancellation?.isCancelled == true {
            throw ExportError.cancelled
        }
    }

    func beginFile(_ name: String) throws {
        try checkCancellation()
        lock.lock()
        currentFile = name
        rowsInFile = 0
        fileOpen = true
        lock.unlock()
        publish(force: true)
    }

    /// Called after each batch with the row count written to the current file so far.
    func report(rows: Int) {
        lock.lock()
        rowsInFile = rows
        lock.unlock()
        publish(force: false)
    }

    func endFile(rows: Int) {
        lock.lock()
        rowsInFile = rows
        completedRows += rows
        filesCompleted += 1
        fileOpen = false
        lock.unlock()
        publish(force: true)
    }

    private func publish(force: Bool) {
        guard let onProgress else { return }
        lock.lock()
        let now = Date()
        guard force || now.timeIntervalSince(lastPublish) >= 0.25 else {
            lock.unlock()
            return
        }
        lastPublish = now
        let snapshot = ExportProgress(
            currentFile: currentFile,
            rowsWritten: rowsInFile,
            totalRows: completedRows + (fileOpen ? rowsInFile : 0),
            filesCompleted: filesCompleted,
            filesTotal: filesTotal
        )
        lock.unlock()
        onProgress(snapshot)
    }
}
