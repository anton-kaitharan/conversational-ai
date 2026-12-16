# Cloud backend live-readiness checklist

Live execution is disabled. This checklist does not authorize network requests.

- [ ] Implement and independently review a mandatory, request-bound,
  single-use reservation claim at every Groq and Fish transport submission,
  including standalone scripts, injected transport seams and isolated workers.
- [ ] Establish explicit operator authorization of bounded live allowances;
  verify that mock allowances cannot enable live requests.
- [ ] Verify reservations against complete submitted payloads, cancellation,
  process failures, concurrency, restart, replay, redirects and retry behavior.
- [ ] Verify loopback-only test restrictions remain in force until a separate
  explicit live approval; do not rely on trusted injected Python as a sandbox.
- [ ] Review session isolation, audio cleanup, stale responses, origin and
  localhost protections, credential redaction and transient visitor data.
- [ ] Run backend regression and security tests and review all failures.
- [ ] Obtain frontend dependency approval after policy eligibility; build and
  verify the dashboard separately. Validate real audio with the operator.
- [ ] Obtain a new bounded live validation allowance before any live request.

Application allowance accounting is not a guarantee of provider billing or
provider-side cancellation. No visitor audio or conversation text belongs in
the ledger.
