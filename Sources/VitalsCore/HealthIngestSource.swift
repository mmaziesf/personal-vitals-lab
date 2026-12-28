import Foundation

/// A page of health data. The HealthKit implementation and the unit-test fake both use this.
public protocol HealthIngestSource: Sendable {
    func fetchNext(typeIdentifier: String, anchor: Data?) async throws -> IngestBatch
}
