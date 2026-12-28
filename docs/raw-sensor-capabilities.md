# Raw sensor capabilities (watchOS 10+, iOS 17+)

Personal Vitals Lab records waveforms for a personal research archive. It is not a medical device, not for diagnosis or treatment, and not a substitute for a clinician.

This note lists what a **standard paid Apple Developer Program** app can read on Apple Watch and iPhone. It does **not** use SensorKit, and it does **not** use IRB-only private entitlements.

Hardware and rates vary by watch model. Always check the availability APIs at runtime. Simulator builds compile these APIs; they do not produce real sensor waveforms.

## Access tiers

| Tier | Meaning |
| --- | --- |
| Raw, standard account | Live or recorded samples your app can store. HealthKit and Core Motion only. |
| Processed HealthKit | Apple writes a derived value into Health. The optical or temperature waveform is not included. |
| SensorKit / IRB | Private entitlement after a research request to Apple. Out of scope for this app. |
| Hardware absent | No sensor on Apple Watch. |

## watchOS motion and environment

| Stream | Access | API | Info.plist / entitlement | Typical rate | Notes |
| --- | --- | --- | --- | --- | --- |
| High-rate accelerometer | Raw, standard account | `CMBatchedSensorManager` `startAccelerometerUpdates`, `accelerometerUpdates()`, `accelerometerDataFrequency` | `NSMotionUsageDescription`. HealthKit workout session must be running. | Up to **800 Hz**, delivered in ~1 s batches | watchOS 10+. `isAccelerometerSupported` is true on Apple Watch Series 8 / Ultra and later. Workout-centric: without an active `HKWorkoutSession` the manager returns `CMErrorDomain` 109. |
| High-rate device motion | Raw, standard account | `CMBatchedSensorManager` `startDeviceMotionUpdates`, `deviceMotionDataFrequency` | Same as above | Up to **200 Hz** batches | Attitude, rotation rate, gravity, user acceleration. Same workout requirement. |
| Accelerometer fallback | Raw, standard account | `CMMotionManager.startAccelerometerUpdates` | `NSMotionUsageDescription` | Up to **100 Hz** | Used when batched sensors are unavailable. |
| Gyroscope | Raw, standard account | `CMMotionManager.startGyroUpdates` | `NSMotionUsageDescription` | Up to **100 Hz** | On watchOS, gyro updates are reliable while a workout session is running. `CMBatchedSensorManager` does not expose a separate raw gyro stream; rotation rate is on `CMDeviceMotion`. |
| Device motion fallback | Raw, standard account | `CMMotionManager.startDeviceMotionUpdates` | `NSMotionUsageDescription` | Up to **100 Hz** | `CMDeviceMotion`: attitude, rotationRate, gravity, userAcceleration. |
| Magnetometer | Raw, standard account | `CMMotionManager.startMagnetometerUpdates` | `NSMotionUsageDescription` | Default ~25 Hz, up to ~100 Hz | Uncalibrated magnetic field in µT. Useful as an environmental / orientation signal. |
| Heading | Processed compass | `CLLocationManager.startUpdatingHeading`, `CLHeading` | Location usage strings | Event-driven | Needs location authorization. This app records the raw magnetometer and does **not** request location. |
| Barometer / relative altitude | Raw pressure + relative altitude | `CMAltimeter.startRelativeAltitudeUpdates` | `NSMotionUsageDescription` | First sample ~2.6 s, then ~1.3 s | `CMAltitudeData.pressure` is kPa. `relativeAltitude` is meters from the first sample. Series 3 and later. |
| Absolute altitude | Processed altitude | `CMAltimeter.startAbsoluteAltitudeUpdates` | `NSMotionUsageDescription` | ~1 Hz | watchOS 8+. Apple Watch Series 6 / SE and later. Meters vs sea level, plus accuracy and precision. |
| Historical accelerometer | Raw, standard account | `CMSensorRecorder.recordAccelerometer(forDuration:)`, `accelerometerData(from:to:)` | `NSMotionUsageDescription` | **50 Hz** on watchOS 3+ | Continues if the app suspends. Query up to ~3 days. This app starts a recording with the session and harvests it on stop. |
| Water depth, pressure, temperature | Raw on Ultra, standard ADP capability | `CMWaterSubmersionManager` | `NSMotionUsageDescription`. **Shallow Depth and Pressure** (`com.apple.developer.submerged-shallow-depth-and-pressure`) for 6 m. Full 40 m entitlement is a separate Apple request and is **not** used here. Default TestFlight entitlements omit this key so the current App Store profile can sign; see below. | Event / ~1 Hz while submerged | Apple Watch Ultra only. `waterSubmersionAvailable` is false on other watches and Simulator. Instantiating without the entitlement yields `CMErrorNotEntitled`; the recorder drops the water channel and keeps the rest of the session. |
| Pedometer / activity | Processed | `CMPedometer`, `CMMotionActivityManager` | `NSMotionUsageDescription` | Event / interval | Step counts and activity labels, not raw IMU. Not recorded as waveforms in this phase. |
| Headphone motion | Raw on AirPods, not Watch | `CMHeadphoneMotionManager` | Motion usage | ~25–100 Hz | iPhone + compatible AirPods. Not a watch sensor. |

`CMBatchedSensorManager.accelerometerDataFrequency` and `deviceMotionDataFrequency` are **read-only**. Read them after updates start. Do not assume 800 / 200 on every watch.

## Live workout telemetry (HealthKit)

An `HKWorkoutSession` plus `HKLiveWorkoutBuilder` is required for high-rate IMU and also raises heart-rate sampling.

| Quantity | Identifier | Unit stored | When it appears |
| --- | --- | --- | --- |
| Heart rate | `HKQuantityTypeIdentifierHeartRate` | count/min | All workout sessions |
| Active energy | `activeEnergyBurned` | kcal (running sum) | All workout sessions |
| Basal energy | `basalEnergyBurned` | kcal (running sum) | Collected by `HKLiveWorkoutDataSource` for most activities |
| Walk/run distance | `distanceWalkingRunning` | m | Walk / run |
| Running speed, power, stride, ground contact, vertical oscillation | `runningSpeed`, `runningPower`, `runningStrideLength`, `runningGroundContactTime`, `runningVerticalOscillation` | m/s, W, m, s, cm | Outdoor run on SE / Series 6 and later |
| Walking speed, step length | `walkingSpeed`, `walkingStepLength` | m/s, m | Walk |
| Cycling cadence, power, speed | `cyclingCadence`, `cyclingPower`, `cyclingSpeed` | count/min, W, m/s | watchOS 10+ with a paired Bluetooth cycling sensor |

These live values are **processed HealthKit quantities**, not optical waveforms. The watch app enables collection for the running, walking, and cycling types and stores whatever the builder actually emits.

watchOS does **not** emit `heartRateVariabilitySDNN` continuously during a workout.

## HealthKit: processed only (no raw waveform)

| Signal | HealthKit type | What you get | What you do not get |
| --- | --- | --- | --- |
| Blood oxygen | `HKQuantityTypeIdentifierOxygenSaturation` | Percent samples, often overnight, Series 6+ | Red / IR photoplethysmogram used to compute SpO2 |
| Perfusion | `peripheralPerfusionIndex` | Percent index when Apple writes it | Optical waveform |
| HRV | `heartRateVariabilitySDNN` | SDNN in ms, occasional background samples | Continuous RR stream on demand |
| Beat times | `HKHeartbeatSeriesSample` | Beat timestamps after Apple records a series | Ability to start a series on demand |
| Wrist temperature | `appleSleepingWristTemperature` | One aggregated overnight value, Series 8 / Ultra | The 5-second overnight samples Apple aggregates |
| Sleep | `HKCategoryTypeIdentifierSleepAnalysis` | Stage labels | Raw actigraphy or EEG |
| ECG | `HKElectrocardiogram` | 30 s voltage series at 512 Hz after the user runs the ECG app | Continuous ECG |
| Respiratory rate | `respiratoryRate` | Breaths/min | Chest-motion waveform |
| Audio exposure | `environmentalAudioExposure` | dBASPL | Microphone PCM (this app does not record the mic) |

Phase 1 already archives these processed types on the iPhone.

## SensorKit / IRB only

These need `com.apple.developer.sensorkit.reader.allow` and a study review. This repository does not request them.

| Stream | SensorKit API | Why it is out of scope |
| --- | --- | --- |
| Raw PPG / optical heart waveform | `SRSensor.photoplethysmogram`, `SRPhotoplethysmogramOpticalSample.normalizedReflectance` | Private entitlement. Research proposal + IRB. |
| Optical SpO2 waveform | Same PPG sensor, red and IR emitters on Series 6+ | Same entitlement. HealthKit only stores the computed percent. |
| On-wrist detection history | `SRSensor.onWristState` | SensorKit |
| Ambient light | `SRSensor.ambientLightSensor` | SensorKit |
| Keyboard, messages, visits, device usage | Other `SRSensor` cases | SensorKit, iPhone |

## Hardware Apple Watch does not have

| Sensor | Notes |
| --- | --- |
| Electrodermal activity (EDA / GSR) | No Apple Watch model includes EDA. HealthKit has `HKQuantityTypeIdentifierElectrodermalActivity` for third-party devices only. |
| EEG | Not present. |
| Continuous cuff blood pressure | Not present. Optical hypertension notifications, where available, are not a raw pressure waveform. |
| Glucometer | Not present. |

## iOS 17+ (paired iPhone)

The iPhone can use the same Core Motion managers for **phone** sensors: `CMMotionManager` (accel, gyro, magnetometer, device motion, typically up to 100 Hz), `CMAltimeter`, and `CMPedometer`. `CMBatchedSensorManager` high-rate workout batches are a **watch** API. `CMSensorRecorder` is available on Apple Watch and on iPhone 7 / A10 and later when `isAccelerometerRecordingAvailable()` is true.

This phase records waveforms on the **watch**. The iPhone is the archive, ingest, and export device.

## Battery and storage

| Mode | Order-of-magnitude cost | Guidance |
| --- | --- | --- |
| 800 Hz accelerometer, 3 axes, JSON chunks | ~800 samples/s. A 20-minute session is ~1e6 accelerometer rows before other channels. | Keep sessions short. High-rate IMU is the expensive channel. |
| 200 Hz device motion | Four 3-axis streams if split by channel | Disable high-rate IMU when you only need heart rate. |
| 100 Hz fallback IMU + gyro | About 8× less IMU data than 800 Hz | Default fallback on watches without batched sensors. |
| 50 Hz `CMSensorRecorder` | Lower rate, survives suspend | Useful if the wrist drops and the app backgrounds. |
| Altimeter / workout quantities | A few samples per second or slower | Cheap. |
| WatchConnectivity `transferFile` | Chunk files of ~1 s | Used instead of `transferUserInfo`, which is the wrong tool for waveforms. |
| Workout session | Heart-rate LED stays active | Required for batched IMU. Expect faster battery drain than idle. |

SQLite stores one row per sample (`raw_sensor_samples`) plus chunk and session metadata. Export writes `raw/sessions.csv`, `raw/chunks.csv`, and `raw/samples.csv`.

## What this app actually records

When you start a recording on the watch, the selected channels write compact JSON chunk files, transfer to the iPhone with `WCSession.transferFile`, and ingest idempotently by chunk id.

Channels: accelerometer, gyroscope, magnetometer, device-motion user acceleration / gravity / rotation / attitude, altimeter, absolute altitude, background accelerometer, water submersion (Ultra + entitlement), and live workout quantities listed above.

No SensorKit keys, no `SRSensorUsagePPG`, and no 40 m submerged-depth entitlement are present.

## Shallow Depth and Pressure for TestFlight

The signed TestFlight archive uses App Store profiles that currently grant HealthKit and `beta-reports-active`. The App Store Connect API does not expose **Shallow Depth and Pressure**, so `Apps/Watch/PersonalVitalsLabWatch.entitlements` does not request `com.apple.developer.submerged-shallow-depth-and-pressure`. The `CMWaterSubmersionManager` path stays in the watch target. If the sensor is missing or the entitlement is absent, recording continues without water samples.

To enable Ultra water depth later, turn the capability on for App ID `dev.personalvitals.lab.watchkitapp` in the [Apple Developer portal](https://developer.apple.com/account/resources/identifiers/list), regenerate **PersonalVitalsLab Watch AppStore**, update the `APPLE_WATCH_PROVISIONING_PROFILE_B64` secret, and add the entitlement key back to the Watch entitlements file. Setup steps are in [docs/testflight.md](testflight.md).
