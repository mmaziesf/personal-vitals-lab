import Foundation

/// Plain-English cards for the "What the app measures" screen.
///
/// Every identifier here must already be in VitalCatalog (a unit test checks this), so the guide
/// never implies a new HealthKit permission. Research directions are group-level findings from
/// published studies, not statements about you. Personal experiment, not a medical device.
public struct MeasurementGuideEntry: Sendable, Identifiable, Equatable {
    public var id: String
    public var title: String
    public var systemImage: String
    public var identifiers: [String]
    public var whatItIs: String
    public var howMeasured: String
    public var researchDirection: String
    public var whyTheLabUsesIt: String
    public var trendMetric: TrendMetric?
}

public enum MeasurementGuide {
    public static let entries: [MeasurementGuideEntry] = [
        MeasurementGuideEntry(
            id: "resting-hr",
            title: "Resting heart rate",
            systemImage: "heart",
            identifiers: ["HKQuantityTypeIdentifierRestingHeartRate"],
            whatItIs: "Your heart rate when you are awake, calm and still.",
            howMeasured: "Apple Watch works it out once a day from background heart-rate readings taken while you sit or rest.",
            researchDirection: "Rises a few beats per minute in the days around many infections, after alcohol, and with heavy training.",
            whyTheLabUsesIt: "One of the most consistent early signals across wearable studies.",
            trendMetric: .restingHeartRate
        ),
        MeasurementGuideEntry(
            id: "sleep-hr",
            title: "Heart rate during sleep",
            systemImage: "bed.double",
            identifiers: ["HKQuantityTypeIdentifierHeartRate"],
            whatItIs: "The middle (median) of your heart-rate readings while you are asleep.",
            howMeasured: "Apple Watch reads heart rate in the background every few minutes. The app keeps the readings that fall inside your recorded sleep.",
            researchDirection: "Tends to rise at night before and during infections, and after evening alcohol.",
            whyTheLabUsesIt: "Sleep removes most of the noise from movement, coffee and stress.",
            trendMetric: .sleepingHeartRate
        ),
        MeasurementGuideEntry(
            id: "hrv",
            title: "Heart rate variability (HRV)",
            systemImage: "waveform.path.ecg",
            identifiers: ["HKQuantityTypeIdentifierHeartRateVariabilitySDNN", "HKDataTypeIdentifierHeartbeatSeries"],
            whatItIs: "How much the time between heartbeats varies (SDNN, in milliseconds). Higher usually means more rested.",
            howMeasured: "Apple Watch takes a short reading now and then through the day and night, not continuously. The app prefers readings taken during sleep.",
            researchDirection: "Drops with infections, inflammation, alcohol and heavy strain.",
            whyTheLabUsesIt: "Sensitive to load on the body, but noisy, so the lab looks at several nights together.",
            trendMetric: .hrv
        ),
        MeasurementGuideEntry(
            id: "respiratory-rate",
            title: "Breathing rate",
            systemImage: "lungs",
            identifiers: ["HKQuantityTypeIdentifierRespiratoryRate"],
            whatItIs: "Breaths per minute while you sleep.",
            howMeasured: "Measured only during sleep, when you wear Apple Watch to bed with sleep tracking on.",
            researchDirection: "Rises with respiratory infections, including in COVID-19 wearable studies.",
            whyTheLabUsesIt: "Very steady from night to night, so a small rise stands out.",
            trendMetric: .respiratoryRate
        ),
        MeasurementGuideEntry(
            id: "wrist-temp",
            title: "Wrist temperature during sleep",
            systemImage: "thermometer.medium",
            identifiers: ["HKQuantityTypeIdentifierAppleSleepingWristTemperature"],
            whatItIs: "Skin temperature at your wrist overnight. What matters is the change from your usual.",
            howMeasured: "Only overnight, one value per night, on Series 8 or later and Ultra. Needs Sleep Focus with sleep tracking, and about 5 nights before the first value.",
            researchDirection: "Rises a few days before or at the start of some infections, and after some vaccines. Room heat, alcohol and cycles also move it.",
            whyTheLabUsesIt: "Adds a signal that heart rate does not capture.",
            trendMetric: .wristTemperature
        ),
        MeasurementGuideEntry(
            id: "spo2",
            title: "Blood oxygen",
            systemImage: "drop",
            identifiers: ["HKQuantityTypeIdentifierOxygenSaturation"],
            whatItIs: "The percentage of oxygen your blood is carrying.",
            howMeasured: "Background readings, more often during sleep, plus any you take in the Blood Oxygen app (where available on your watch).",
            researchDirection: "Usually stays in its normal range in mild illness; it moves less than heart rate or temperature in wearable studies.",
            whyTheLabUsesIt: "A secondary check. A steady value is useful context for other changes.",
            trendMetric: .oxygenSaturation
        ),
        MeasurementGuideEntry(
            id: "sleep",
            title: "Sleep: duration, stages, regularity",
            systemImage: "moon.zzz",
            identifiers: ["HKCategoryTypeIdentifierSleepAnalysis"],
            whatItIs: "Time asleep, time in core, deep and REM sleep, and how regular your sleep times are.",
            howMeasured: "Apple Watch estimates sleep from movement and heart and breathing signals when you wear it to bed with sleep tracking on. Regularity is computed on the Jetson.",
            researchDirection: "Shorter, more broken or less regular sleep shows up around illness, after travel and with strain.",
            whyTheLabUsesIt: "Explains many other changes; poor sleep alone raises night heart rate.",
            trendMetric: .sleepDuration
        ),
        MeasurementGuideEntry(
            id: "activity",
            title: "Steps and activity rhythm",
            systemImage: "figure.walk",
            identifiers: ["HKQuantityTypeIdentifierStepCount", "HKQuantityTypeIdentifierActiveEnergyBurned", "HKQuantityTypeIdentifierAppleExerciseTime"],
            whatItIs: "Daily steps and movement, and how active your days are compared with your nights.",
            howMeasured: "Counted all day by the motion sensors in Apple Watch and iPhone. The day-night rhythm is computed on the Jetson.",
            researchDirection: "Activity often drops when people are getting sick; a flatter day-night rhythm is linked with strain.",
            whyTheLabUsesIt: "Context: hard training or a lazy week also move heart rate and HRV.",
            trendMetric: .steps
        ),
        MeasurementGuideEntry(
            id: "ecg",
            title: "ECG recordings",
            systemImage: "bolt.heart",
            identifiers: ["HKDataTypeIdentifierElectrocardiogram"],
            whatItIs: "30-second single-lead recordings you take in the ECG app, with Apple's own classification.",
            howMeasured: "Only when you start one and hold your finger on the Digital Crown.",
            researchDirection: "The lab does not interpret ECGs. They are stored as a personal record only.",
            whyTheLabUsesIt: "Context for your own notes; never used to flag anything.",
            trendMetric: nil
        ),
        MeasurementGuideEntry(
            id: "afib",
            title: "AFib History and irregular rhythm alerts",
            systemImage: "heart.text.square",
            identifiers: ["HKQuantityTypeIdentifierAtrialFibrillationBurden", "HKCategoryTypeIdentifierIrregularHeartRhythmEvent"],
            whatItIs: "Apple's weekly AFib History estimate (only if set up in the Health app) and any irregular rhythm notifications.",
            howMeasured: "From background readings, mostly when you are still. AFib History needs setup in Health and is meant for people already diagnosed with AFib.",
            researchDirection: "Large studies such as the Apple Heart Study looked at irregular rhythm notifications. The lab keeps them as context only.",
            whyTheLabUsesIt: "Records Apple's own alerts next to your other data; the lab adds no rhythm analysis.",
            trendMetric: nil
        ),
    ]

    public static var allIdentifiers: [String] { entries.flatMap(\.identifiers) }
}

/// The data path, as plain steps for the "How your data flows" screen.
public enum PipelineSteps {
    public struct Step: Sendable, Identifiable, Equatable {
        public var id: Int
        public var title: String
        public var detail: String
        public var systemImage: String
    }

    public static let steps: [Step] = [
        Step(id: 1, title: "Apple Watch", detail: "Measures heart rate, HRV, breathing, wrist temperature, blood oxygen, sleep and steps.", systemImage: "applewatch"),
        Step(id: 2, title: "Health app on iPhone", detail: "The watch syncs to Health on your iPhone.", systemImage: "heart.text.square"),
        Step(id: 3, title: "This app", detail: "Copies your Health data into a private database on this iPhone and builds an export zip on the Export tab.", systemImage: "square.and.arrow.up"),
        Step(id: 4, title: "Home computer, then Jetson", detail: "You move the zip to the XPS or Redmond PC and on to the Jetson over your home network only.", systemImage: "desktopcomputer"),
        Step(id: 5, title: "Detector and research matcher", detail: "On the Jetson: flags stretches that differ from your own baseline, then compares each one with published study patterns.", systemImage: "cpu"),
        Step(id: 6, title: "Lab report (JSON)", detail: "A small file with stretch dates, directions and citations. No daily values or raw samples.", systemImage: "doc.text"),
        Step(id: 7, title: "Import here", detail: "Send the file to this iPhone and tap Import lab report on the Insights tab.", systemImage: "square.and.arrow.down"),
    ]

    public static let staysPrivate = "Your health data never goes to a cloud service. It moves only between your own iPhone, home computers and Jetson."
    public static let evidenceSource = "The list of studies comes from public, peer-reviewed papers. It is refreshed weekly from PubMed, and a study is added only after you review it."
}
