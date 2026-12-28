import Foundation

public enum HeartbeatRhythm {
    /// Fills `rrInterval` from successive `timeSinceStart` values.
    ///
    /// Beats are sorted by time. The first beat, a beat marked `precededByGap`,
    /// and a beat that does not move forward in time all keep a nil RR interval.
    /// Any RR interval already on the draft is replaced.
    public static func withRRIntervals(_ beats: [HeartbeatBeatDraft]) -> [HeartbeatBeatDraft] {
        let sorted = beats.sorted { $0.timeSinceStart < $1.timeSinceStart }
        var filled: [HeartbeatBeatDraft] = []
        filled.reserveCapacity(sorted.count)
        var previous: Double?
        for beat in sorted {
            var copy = beat
            if let previous, !beat.precededByGap, beat.timeSinceStart > previous {
                copy.rrInterval = beat.timeSinceStart - previous
            } else {
                copy.rrInterval = nil
            }
            filled.append(copy)
            previous = beat.timeSinceStart
        }
        return filled
    }
}
