import Foundation

/// Walks each vital type from its saved anchor until the source reports it is caught up.
///
/// Deletions, samples, heartbeat series, and ECGs in a page are committed before the new
/// anchor is stored. A later failure retries the same page; inserts are idempotent by HealthKit UUID.
public actor IngestCoordinator {
    private let database: VitalsDatabase
    private let source: any HealthIngestSource
    private let now: @Sendable () -> Date
    private let pageCap: Int
    private var currentSync: Task<[TypeSyncReport], Never>?

    public init(
        database: VitalsDatabase,
        source: any HealthIngestSource,
        now: @escaping @Sendable () -> Date = { Date() },
        pageCap: Int = 100_000
    ) {
        self.database = database
        self.source = source
        self.now = now
        self.pageCap = pageCap
    }

    /// Coalesces overlapping calls so a launch and a foreground event share one pass.
    public func sync(types: [VitalTypeDescriptor]) async -> [TypeSyncReport] {
        if let currentSync {
            return await currentSync.value
        }
        let task = Task<[TypeSyncReport], Never> {
            await self.performSync(types: types)
        }
        currentSync = task
        let reports = await task.value
        currentSync = nil
        return reports
    }

    private func performSync(types: [VitalTypeDescriptor]) async -> [TypeSyncReport] {
        for type in types {
            do {
                try await syncOne(type)
            } catch {
                let text = String(Self.describe(error).prefix(500))
                try? database.recordSyncError(typeIdentifier: type.identifier, message: text, at: now())
            }
        }
        return (try? database.reports(for: types)) ?? []
    }

    private static func describe(_ error: Error) -> String {
        if let localized = error as? LocalizedError, let description = localized.errorDescription {
            return description
        }
        return String(describing: error)
    }

    private func syncOne(_ type: VitalTypeDescriptor) async throws {
        var pages = 0
        while true {
            pages += 1
            if pages > pageCap {
                throw VitalsError.syncLimitReached(type.identifier)
            }
            let previous = try database.anchorBlob(for: type.identifier)
            let batch = try await source.fetchNext(typeIdentifier: type.identifier, anchor: previous)
            try database.apply(batch: batch, typeIdentifier: type.identifier, syncedAt: now())
            if batch.exhausted {
                return
            }
            if batch.newAnchor == nil || batch.newAnchor == previous {
                throw VitalsError.anchorDidNotAdvance(type.identifier)
            }
        }
    }
}
