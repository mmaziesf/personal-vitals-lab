import Foundation

#if canImport(HealthKit)
import HealthKit

/// Optional HealthKit background delivery.
///
/// The default app does not turn this on. A free Personal Team build stays signable
/// because the background-delivery entitlement and the `healthkit` background mode
/// are absent. See `docs/healthkit-background-delivery.md`.
///
/// When `VitalsEnableHealthKitBackgroundDelivery` is true in Info.plist, `startIfConfigured`
/// registers an `HKObserverQuery` per type and asks HealthKit for hourly wakes.
/// Each wake runs an incremental sync for that type, then calls the completion handler.
public final class HealthKitBackgroundDelivery: @unchecked Sendable {
    public static let shared = HealthKitBackgroundDelivery()

    private let lock = NSLock()
    private var queries: [HKObserverQuery] = []
    private var started = false

    public init() {}

    public static var isEnabled: Bool {
        let value = Bundle.main.object(forInfoDictionaryKey: "VitalsEnableHealthKitBackgroundDelivery")
        if let flag = value as? Bool {
            return flag
        }
        if let number = value as? NSNumber {
            return number.boolValue
        }
        return false
    }

    public func startIfConfigured(store: HKHealthStore, coordinator: IngestCoordinator) {
        guard Self.isEnabled else { return }
        lock.lock()
        defer { lock.unlock() }
        guard !started else { return }
        started = true
        for descriptor in VitalCatalog.all {
            guard let sampleType = HealthKitTypeMap.sampleType(for: descriptor.identifier) else { continue }
            let type = descriptor
            store.enableBackgroundDelivery(for: sampleType, frequency: .hourly) { _, _ in
                // Errors here mean the entitlement or background mode is still missing.
                // The foreground sync path keeps working either way.
            }
            let query = HKObserverQuery(sampleType: sampleType, predicate: nil) { _, completion, _ in
                Task {
                    _ = await coordinator.sync(types: [type])
                    completion()
                }
            }
            queries.append(query)
            store.execute(query)
        }
    }
}
#endif
