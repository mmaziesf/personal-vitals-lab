# TestFlight builds

Personal Vitals Lab can produce a signed App Store archive from GitHub Actions. The workflow is manual (`workflow_dispatch`) and lives in [`.github/workflows/testflight.yml`](../.github/workflows/testflight.yml).

This is a personal research app, not a medical device.

## Secrets

These repository secrets must already exist. The workflow never prints their values.

| Secret | Role |
| --- | --- |
| `APPLE_TEAM_ID` | Team used for archive and export (`W4V9BY2W3U`) |
| `APPLE_DIST_CERT_P12_B64` | Base64 Apple Distribution certificate (`.p12`) |
| `APPLE_DIST_CERT_PASSWORD` | Password for that `.p12` |
| `APPLE_PROVISIONING_PROFILE_B64` | App Store profile **PersonalVitalsLab AppStore** for `dev.personalvitals.lab` |
| `APPLE_WATCH_PROVISIONING_PROFILE_B64` | App Store profile **PersonalVitalsLab Watch AppStore** for `dev.personalvitals.lab.watchkitapp` |
| `APP_STORE_CONNECT_API_KEY_ID` | App Store Connect API key id |
| `APP_STORE_CONNECT_ISSUER_ID` | App Store Connect issuer id |
| `APP_STORE_CONNECT_API_KEY_P8_B64` | Base64 `.p8` private key |

Both App Store profiles currently include HealthKit and `beta-reports-active`. They do **not** include Shallow Depth and Pressure.

## Run a build

1. Open **Actions → TestFlight → Run workflow**.
2. Leave **upload_testflight** unchecked for a dry-run. The job still signs, archives, and exports an IPA with `destination: export`. Use this before the App Store Connect app record exists.
3. Check **upload_testflight** after the App Store Connect app exists for bundle id `dev.personalvitals.lab`. The export destination becomes `upload`, and `xcodebuild` authenticates with the decoded `.p8` key.

The iOS scheme `PersonalVitalsLab` embeds `PersonalVitalsLabWatch`. Release signing is per target in `project.yml`:

- iOS Release uses **PersonalVitalsLab AppStore**
- Watch Release uses **PersonalVitalsLab Watch AppStore**

Debug and the existing `ci.yml` simulator jobs stay unsigned / automatic. Do not pass a single top-level `PROVISIONING_PROFILE_SPECIFIER` on the archive command; that would overwrite the Watch profile.

`CURRENT_PROJECT_VERSION` is `GITHUB_RUN_NUMBER`. Marketing version stays `0.1.0` unless you change `project.yml`.

## Shallow Depth and Pressure (optional, Apple Watch Ultra)

The default Watch entitlements file requests HealthKit only, matching the current App Store profile. `CMWaterSubmersionManager` still compiles. On watches without the sensor, or when the signed app lacks the entitlement, the water channel stays empty and the rest of the session continues.

To record Ultra water depth later:

1. In [Certificates, Identifiers & Profiles](https://developer.apple.com/account/resources/identifiers/list), open App ID `dev.personalvitals.lab.watchkitapp`.
2. Enable **Shallow Depth and Pressure**.
3. Recreate the watchOS App Store profile **PersonalVitalsLab Watch AppStore** and update `APPLE_WATCH_PROVISIONING_PROFILE_B64`.
4. Add this key back to `Apps/Watch/PersonalVitalsLabWatch.entitlements`:

```xml
<key>com.apple.developer.submerged-shallow-depth-and-pressure</key>
<true/>
```

The App Store Connect API does not expose that capability, which is why the default TestFlight archive omits it. The 40 m submerged-depth entitlement remains out of scope.
