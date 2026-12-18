# Changelog

## Unreleased

- Added the Phase 9.7.8.2C privacy/security review and a non-executable,
  consented-prerecorded Deepgram validation runbook. Added negative tests proving
  generic live response authorization cannot enable the mock wake route and
  the isolated wake gate rejects live-scope streams before transport use.
- Documented the missing live wake-only runner, consent scope, authorization
  expiry/revocation, and emergency-stop controls. Live providers remain disabled.
- Added a stopped-only dashboard mode for the accounted offline cloud-wake
  fixture, live wake/allowance diagnostics, and a notice about pre-confirmation
  audio transmission if live Deepgram wake recognition is authorized later.
- Added sanitized authoritative-wake rejection reason codes and controller/API
  regression coverage for dashboard synchronization, mode-switch guards,
  provider-gate bypass attempts, and listener shutdown.
- Live providers remain disabled; fixture transcripts do not measure physical
  wake-word accuracy.
