import Foundation

/// Names for HealthKit category and ECG raw values.
///
/// The integers are Apple's documented raw values so this mapping can be tested without HealthKit.
public enum CategoryValues {
    public static func describe(typeIdentifier: String, rawValue: Int) -> String {
        switch typeIdentifier {
        case "HKCategoryTypeIdentifierSleepAnalysis":
            return sleepStage(rawValue)
        case "HKCategoryTypeIdentifierAppleWalkingSteadinessEvent":
            return walkingSteadinessEvent(rawValue)
        default:
            return "value(\(rawValue))"
        }
    }

    /// `HKCategoryValueSleepAnalysis` raw values.
    public static func sleepStage(_ rawValue: Int) -> String {
        switch rawValue {
        case 0: return "inBed"
        case 1: return "asleepUnspecified"
        case 2: return "awake"
        case 3: return "asleepCore"
        case 4: return "asleepDeep"
        case 5: return "asleepREM"
        default: return "unknown(\(rawValue))"
        }
    }

    /// `HKCategoryValueAppleWalkingSteadinessEvent` raw values.
    public static func walkingSteadinessEvent(_ rawValue: Int) -> String {
        switch rawValue {
        case 1: return "initialLow"
        case 2: return "repeatLow"
        case 3: return "initialVeryLow"
        case 4: return "repeatVeryLow"
        default: return "unknown(\(rawValue))"
        }
    }

    /// `HKElectrocardiogram.Classification` raw values.
    public static func electrocardiogramClassification(_ rawValue: Int) -> String {
        switch rawValue {
        case 0: return "notSet"
        case 1: return "sinusRhythm"
        case 2: return "atrialFibrillation"
        case 3: return "inconclusiveLowHeartRate"
        case 4: return "inconclusiveHighHeartRate"
        case 5: return "inconclusivePoorReading"
        case 6: return "inconclusiveOther"
        case 100: return "unrecognized"
        default: return "unknown(\(rawValue))"
        }
    }

    /// `HKElectrocardiogram.SymptomsStatus` raw values.
    public static func electrocardiogramSymptoms(_ rawValue: Int) -> String {
        switch rawValue {
        case 0: return "notSet"
        case 1: return "none"
        case 2: return "present"
        default: return "unknown(\(rawValue))"
        }
    }
}
