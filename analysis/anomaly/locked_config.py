"""The locked vitals alerter configuration: the single source of truth.

Locked by the ML Ideas R&D sign-off (2026-12-30) on the v4/v5 results:
- Alerter: kofn_k2, entry at the 91st percentile, exit 0.5 score-SD below entry, max length 10
  scored nights, baseline = fixed trailing window of 30 observed nights.
- The Isolation Forest is a severity tag on active alerts only; it never starts or ends an alert.
- The watch tier (one night above the kofn 70th percentile, outside an alert) is internal only:
  dashboard or morning summary, never a push alert.
- Dipping, HRV cosinor, sleep regularity (SRI), rest-activity and steps stay out of the alerter;
  they are trend panels only.
Personal research only. Deviation from personal baseline; not a medical device.
"""

from __future__ import annotations

from .shaping import Shape

LOCKED_SHAPE = Shape("kofn_k2", 91.0, 0.5, 10)
BASELINE_WINDOW = 30          # observed nights, fixed (not varied)
WATCH_PCT = 70.0              # internal watch tier percentile
WATCH_INTERNAL_ONLY = True
IFOREST_ROLE = "severity_tag"  # never starts or ends an alert
TREND_ONLY_CHANNELS = ("dipping", "hrv_mesor", "hrv_amplitude", "sri", "midsleep_shift", "sleep_onset_sd",
                       "sleep_offset_sd", "ra", "is_", "iv", "act_amp", "steps")
PUSH_ALERT_TIERS = ("alert",)   # the watch tier is never pushed

# Known limits (see README and the app report). Updated by the lock diagnostics if the MDE is corrected.
KNOWN_LIMITS = (
    "Smallest reliably caught change (MDE): 2.0 SD at 80% clean detection.",
    "Onset hit rate 0.61 at a 1.5 SD change.",
    "Median lead 0 to +1 night.",
    "Personal experiment; not a diagnosis.",
)


def locked_shape(watch: bool = True) -> Shape:
    """The locked alerter shape, with the internal watch tier attached unless watch=False."""
    from dataclasses import replace
    return replace(LOCKED_SHAPE, watch_pct=WATCH_PCT) if watch else LOCKED_SHAPE


def as_dict() -> dict:
    return {"shape": LOCKED_SHAPE.key, "baseline_window_observed_nights": BASELINE_WINDOW,
            "watch_pct": WATCH_PCT, "watch_internal_only": WATCH_INTERNAL_ONLY, "iforest_role": IFOREST_ROLE,
            "trend_only_channels": list(TREND_ONLY_CHANNELS), "push_alert_tiers": list(PUSH_ALERT_TIERS)}
