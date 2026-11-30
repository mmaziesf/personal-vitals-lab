import Foundation

public enum VitalCatalog {
    public static let heartbeatSeriesIdentifier = "HKDataTypeIdentifierHeartbeatSeries"
    public static let electrocardiogramIdentifier = "HKDataTypeIdentifierElectrocardiogram"
    public static let workoutIdentifier = "HKWorkoutTypeIdentifier"

    public static let all: [VitalTypeDescriptor] = heart + respirationOxygenTemperature + rhythm
        + fitness + gait + activity + audio + body + categories + series

    public static func descriptor(for identifier: String) -> VitalTypeDescriptor? {
        all.first { $0.identifier == identifier }
    }

    private static func quantity(
        _ identifier: String,
        _ name: String,
        unit: String,
        percent: Bool = false
    ) -> VitalTypeDescriptor {
        VitalTypeDescriptor(
            identifier: identifier,
            displayName: name,
            kind: .quantity,
            unit: unit,
            healthKitPercentFraction: percent
        )
    }

    private static let heart: [VitalTypeDescriptor] = [
        quantity("HKQuantityTypeIdentifierHeartRate", "Heart rate", unit: "count/min"),
        quantity("HKQuantityTypeIdentifierRestingHeartRate", "Resting heart rate", unit: "count/min"),
        quantity("HKQuantityTypeIdentifierWalkingHeartRateAverage", "Walking heart rate average", unit: "count/min"),
        quantity("HKQuantityTypeIdentifierHeartRateVariabilitySDNN", "Heart rate variability (SDNN)", unit: "ms"),
        quantity("HKQuantityTypeIdentifierHeartRateRecoveryOneMinute", "Heart rate recovery (1 min)", unit: "count/min"),
    ]

    private static let respirationOxygenTemperature: [VitalTypeDescriptor] = [
        quantity("HKQuantityTypeIdentifierRespiratoryRate", "Respiratory rate", unit: "count/min"),
        quantity("HKQuantityTypeIdentifierOxygenSaturation", "Oxygen saturation", unit: "%", percent: true),
        quantity("HKQuantityTypeIdentifierPeripheralPerfusionIndex", "Perfusion index", unit: "%", percent: true),
        quantity("HKQuantityTypeIdentifierAppleSleepingWristTemperature", "Sleeping wrist temperature", unit: "degC"),
        quantity("HKQuantityTypeIdentifierBodyTemperature", "Body temperature", unit: "degC"),
    ]

    private static let rhythm: [VitalTypeDescriptor] = [
        quantity("HKQuantityTypeIdentifierAtrialFibrillationBurden", "AFib burden", unit: "%", percent: true),
    ]

    private static let fitness: [VitalTypeDescriptor] = [
        quantity("HKQuantityTypeIdentifierVO2Max", "VO2 max", unit: "mL/(kg*min)"),
        quantity("HKQuantityTypeIdentifierPhysicalEffort", "Physical effort", unit: "kcal/(kg*hr)"),
    ]

    private static let gait: [VitalTypeDescriptor] = [
        quantity("HKQuantityTypeIdentifierAppleWalkingSteadiness", "Walking steadiness", unit: "%", percent: true),
        quantity("HKQuantityTypeIdentifierWalkingSpeed", "Walking speed", unit: "m/s"),
        quantity("HKQuantityTypeIdentifierWalkingStepLength", "Walking step length", unit: "m"),
        quantity("HKQuantityTypeIdentifierWalkingAsymmetryPercentage", "Walking asymmetry", unit: "%", percent: true),
        quantity("HKQuantityTypeIdentifierWalkingDoubleSupportPercentage", "Walking double support", unit: "%", percent: true),
        quantity("HKQuantityTypeIdentifierStairAscentSpeed", "Stair ascent speed", unit: "m/s"),
        quantity("HKQuantityTypeIdentifierStairDescentSpeed", "Stair descent speed", unit: "m/s"),
        quantity("HKQuantityTypeIdentifierSixMinuteWalkTestDistance", "Six-minute walk distance", unit: "m"),
        quantity("HKQuantityTypeIdentifierNumberOfTimesFallen", "Number of times fallen", unit: "count"),
    ]

    private static let activity: [VitalTypeDescriptor] = [
        quantity("HKQuantityTypeIdentifierStepCount", "Steps", unit: "count"),
        quantity("HKQuantityTypeIdentifierDistanceWalkingRunning", "Walking + running distance", unit: "m"),
        quantity("HKQuantityTypeIdentifierFlightsClimbed", "Flights climbed", unit: "count"),
        quantity("HKQuantityTypeIdentifierActiveEnergyBurned", "Active energy", unit: "kcal"),
        quantity("HKQuantityTypeIdentifierAppleExerciseTime", "Exercise time", unit: "min"),
        quantity("HKQuantityTypeIdentifierAppleStandTime", "Stand time", unit: "min"),
    ]

    private static let audio: [VitalTypeDescriptor] = [
        quantity("HKQuantityTypeIdentifierEnvironmentalAudioExposure", "Environmental audio exposure", unit: "dBASPL"),
        quantity("HKQuantityTypeIdentifierHeadphoneAudioExposure", "Headphone audio exposure", unit: "dBASPL"),
    ]

    private static let body: [VitalTypeDescriptor] = [
        quantity("HKQuantityTypeIdentifierBloodPressureSystolic", "Blood pressure systolic", unit: "mmHg"),
        quantity("HKQuantityTypeIdentifierBloodPressureDiastolic", "Blood pressure diastolic", unit: "mmHg"),
    ]

    private static let categories: [VitalTypeDescriptor] = [
        VitalTypeDescriptor(identifier: "HKCategoryTypeIdentifierSleepAnalysis", displayName: "Sleep analysis", kind: .category, unit: nil),
        VitalTypeDescriptor(identifier: "HKCategoryTypeIdentifierHighHeartRateEvent", displayName: "High heart rate event", kind: .category, unit: nil),
        VitalTypeDescriptor(identifier: "HKCategoryTypeIdentifierLowHeartRateEvent", displayName: "Low heart rate event", kind: .category, unit: nil),
        VitalTypeDescriptor(identifier: "HKCategoryTypeIdentifierIrregularHeartRhythmEvent", displayName: "Irregular rhythm event", kind: .category, unit: nil),
        VitalTypeDescriptor(identifier: "HKCategoryTypeIdentifierAppleWalkingSteadinessEvent", displayName: "Walking steadiness event", kind: .category, unit: nil),
        VitalTypeDescriptor(identifier: "HKCategoryTypeIdentifierEnvironmentalAudioExposureEvent", displayName: "Environmental audio event", kind: .category, unit: nil),
        VitalTypeDescriptor(identifier: "HKCategoryTypeIdentifierHeadphoneAudioExposureEvent", displayName: "Headphone audio event", kind: .category, unit: nil),
    ]

    private static let series: [VitalTypeDescriptor] = [
        VitalTypeDescriptor(identifier: heartbeatSeriesIdentifier, displayName: "Heartbeat series (beat-to-beat)", kind: .heartbeatSeries, unit: nil),
        VitalTypeDescriptor(identifier: electrocardiogramIdentifier, displayName: "Electrocardiogram", kind: .electrocardiogram, unit: nil),
        VitalTypeDescriptor(identifier: workoutIdentifier, displayName: "Workouts", kind: .workout, unit: "s"),
    ]
}
