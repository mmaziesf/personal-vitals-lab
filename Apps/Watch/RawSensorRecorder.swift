import Foundation
import CoreMotion
import HealthKit
import WatchKit
import VitalsCore

struct RawChannelSelection: Equatable {
    var highRateIMU = true
    var fallbackIMU = true
    var altimeter = true
    var magnetometer = true
    var workoutTelemetry = true
    var sensorRecorder = true
    var waterSubmersion = true

    var enabledChannels: [RawSensorChannel] {
        var channels: [RawSensorChannel] = []
        if highRateIMU || fallbackIMU {
            channels.append(contentsOf: [
                .accelerometer, .gyroscope, .deviceMotionUserAcceleration,
                .deviceMotionGravity, .deviceMotionRotationRate, .deviceMotionAttitude,
            ])
        }
        if magnetometer { channels.append(.magnetometer) }
        if altimeter { channels.append(contentsOf: [.altimeter, .absoluteAltitude]) }
        if sensorRecorder { channels.append(.sensorRecorderAccelerometer) }
        if waterSubmersion { channels.append(.waterSubmersion) }
        if workoutTelemetry {
            channels.append(contentsOf: [
                .heartRate, .activeEnergy, .basalEnergy, .distanceWalkingRunning,
                .runningSpeed, .runningPower, .runningStrideLength, .runningGroundContactTime,
                .runningVerticalOscillation, .walkingSpeed, .walkingStepLength,
                .cyclingCadence, .cyclingPower, .cyclingSpeed,
            ])
        }
        return channels
    }
}

/// Records raw watch waveforms for one user-started session.
/// Batched IMU needs an active `HKWorkoutSession`. Fallback Core Motion streams
/// cover devices or OS versions that cannot deliver 800 Hz batches.
final class RawSensorRecorder: NSObject, ObservableObject {
    @Published var isRecording = false
    @Published var startedAt: Date?
    @Published var sampleCounts: [String: Int] = [:]
    @Published var imuSource = "idle"
    @Published var status = "Idle"
    @Published var heartRateBPM: Double?

    let transfer: WatchConnectivityHub

    private let motion = CMMotionManager()
    private let altimeter = CMAltimeter()
    private let sensorRecorder = CMSensorRecorder()
    private let motionQueue: OperationQueue = {
        let queue = OperationQueue()
        queue.name = "dev.personalvitals.lab.motion"
        queue.maxConcurrentOperationCount = 1
        return queue
    }()
    private let lock = NSLock()
    private var buffers: [String: [RawSensorSample]] = [:]
    private var sequences: [String: Int] = [:]
    private var sessionID = ""
    private var sessionStart = Date()
    private var selection = RawChannelSelection()
    private var flushTimer: Timer?
    private var batched: AnyObject?
    private var water: AnyObject?
    private var usingBatchedAccelerometer = false
    private var usingBatchedDeviceMotion = false

    init(transfer: WatchConnectivityHub) {
        self.transfer = transfer
        super.init()
        motion.accelerometerUpdateInterval = 1.0 / 100.0
        motion.gyroUpdateInterval = 1.0 / 100.0
        motion.magnetometerUpdateInterval = 1.0 / 50.0
        motion.deviceMotionUpdateInterval = 1.0 / 100.0
        transfer.onPendingCountChange = { [weak self] _ in
            self?.objectWillChange.send()
        }
    }

    var totalSamples: Int {
        sampleCounts.values.reduce(0, +)
    }

    var pendingTransfers: Int {
        transfer.pendingCount
    }

    func start(selection: RawChannelSelection, activity: String) {
        guard !isRecording else { return }
        self.selection = selection
        sessionID = UUID().uuidString
        sessionStart = Date()
        startedAt = sessionStart
        sampleCounts = [:]
        buffers = [:]
        sequences = [:]
        isRecording = true
        imuSource = "starting"
        status = "Recording"
        transfer.start()

        if selection.sensorRecorder, CMSensorRecorder.isAccelerometerRecordingAvailable() {
            sensorRecorder.recordAccelerometer(forDuration: 60 * 60)
        }
        if selection.altimeter {
            startAltimeter()
        }
        if selection.magnetometer, motion.isMagnetometerAvailable {
            startMagnetometer()
        }
        if selection.waterSubmersion {
            startWaterSubmersion()
        }
        if selection.highRateIMU, startBatchedIMU() {
            imuSource = "batched"
        } else if selection.fallbackIMU {
            startFallbackIMU()
            imuSource = "motionManager"
        } else {
            imuSource = "off"
        }
        if selection.fallbackIMU, !usingBatchedDeviceMotion {
            startFallbackDeviceMotion()
        }
        if selection.fallbackIMU, motion.isGyroAvailable {
            startGyro()
        }

        flushTimer = Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { [weak self] _ in
            self?.flushBuffers()
        }
        _ = activity
    }

    func stop(activity: String) {
        guard isRecording else { return }
        flushTimer?.invalidate()
        flushTimer = nil
        stopSensors()
        harvestSensorRecorder()
        flushBuffers()
        let ended = Date()
        let device = WKInterfaceDevice.current()
        let manifest = RawSensorSessionManifest(
            sessionID: sessionID,
            startedAt: sessionStart,
            endedAt: ended,
            deviceName: device.name,
            deviceModel: device.model,
            hardwareVersion: nil,
            softwareVersion: device.systemVersion,
            channels: selection.enabledChannels.map(\.rawValue),
            activity: activity,
            imuSource: imuSource,
            sampleCount: totalSamples,
            chunkCount: sequences.values.reduce(0, +),
            notes: "Personal research recording. Not a medical device."
        )
        do {
            _ = try transfer.enqueueSession(manifest)
            status = "Stopped. Transferring \(transfer.pendingCount) files."
        } catch {
            status = error.localizedDescription
        }
        isRecording = false
        heartRateBPM = nil
    }

    func recordWorkoutQuantity(channel: RawSensorChannel, value: Double, at date: Date, text: String? = nil) {
        guard isRecording, selection.workoutTelemetry else { return }
        if channel == .heartRate {
            DispatchQueue.main.async { self.heartRateBPM = value }
        }
        append(
            channel: channel,
            sample: RawSensorSample(
                timestamp: date,
                tSeconds: date.timeIntervalSince(sessionStart),
                values: [value],
                valueText: text
            )
        )
    }

    private func startBatchedIMU() -> Bool {
        guard #available(watchOS 10.0, *) else { return false }
        let manager = CMBatchedSensorManager()
        batched = manager
        var started = false
        if CMBatchedSensorManager.isAccelerometerSupported {
            manager.startAccelerometerUpdates { [weak self] batch, error in
                guard let self else { return }
                if let error {
                    DispatchQueue.main.async { self.status = error.localizedDescription }
                    return
                }
                let now = Date()
                let uptime = ProcessInfo.processInfo.systemUptime
                for sample in batch ?? [] {
                    let wall = RawSensorTime.wallClock(motionTimestamp: sample.timestamp, uptime: uptime, now: now)
                    self.append(
                        channel: .accelerometer,
                        sample: RawSensorSample(
                            timestamp: wall,
                            tSeconds: wall.timeIntervalSince(self.sessionStart),
                            values: [sample.acceleration.x, sample.acceleration.y, sample.acceleration.z]
                        )
                    )
                }
            }
            usingBatchedAccelerometer = true
            started = true
        }
        if CMBatchedSensorManager.isDeviceMotionSupported {
            manager.startDeviceMotionUpdates { [weak self] batch, error in
                guard let self else { return }
                if let error {
                    DispatchQueue.main.async { self.status = error.localizedDescription }
                    return
                }
                let now = Date()
                let uptime = ProcessInfo.processInfo.systemUptime
                for motion in batch ?? [] {
                    self.appendDeviceMotion(motion, now: now, uptime: uptime)
                }
            }
            usingBatchedDeviceMotion = true
            started = true
        }
        return started
    }

    private func startFallbackIMU() {
        guard motion.isAccelerometerAvailable, !usingBatchedAccelerometer else { return }
        motion.startAccelerometerUpdates(to: motionQueue) { [weak self] data, _ in
            guard let self, let data else { return }
            let now = Date()
            let wall = RawSensorTime.wallClock(
                motionTimestamp: data.timestamp,
                uptime: ProcessInfo.processInfo.systemUptime,
                now: now
            )
            self.append(
                channel: .accelerometer,
                sample: RawSensorSample(
                    timestamp: wall,
                    tSeconds: wall.timeIntervalSince(self.sessionStart),
                    values: [data.acceleration.x, data.acceleration.y, data.acceleration.z]
                )
            )
        }
    }

    private func startGyro() {
        motion.startGyroUpdates(to: motionQueue) { [weak self] data, _ in
            guard let self, let data else { return }
            let now = Date()
            let wall = RawSensorTime.wallClock(
                motionTimestamp: data.timestamp,
                uptime: ProcessInfo.processInfo.systemUptime,
                now: now
            )
            self.append(
                channel: .gyroscope,
                sample: RawSensorSample(
                    timestamp: wall,
                    tSeconds: wall.timeIntervalSince(self.sessionStart),
                    values: [data.rotationRate.x, data.rotationRate.y, data.rotationRate.z]
                )
            )
        }
    }

    private func startFallbackDeviceMotion() {
        guard motion.isDeviceMotionAvailable else { return }
        motion.startDeviceMotionUpdates(to: motionQueue) { [weak self] data, _ in
            guard let self, let data else { return }
            self.appendDeviceMotion(data, now: Date(), uptime: ProcessInfo.processInfo.systemUptime)
        }
    }

    private func startMagnetometer() {
        motion.startMagnetometerUpdates(to: motionQueue) { [weak self] data, _ in
            guard let self, let data else { return }
            let now = Date()
            let wall = RawSensorTime.wallClock(
                motionTimestamp: data.timestamp,
                uptime: ProcessInfo.processInfo.systemUptime,
                now: now
            )
            self.append(
                channel: .magnetometer,
                sample: RawSensorSample(
                    timestamp: wall,
                    tSeconds: wall.timeIntervalSince(self.sessionStart),
                    values: [data.magneticField.x, data.magneticField.y, data.magneticField.z]
                )
            )
        }
    }

    private func startAltimeter() {
        if CMAltimeter.isRelativeAltitudeAvailable() {
            altimeter.startRelativeAltitudeUpdates(to: motionQueue) { [weak self] data, _ in
                guard let self, let data else { return }
                let now = Date()
                self.append(
                    channel: .altimeter,
                    sample: RawSensorSample(
                        timestamp: now,
                        tSeconds: now.timeIntervalSince(self.sessionStart),
                        values: [data.pressure.doubleValue, data.relativeAltitude.doubleValue]
                    )
                )
            }
        }
        if CMAltimeter.isAbsoluteAltitudeAvailable() {
            altimeter.startAbsoluteAltitudeUpdates(to: motionQueue) { [weak self] data, _ in
                guard let self, let data else { return }
                let now = Date()
                self.append(
                    channel: .absoluteAltitude,
                    sample: RawSensorSample(
                        timestamp: now,
                        tSeconds: now.timeIntervalSince(self.sessionStart),
                        values: [data.altitude, data.accuracy, data.precision]
                    )
                )
            }
        }
    }

    private func startWaterSubmersion() {
        guard #available(watchOS 9.0, *) else { return }
        // Default App Store entitlements omit Shallow Depth and Pressure.
        // waterSubmersionAvailable is false off Ultra / Simulator; missing
        // entitlement surfaces later as CMErrorNotEntitled on the delegate.
        guard CMWaterSubmersionManager.waterSubmersionAvailable else { return }
        let manager = CMWaterSubmersionManager()
        manager.delegate = self
        water = manager
    }

    private func harvestSensorRecorder() {
        guard selection.sensorRecorder, CMSensorRecorder.isAccelerometerRecordingAvailable() else { return }
        guard let list = sensorRecorder.accelerometerData(from: sessionStart, to: Date()) else { return }
        var iterator = NSFastEnumerationIterator(list)
        while let object = iterator.next() {
            guard let item = object as? CMRecordedAccelerometerData else { continue }
            append(
                channel: .sensorRecorderAccelerometer,
                sample: RawSensorSample(
                    timestamp: item.startDate,
                    tSeconds: item.startDate.timeIntervalSince(sessionStart),
                    values: [item.acceleration.x, item.acceleration.y, item.acceleration.z]
                )
            )
        }
    }

    private func appendDeviceMotion(_ motion: CMDeviceMotion, now: Date, uptime: TimeInterval) {
        let wall = RawSensorTime.wallClock(motionTimestamp: motion.timestamp, uptime: uptime, now: now)
        let t = wall.timeIntervalSince(sessionStart)
        append(channel: .deviceMotionUserAcceleration, sample: RawSensorSample(
            timestamp: wall, tSeconds: t,
            values: [motion.userAcceleration.x, motion.userAcceleration.y, motion.userAcceleration.z]
        ))
        append(channel: .deviceMotionGravity, sample: RawSensorSample(
            timestamp: wall, tSeconds: t,
            values: [motion.gravity.x, motion.gravity.y, motion.gravity.z]
        ))
        append(channel: .deviceMotionRotationRate, sample: RawSensorSample(
            timestamp: wall, tSeconds: t,
            values: [motion.rotationRate.x, motion.rotationRate.y, motion.rotationRate.z]
        ))
        append(channel: .deviceMotionAttitude, sample: RawSensorSample(
            timestamp: wall, tSeconds: t,
            values: [motion.attitude.roll, motion.attitude.pitch, motion.attitude.yaw]
        ))
    }

    private func append(channel: RawSensorChannel, sample: RawSensorSample) {
        lock.lock()
        buffers[channel.rawValue, default: []].append(sample)
        let count = (sampleCounts[channel.rawValue] ?? 0) + 1
        lock.unlock()
        DispatchQueue.main.async {
            self.sampleCounts[channel.rawValue] = count
        }
        lock.lock()
        sampleCounts[channel.rawValue] = count
        let shouldFlush = (buffers[channel.rawValue]?.count ?? 0) >= flushThreshold(for: channel)
        lock.unlock()
        if shouldFlush {
            flush(channel: channel)
        }
    }

    private func flushThreshold(for channel: RawSensorChannel) -> Int {
        switch channel {
        case .accelerometer: return 400
        case .gyroscope, .deviceMotionUserAcceleration, .deviceMotionGravity,
             .deviceMotionRotationRate, .deviceMotionAttitude, .magnetometer:
            return 100
        default:
            return 8
        }
    }

    private func flushBuffers() {
        for channel in RawSensorChannel.allCases {
            flush(channel: channel)
        }
    }

    private func flush(channel: RawSensorChannel) {
        lock.lock()
        let samples = buffers[channel.rawValue] ?? []
        buffers[channel.rawValue] = []
        let sequence = sequences[channel.rawValue] ?? 0
        if !samples.isEmpty {
            sequences[channel.rawValue] = sequence + 1
        }
        let currentSession = sessionID
        lock.unlock()
        guard !samples.isEmpty else { return }
        let chunk = RawSensorChunk(
            chunkID: UUID().uuidString,
            sessionID: currentSession,
            channel: channel.rawValue,
            sequence: sequence,
            nominalSampleRateHz: channel.nominalSampleRateHz,
            unit: channel.unit,
            axes: channel.axes,
            samples: samples
        )
        do {
            _ = try transfer.enqueueChunk(chunk)
        } catch {
            DispatchQueue.main.async { self.status = error.localizedDescription }
        }
    }

    private func stopSensors() {
        motion.stopAccelerometerUpdates()
        motion.stopGyroUpdates()
        motion.stopMagnetometerUpdates()
        motion.stopDeviceMotionUpdates()
        altimeter.stopRelativeAltitudeUpdates()
        altimeter.stopAbsoluteAltitudeUpdates()
        if #available(watchOS 10.0, *), let manager = batched as? CMBatchedSensorManager {
            manager.stopAccelerometerUpdates()
            manager.stopDeviceMotionUpdates()
        }
        batched = nil
        water = nil
        usingBatchedAccelerometer = false
        usingBatchedDeviceMotion = false
    }
}

@available(watchOS 9.0, *)
extension RawSensorRecorder: CMWaterSubmersionManagerDelegate {
    func manager(_ manager: CMWaterSubmersionManager, didUpdate event: CMWaterSubmersionEvent) {
        let now = Date()
        append(
            channel: .waterSubmersion,
            sample: RawSensorSample(
                timestamp: now,
                tSeconds: now.timeIntervalSince(sessionStart),
                values: [Double(event.state.rawValue)],
                valueText: String(describing: event.state)
            )
        )
    }

    func manager(_ manager: CMWaterSubmersionManager, didUpdate measurement: CMWaterSubmersionMeasurement) {
        let now = Date()
        append(
            channel: .waterSubmersion,
            sample: RawSensorSample(
                timestamp: now,
                tSeconds: now.timeIntervalSince(sessionStart),
                values: [
                    measurement.depth?.converted(to: .meters).value ?? .nan,
                    measurement.pressure?.converted(to: .kilopascals).value ?? .nan,
                    measurement.surfacePressure.converted(to: .kilopascals).value,
                    Double(measurement.submersionState.rawValue),
                ],
                valueText: String(describing: measurement.submersionState)
            )
        )
    }

    func manager(_ manager: CMWaterSubmersionManager, didUpdate measurement: CMWaterTemperature) {
        let now = Date()
        append(
            channel: .waterSubmersion,
            sample: RawSensorSample(
                timestamp: now,
                tSeconds: now.timeIntervalSince(sessionStart),
                values: [
                    .nan,
                    .nan,
                    measurement.temperature.converted(to: .celsius).value,
                    .nan,
                ],
                valueText: "temperature"
            )
        )
    }

    func manager(_ manager: CMWaterSubmersionManager, errorOccurred error: Error) {
        DispatchQueue.main.async {
            // Keep the rest of the session running when Ultra depth is missing
            // or the signed app lacks Shallow Depth and Pressure.
            self.water = nil
            self.status = "Water sensor unavailable: \(error.localizedDescription)"
        }
    }
}
