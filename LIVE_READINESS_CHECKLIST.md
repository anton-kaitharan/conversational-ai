# Cloud backend live-readiness checklist

Live execution is disabled. This checklist does not authorize network requests.

- [x] Keep standalone provider calls offline-only and reject live runner mode.
- [x] Require interactive confirmation of exact live allowance limits; mock
  allowances cannot authorize live-scope isolated reservations. No allowance is
  created automatically and this approval does not enable network access.
- [x] Bind isolated worker reservations to the request and claim them once.
- [ ] Before enabling remote traffic, independently review a mandatory
  capability claim at the actual transport for every supported live path,
  including injected transports. There are currently no supported live paths.
- [ ] Verify reservations against complete submitted payloads, cancellation,
  process failures, concurrency, restart, replay, redirects and retry behavior.
- [ ] Verify loopback-only test restrictions remain in force until a separate
  explicit live approval; do not rely on trusted injected Python as a sandbox.
- [ ] Review session isolation, audio cleanup, stale responses, origin and
  localhost protections, credential redaction and transient visitor data.
- [x] Run applicable offline backend regression and security tests; the local
  Silero inference test is excluded because local AI models are prohibited.
- [x] Obtain frontend dependency approval, build and verify the mock dashboard.
- [ ] Complete operator-assisted physical calibration, cached speaker listening,
  ten manual mock turns and reset/stop checks. Verify acoustic suppression and
  cooldown using actual playback; mock conversation playback is silent.
  Calibration, clear cached playback and two accepted physical mock turns are
  confirmed; the remaining checks are still open.
- [ ] Obtain a new bounded live validation allowance before any live request.

Application allowance accounting is not a guarantee of provider billing or
provider-side cancellation. No visitor audio or conversation text belongs in
the ledger.
