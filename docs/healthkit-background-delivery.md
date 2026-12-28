# HealthKit background delivery (off by default)

Phase 1 syncs when you open the iPhone app or bring it to the foreground. It does not register background delivery, a background mode, or iCloud. That keeps the default signing set inside what a free Personal Team can provision: the HealthKit entitlement only.

The code path is already in the app. It does nothing until the Info.plist flag is true **and** the extra entitlement and background mode are present. Turning the flag on without those causes HealthKit to reject the registration; foreground sync still works.

## What the hook does

`HealthKitIngestSource.startBackgroundDelivery(coordinator:)` calls `HealthKitBackgroundDelivery.startIfConfigured`.

That method reads `VitalsEnableHealthKitBackgroundDelivery` from the app Info.plist. The checked-in plists set it to `false`. When it is true, the method:

1. Calls `HKHealthStore.enableBackgroundDelivery(for:frequency:)` with `.hourly` for every type in `VitalCatalog`.
2. Runs an `HKObserverQuery` per type. On a wake, it syncs that one type from the saved anchor, then calls the HealthKit completion handler.

Hourly is the frequency used by the hook. Immediate delivery is noisier and is not what the hook requests.

## Switch it on later

Do this only after you accept the signing requirements. Background delivery is separate from the HealthKit entitlement used for foreground reads.

1. In `Apps/iOS/Info.plist`, set `VitalsEnableHealthKitBackgroundDelivery` to `true`.
2. Add the HealthKit background mode to the same plist:

```xml
<key>UIBackgroundModes</key>
<array>
    <string>healthkit</string>
</array>
```

3. Add the background-delivery entitlement to `Apps/iOS/PersonalVitalsLab.entitlements`:

```xml
<key>com.apple.developer.healthkit.background-delivery</key>
<true/>
```

4. Regenerate is not required if you edit those files in place. If you change `project.yml`, run `xcodegen generate` again.
5. On the watch, a workout keeps sampling heart rate while the app is in the foreground. To keep a workout session alive with the screen off, add this to `Apps/Watch/Info.plist` as a separate, later change:

```xml
<key>WKBackgroundModes</key>
<array>
    <string>workout-processing</string>
</array>
```

That watch key is not part of HealthKit background delivery. Leave it out until you want screen-off workouts.

Confirm the capability on your team in Xcode before shipping a build that requests it. The default project does not.
