# Changelog

## Unreleased

- Added a stopped-only dashboard mode for the accounted offline cloud-wake
  fixture, live wake/allowance diagnostics, and a notice about pre-confirmation
  audio transmission if live Deepgram wake recognition is authorized later.
- Added sanitized authoritative-wake rejection reason codes and controller/API
  regression coverage for dashboard synchronization, mode-switch guards,
  provider-gate bypass attempts, and listener shutdown.
- Live providers remain disabled; fixture transcripts do not measure physical
  wake-word accuracy.
