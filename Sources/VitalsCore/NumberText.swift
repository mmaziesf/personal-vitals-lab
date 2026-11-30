import Foundation

public enum NumberText {
    /// Locale-independent decimal text. Empty when the value is missing or non-finite.
    public static func string(_ value: Double?) -> String {
        guard let value, value.isFinite else { return "" }
        let formatted = String(format: "%.9f", locale: Locale(identifier: "en_US_POSIX"), value)
        guard formatted.contains(".") else { return formatted }
        var trimmed = formatted
        while trimmed.last == "0" {
            trimmed.removeLast()
        }
        if trimmed.last == "." {
            trimmed.removeLast()
        }
        if trimmed == "-0" {
            return "0"
        }
        return trimmed
    }
}

public enum QuantityScaling {
    /// HealthKit's percent unit is a fraction in 0...1. Exports store 0...100.
    public static func storedValue(healthKitValue: Double, percentFraction: Bool) -> Double {
        percentFraction ? healthKitValue * 100 : healthKitValue
    }
}
