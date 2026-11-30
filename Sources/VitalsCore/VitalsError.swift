import Foundation

public enum VitalsError: Error, Equatable, CustomStringConvertible, LocalizedError {
    case emptyTitle
    case severityOutOfRange
    case endBeforeStart
    case invalidSample(String)
    case syncLimitReached(String)
    case anchorDidNotAdvance(String)
    case healthDataUnavailable
    case unknownVitalType(String)
    case message(String)

    public var description: String {
        switch self {
        case .emptyTitle:
            return "Enter a title for the event."
        case .severityOutOfRange:
            return "Severity must be between 0 and 10."
        case .endBeforeStart:
            return "The end time is before the start time."
        case .invalidSample(let detail):
            return "Invalid sample: \(detail)"
        case .syncLimitReached(let type):
            return "Sync stopped after too many pages for \(type)."
        case .anchorDidNotAdvance(let type):
            return "Sync anchor did not advance for \(type)."
        case .healthDataUnavailable:
            return "Health data is not available on this device."
        case .unknownVitalType(let type):
            return "Unknown HealthKit type \(type)."
        case .message(let text):
            return text
        }
    }

    public var errorDescription: String? { description }
}
