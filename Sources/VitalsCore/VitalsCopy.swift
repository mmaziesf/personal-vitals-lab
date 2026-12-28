import Foundation

public enum VitalsCopy {
    public static let notAMedicalDevice =
        "Personal Vitals Lab stores health data on this device for your own research. It is not a medical device, not for diagnosis or treatment, and not a substitute for care from a clinician."

    public static let healthShareUsage =
        "Personal Vitals Lab reads heart rate, heart rate variability, blood oxygen, respiratory rate, wrist temperature, sleep, ECG, mobility, activity, and audio exposure from Health so you can keep and export a copy on this device for your own research. It does not diagnose or treat any condition."

    public static let healthUpdateUsage =
        "Personal Vitals Lab saves workout sessions you start on Apple Watch so heart rate is recorded more often during those sessions. It does not diagnose or treat any condition."

    public static let motionUsage =
        "Personal Vitals Lab records motion, barometer, and related sensor waveforms on Apple Watch during a session you start, so you can keep a personal research copy. It does not diagnose or treat any condition."
}
