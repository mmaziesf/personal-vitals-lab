# Personal Vitals Lab

A personal iPhone and Apple Watch app for collecting your own HealthKit vital signs as a time series, storing them on the device, and exporting them for long-term personal research.

This is not an App Store product and it is not a medical device. It does not diagnose, treat, or interpret results. Nothing here is a substitute for a clinician.

Phase 1 is HealthKit ingest, local storage, and export. This branch adds watch raw-sensor waveform capture, Watch Connectivity file transfer, and export of those sessions. Daily baselines on device are still later work.

## What Phase 1 does

- Requests read access for heart rate, resting heart rate, walking heart rate average, HRV (SDNN), beat-to-beat heartbeat series, respiratory rate, oxygen saturation, perfusion index, sleeping wrist temperature, sleep stages, ECG including voltage samples, AFib burden, VO2 max, walking steadiness and gait metrics, steps, active energy, exercise time, audio exposure, blood pressure, and related types. The full list is `VitalCatalog` in `Sources/VitalsCore/VitalCatalog.swift`.
- Syncs each type with `HKAnchoredObjectQuery`, stores the anchor, backfills history on the first successful sync, and pulls only new and deleted samples on later launches and when the app returns to the foreground.
- Stores the archive in SQLite through [GRDB](https://github.com/groue/GRDB.swift) on the iPhone. The watch keeps its own small event database and sends events to the phone.
- Exports a zip of CSV files plus `manifest.json` through the share sheet, for the types and date range you pick.
- A watch app that can start an `HKWorkoutSession` (so the watch samples heart rate more often) and log a symptom, illness, medication, lab, or note.
- Watch raw recording: high-rate IMU (`CMBatchedSensorManager` with `CMMotionManager` fallback), gyroscope, magnetometer, barometer, optional Ultra water depth, background accelerometer, and live workout quantities. Sessions move to the iPhone as chunk files (`WCSession.transferFile`) and show on the Raw tab.

Sensor access, rates, and what stays processed-only or SensorKit-only is in [docs/raw-sensor-capabilities.md](docs/raw-sensor-capabilities.md). This is personal research, not a medical device.

Background delivery, iCloud, and background modes are not in the default signing configuration. The hook to turn HealthKit background delivery on later is in [docs/healthkit-background-delivery.md](docs/healthkit-background-delivery.md).

## What was verified here

Linux can run the shared package tests and the Python analysis tests. iOS and watchOS simulator builds run in GitHub Actions on macOS. Real waveforms still need an iPhone and Apple Watch.

Verified on Linux with Swift 6.2.1: `swift test` for `VitalsCore`, including raw-sensor chunk codecs, idempotent ingest, and waveform export. Python tests cover the daily-baseline plot and the raw-waveform summary.

You still need a Mac to generate the Xcode project, sign it, and install it on a device. High-rate batched IMU, water depth, and Watch Connectivity file transfer need real hardware.

## Set up on a Mac

You need:

- A Mac with Xcode 16.3 or newer. The shared package pins GRDB 7.12.1, which requires Swift 6.1.
- An Apple Account. A free Personal Team is enough for the default project. Xcode calls this a Personal Team when the account is not in the paid Apple Developer Program.
- An iPhone on iOS 17 or newer, and optionally a paired Apple Watch on watchOS 10 or newer.
- [XcodeGen](https://github.com/yonaskolb/XcodeGen), so the project can be regenerated from `project.yml`.

```bash
brew install xcodegen
cd /path/to/personal-vitals-lab
xcodegen generate
open PersonalVitalsLab.xcodeproj
```

Signing:

1. Select the `PersonalVitalsLab` target, then Signing & Capabilities.
2. Check "Automatically manage signing" and choose your Personal Team.
3. Do the same for `PersonalVitalsLabWatch`.
4. Bundle IDs in the default project are `dev.personalvitals.lab` and `dev.personalvitals.lab.watchkitapp`. If Xcode says a bundle ID is unavailable, change both `PRODUCT_BUNDLE_IDENTIFIER` values in `project.yml`, set `WKCompanionAppBundleIdentifier` in `Apps/Watch/Info.plist` to the iPhone bundle ID, and run `xcodegen generate` again.

Install:

1. Plug in the iPhone, trust the computer, and select it as the run destination for the `PersonalVitalsLab` scheme.
2. Press Run. The first build also embeds the watch app.
3. On the iPhone, if the app will not open, go to Settings → General → VPN & Device Management and trust your developer certificate.
4. To run the watch app directly, select the `PersonalVitalsLabWatch` scheme and the paired watch. With the phone scheme, the watch app is installed as the companion when the watch is paired and unlocked.

Health access:

1. Open the iPhone app and tap Enable Health access.
2. Turn on every category you want archived. Categories the watch does not record (for example ECG on a watch without the ECG app, or wrist temperature on an older watch) stay empty. That is expected.
3. Leave the app in the foreground for the first sync. Years of heart rate can take a while. Status rows show a count and the last sample time when each type finishes. An error on a row is stored and the anchor is kept, so the next sync retries that page.

The watch screen can start a recording. That starts a workout (required for 800 Hz batched IMU) and the sensor channels you leave enabled. Stop it to save the workout into Health and to queue waveform chunk files for the phone. The iPhone Raw tab lists ingested sessions and sample counts. Events saved on the watch are stored on the watch immediately and sent to the phone with Watch Connectivity. The phone is the archive.

Motion permission uses `NSMotionUsageDescription` on both apps. SensorKit is not used. Default Watch entitlements request HealthKit only so a signed TestFlight archive matches the current App Store profile. Water depth on Apple Watch Ultra still compiles; enable Shallow Depth and Pressure later with the steps in [docs/testflight.md](docs/testflight.md) and [docs/raw-sensor-capabilities.md](docs/raw-sensor-capabilities.md).

Signed TestFlight archives are a manual GitHub Actions workflow. Leave `upload_testflight` false for a dry-run export, then turn it on after the App Store Connect app record exists. See [docs/testflight.md](docs/testflight.md).

### The 7-day re-sign

A free Personal Team provisioning profile expires 7 days after Xcode issues it. When it expires, the installed app stops launching until you plug the phone in and press Run again. Apple documents the free-account limits (10 App IDs, 3 devices, 3 apps on a device, profiles that last 7 days) in [About your developer account](https://developer.apple.com/help/account/basics/about-your-developer-account/).

Reinstalling by running from Xcode over the existing app keeps the on-device SQLite file. Deleting the app deletes the archive. Export a zip before the profile expires if you cannot get back to the Mac that week.

The default iPhone and Watch entitlements files contain only `com.apple.developer.healthkit`. They do not request iCloud, push, App Groups, background modes, or Shallow Depth and Pressure. HealthKit itself is what the app needs in order to read samples. If a future Xcode refuses that entitlement for a Personal Team, a paid Apple Developer Program membership is required to read Health data. There is no way to read HealthKit without the entitlement.

## Repository layout

| Path | Role |
| --- | --- |
| `Package.swift` | Shared `VitalsCore` package. `swift test` and `swift build` run here. |
| `Sources/VitalsCore` | Models, catalog, SQLite, ingest coordinator, CSV/zip export. HealthKit is under `HealthKit/` and compiled only with `#if canImport(HealthKit)`. |
| `Tests/VitalsCoreTests` | Unit tests that do not need HealthKit. |
| `Apps/iOS` | SwiftUI iPhone app: onboarding, sync status, event log, export. |
| `Apps/Watch` | SwiftUI watch app: workout session and quick event log. |
| `project.yml` | XcodeGen spec for the iOS app, the watch app, and the local package. |
| `analysis` | Pandas plots of an export. |
| `docs/healthkit-background-delivery.md` | How to turn background delivery on later. |
| `docs/raw-sensor-capabilities.md` | What watch and phone sensors are raw, processed, SensorKit-only, or absent. |
| `docs/testflight.md` | Manual TestFlight archive, App Store signing, and optional Ultra depth entitlement. |
| `.github/workflows/testflight.yml` | Manual signed archive; optional upload to TestFlight. |

## Architecture

`VitalsCore` is the part that can be tested on Linux. It does not import HealthKit.

```
HealthKit (iPhone)                    VitalsCore                         Export
HKAnchoredObjectQuery  -->  HealthKitIngestSource  -->  IngestCoordinator  -->  SQLite
                            maps samples, beats,        pages until the         samples, RR intervals,
                            ECG voltages, deletions     source is exhausted     ECG voltages, events,
                            to plain structs            and saves the anchor    daily-feature stub
                                                                                    |
                                                                              CSV + manifest.json
                                                                              inside one zip
```

The ingest source is a protocol, `HealthIngestSource`. Tests supply pages of structs. On device, `HealthKitIngestSource` archives each `HKQueryAnchor` with `NSKeyedArchiver` and stores the blob next to the type. A page is committed, including its deletions, before the new anchor is saved. Inserts use the HealthKit UUID as the primary key, so a retry of the same page does not duplicate rows. If the anchor does not move and the source says there is more data, the sync stops and records an error instead of looping.

Heartbeat series store one row per series and one row per beat. RR intervals are the gap between consecutive beat times, and they are left empty when HealthKit marks `precededByGap`. ECG voltage samples are stored in volts.

Percent quantities (oxygen saturation, AFib burden, walking steadiness, walking asymmetry, double support, perfusion index) are stored on a 0–100 scale. HealthKit's percent unit is a 0–1 fraction; the conversion happens at ingest and is covered by `QuantityScaling`.

Timestamps are UTC text `yyyy-MM-dd'T'HH:mm:ss.SSS'Z'`, so sorting the text matches time order. A sample is included in an export when its start instant falls in the chosen range.

The iPhone database lives at `Application Support/PersonalVitalsLab/vitals.sqlite` inside the app container. The watch has a separate file in its own container, used for the event log. Health samples are not copied to the watch in this phase; they already live in HealthKit and are read by the phone.

Overlapping syncs (launch plus a foreground event) share one pass. The coordinator is an actor and will not run two backfills at once.

## Schema

`samples` — one row per HealthKit quantity, category, or workout. Columns: `hk_uuid`, `type_identifier`, `start_date`, `end_date`, `value`, `value_text`, `unit`, source and device fields, `metadata_json`, `ingested_at`. Workouts store duration in seconds in `value` and the activity name in `value_text`. Sleep stages store Apple's raw category integer in `value` and a name such as `asleepREM` in `value_text`.

`heartbeat_series` and `heartbeat_beats` — series metadata, then `time_since_start`, `preceded_by_gap`, and `rr_interval` in seconds. Deleting a series cascades to its beats.

`ecg_records` and `ecg_voltages` — classification, average heart rate (count/min), sampling frequency (Hz), symptoms status, and voltage samples in volts.

`user_events` — `symptom`, `illness`, `medication`, `lab`, or `note`, with title, free-text notes, optional severity 0–10, start, and optional end. `client_uuid` deduplicates events forwarded from the watch.

`daily_features` — stub, unique on `(day, feature_name)`. Phase 1 does not compute rows. The analysis script computes baselines from the raw CSVs instead. The table is there so a later phase can fill it without a migration surprise. You can still export it.

`raw_sensor_sessions`, `raw_sensor_chunks`, `raw_sensor_samples` — watch waveform sessions. A chunk is unique on `chunk_id`, so a repeated Watch Connectivity delivery does not duplicate samples.

`sample_deletions` — tombstones. The original start time is copied off the row before it is deleted, when we had it.

`sync_anchors` — opaque anchor blob, last sync time, and the last error string. An error does not clear the anchor.

## Export

The share sheet sends one zip:

- `manifest.json` — range, UTC note, and a file list with row counts
- `samples/<HealthKit identifier>.csv` — quantity, category, and workout rows
- `series/heartbeat_series.csv` and `series/heartbeat_beats.csv`
- `series/ecg_records.csv` and `series/ecg_voltages.csv`
- `user_events.csv`, `daily_features.csv`, `deletions.csv`
- `raw/sessions.csv`, `raw/chunks.csv`, `raw/samples.csv`

Parquet is not used. A Parquet writer on iOS means a large native dependency, and these CSVs load in pandas directly. Nested beats and voltages are their own CSVs rather than JSON blobs for the same reason.

## Analysis

```bash
python3 -m pip install -r analysis/requirements.txt
python3 analysis/vitals_plots.py /path/to/PersonalVitalsExport.zip --timezone America/Los_Angeles
```

That writes `analysis/output/daily_vitals.png` with daily means and a trailing 28-day baseline for resting heart rate, HRV SDNN, oxygen saturation, and respiratory rate. The baseline line starts after 7 days of daily means. `analysis/vitals_overview.ipynb` calls the same functions.

Daily step totals are not plotted. Step samples from different sources overlap, and summing them without a dedupe rule would over-count. Phase 1 keeps the raw samples so that choice can be made later.

```bash
python3 analysis/raw_waveforms.py /path/to/PersonalVitalsExport.zip --json
```

That prints session, chunk, and per-channel sample counts from `raw/*.csv`.

## Tests

```bash
# Core package. Works on macOS and on Linux (needs libsqlite3-dev and Swift 6.1+).
swift test

# Plot helper.
python3 -m unittest discover -s analysis -p 'test_*.py'
```

Or `make test` when both toolchains are on `PATH`.

In Xcode, open `Package.swift` and run the `VitalsCore` tests if you want them inside the IDE. The app scheme is for running on a device. The tests never call HealthKit.

## Evidence layer (research pattern match)

Personal experiment, not a medical device and not medical advice. This layer never says what a
person has. It only says which published, group-level pattern a flagged stretch looks like, in the
form "Resembles the pre-symptom pattern reported in <study> (<population>, n=<n>; <effect>)".

- `analysis/evidence/evidence.yaml`: verified, graded findings (citation with DOI/PMID, population and n,
  device, condition class, signals mapped to our feature names with direction, magnitude and timing,
  reported performance, grade A/B/C, Apple Watch applicability, notes). Numbers are copied only from the
  abstract or open full text; anything not reported is `null`. `evidence.json` is a generated mirror
  (`python -m analysis.evidence.schema --export-json`) so machines without PyYAML can load it.
- `python -m analysis.evidence.schema` validates the table. `python -m analysis.evidence.research_watch --verify`
  re-checks every PMID, DOI, title, year and first author against PubMed.
- `python -m analysis.evidence.research_watch --days 7 [--europepmc]` queries PubMed E-utilities (public, no key,
  rate-limited to under 3 requests/s) for new wearable + resting HR/HRV/respiratory rate/temperature/sleep +
  infection/illness/flare papers, drops ones already in the table, and writes
  `analysis/evidence/candidates/<date>.md` for review. Candidates are never merged automatically. To promote
  one, read the abstract or full text, confirm the identifiers, copy only numbers you read, grade it and add
  an entry, then re-export the JSON and run the tests. Menstrual-cycle papers are out of scope.
- `python -m analysis.anomaly evidence-match --export <zip> --report <v4 report> --gym gym.csv --travel travel.csv --out-root <dir>`
  runs on the machine that holds the data. For every alert stretch and internal watch-tier start it computes
  robust z-scores and native deltas against the last 30 observed nights (ending 3 nights before the start),
  for the 3 nights before, the start, the peak and the 3 nights after. Each episodic entry is scored by
  direction agreement of its signals read from one common phase, weighted by evidence grade, signal
  coverage, magnitude plausibility and a per-class episode length. One- and two-signal entries cannot carry
  a match on their own. The threshold is the larger of 0.50 and the 95th percentile of the best score on
  200 random non-flagged windows with matched lengths, and the false-match rate on those windows is
  reported. Gym in the last 2 days, travel day and away status are listed next to each match. Output:
  `<out-root>/evidence-match-<ts>/summary.md` (aggregates and citations) and `matches.json`.

Limits: the studies are mostly COVID-19 cohorts on Fitbit, Oura or WHOOP, with group averages that are
small next to one person's night-to-night noise. Apple Watch respiratory rate and wrist temperature are not
clinically validated. Matching is by direction, so alcohol, travel, hard training and stress can look like
an infection pattern (Alavi 2022 reports exactly this). A resemblance is a prompt to look at context, not
a finding.

### Verification, integrity and slow trends

**Evidence audit** (`python -m analysis.evidence audit`) runs four layers on every entry and writes
`analysis/evidence/audit/<date>.json` and `analysis/evidence/verification.json`:

| Layer | Check |
|---|---|
| L1 PubMed | PMID resolves; DOI, title, year, first author match |
| L2 Source | every number in the entry (n, AUC, sensitivity, specificity, effect sizes, timing days) appears in the cached public abstract or open full text (`analysis/evidence/sources/`); rounding and unit conversions (7 weeks = 49 days) count, computed differences do not |
| L3 Grok | independent review by the xAI API (temperature 0) of citation, numbers (with quotes), direction, grade, evidence type, timescale and overclaim. Only public paper text and the entry JSON are sent; never personal data or Jetson outputs. Verdicts are cached by entry and source hash |
| L4 Deterministic | schema valid, no clinical wording, no invented numbers, bundle in sync |

Entries failing any layer are `needs_review` and are left out of both matchers and the app bundle. The
bundle shows "Verified: PubMed · source · Grok" per entry, and CI (`library --check`) fails on any bundled
entry that is not fully verified. The audit also runs matcher checks on synthetic data: planted-pattern
recovery and noise rejection, random-window false-match calibration, determinism (same input, same hash) and
the coverage gate (no match when more than half of a signature's signals are missing).
`audit --code-review <base>` asks Grok to review the matcher and slow-trend code diff (public code only).

Weekly flow: `research_watch` (candidates only) → human review → add to evidence.yaml → `audit` → `library`.

**Data integrity** (`python -m analysis.anomaly integrity --export <zip> --out-root <dir>`) runs before any
scoring, and `evidence-match` and `slow-trend` run it themselves; a FAIL stops the run (exit 3). It checks the
export sha256 and a full zip CRC read, per-type rows and date coverage, units and ranges (HR 25–230, SpO2
70–100 %, wrist temperature 25–42 °C, …; out-of-range values are counted and dropped by hk_uuid, never
clamped; more than 2 % out of range or a wrong unit fails), duplicates across sources with the source and
device recorded, DST transitions and trip nights (e.g. Toronto) whose Pacific night label differs from local
time, and gaps per signal.

**Run manifest**: every match, slow-trend and app report carries a manifest (code commit, data sha256,
parameters, evidence.yaml and verification hashes, library and audit versions, integrity result). The app
report carries its short id and the integrity line, shown on the Insights screen.

**Slow trends** (`python -m analysis.anomaly slow-trend`): 4/8/12-week level shifts and Theil–Sen slopes
against the 180 days before each window, compared with chronic entries; threshold calibrated on shuffled
random windows so at most about 5 % match by chance (tie-safe).

## Insights screens (iPhone)

The **Insights** tab turns the lab's output into plain language. Research resemblance only, for
personal experiments. Not a diagnosis or medical advice. No new HealthKit types, entitlements,
capabilities, Info.plist keys or network access were added.

- **Last 7 nights vs your usual.** Trend arrows computed on the iPhone from data the app has already
  synced (`VitalsDatabase.samples(typeIdentifier:from:to:)`): the median of the last 7 nights against
  the 28 nights before, as a robust z (median and MAD x 1.4826). Up or down when |z| >= 1, otherwise
  flat; neutral colours. Metrics: resting HR, heart rate during sleep, HRV (SDNN), breathing rate,
  wrist temperature, blood oxygen, sleep duration, steps. Logic: `Sources/VitalsCore/Insights/MetricTrends.swift`.
- **What the app measures.** One card per metric: what it is, how and when Apple Watch measures it,
  your usual range (middle half of the last 28 nights, from this iPhone), the direction published
  studies associate with illness or strain, why the lab uses it, and the HealthKit identifier.
  Text: `Sources/VitalsCore/Insights/MeasurementGuide.swift` (a test checks every identifier is
  already in `VitalCatalog`).
- **How your data flows.** Apple Watch -> Health on iPhone -> this app's export zip -> XPS or Redmond
  PC -> Jetson (home network only) -> detector and research matcher -> JSON lab report -> Import.
- **Lab report.** "Import lab report" opens the Files picker (`fileImporter`, `.json`). The file is
  validated, copied to `Application Support/PersonalVitalsLab/LabReports/lab-report.json` with
  complete file protection and excluded from backups, and can be removed with "Delete report".
  Each flagged stretch shows its dates and nights, "Resembles: ..." or "No strong match to published
  patterns", a similarity bar with the match bar, agreeing and disagreeing signals with arrows,
  confounder chips (gym in the last 2 days, travel day, away), the citation with a DOI link, and
  watch-tier notes.

- **Research library.** Linked next to "What the app measures". Lists every entry in
  `analysis/evidence/evidence.yaml`, grouped by condition, with a one-line plain summary, signal
  arrows, timing, population and n, device, an evidence-strength badge (strong / moderate / early for
  grades A / B / C) and a tappable DOI, plus search and a filter by signal. The app bundles
  `Apps/iOS/Resources/evidence.json`, generated with `python -m analysis.evidence library`; every
  number in it is copied from the YAML. CI fails if it drifts (`library --check` and
  `analysis/test_evidence_library.py`). "Last updated" is the date of the newest research-watch review
  in `analysis/evidence/candidates/`.
- **Trend wording.** Rows say "Within your usual" (|z| < 1), "A bit above/below usual" (1 to 2) or
  "Well above/below usual" (2 or more). The robust z and night counts sit under "Details".

Make the report on the Jetson (it holds dates, directions and citations only; no daily values or raw samples):

```bash
.venv-anomaly/bin/python -m analysis.evidence app-report \
  --match-dir ~/vitals-data/evidence-match-<ts> \
  --detector-report ~/vitals-data/report-v4-<ts> \
  --out ~/vitals-data/app-report-latest.json      # written 0600
```

Schema: `analysis/evidence/app_report.schema.json` (schema_version 1). Synthetic fixture:
`analysis/evidence/fixtures/app_report_synthetic.json`, kept identical to the one in
`Tests/VitalsCoreTests/LabReportTests.swift` by `analysis/test_evidence_app_report.py`.

## Phase 2 and after

- Turn on HealthKit background delivery with the steps in `docs/healthkit-background-delivery.md`. The observer query and hourly registration are already implemented and stay idle while the plist flag is false.
- Let a watch workout keep running with the screen off (`WKBackgroundModes` = `workout-processing`). That key is documented next to background delivery and is not in the default plist.
- Compute daily features on the phone into `daily_features`: resting heart rate, SDNN, RMSSD from the stored RR intervals, SpO2, respiratory rate, sleep-stage minutes, and steps with an explicit overlap rule.
- Show a personal review of how today's value sits against the trailing 28-day baseline. That review stays on device and is not a diagnostic alert.
- An ECG viewer that lines symptoms up with the voltage series already stored.
- Watch capture beyond the current recording session: complications, a richer event log, or on-device plots of a stored waveform.
- An encrypted file backup you copy off the phone yourself. iCloud is still not part of the default configuration.

## Privacy

The app reads health data you approve and writes it to a database in the app container. It does not have an account, analytics, or a network API. Exports leave the device only when you share the zip.
