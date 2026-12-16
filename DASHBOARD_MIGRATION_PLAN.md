# Olaf dashboard migration plan

## Frontend policy resolution candidate (2026-12-16)

The active pnpm configuration contains no explicit minimum-release-age setting;
pnpm 11's documented default is 1440 minutes. At the earlier install cutoff
2026-12-15 13:44:57.971 UTC, registry publication metadata for the original
189-package lock showed 11 versions younger than the cutoff: `next@16.5.2`,
`@next/env@16.5.2`, all eight locked `@next/swc-*` 16.5.2 platform binaries,
and `lucide-react@1.93.0`. This includes non-Windows optional variants. Registry
metadata for all 189 entries was ultimately checked; one initially timed out
and was separately verified as older. Earlier lockfile-only resolution printed
14 automatically generated exclusions; Motion entries were already older than
the actual install cutoff, so that list was not equivalent to the rejected set.
No exclusion file was retained and no security policy was changed.

The candidate changes only `lucide-react` from 1.93.0 to 1.92.0, published
2026-12-15 06:13:50 UTC and already older than 24 hours at review. Registry
metadata shows identical React peer requirements and no runtime dependencies;
the lockfile integrity and snapshot were edited from official registry
metadata. The candidate was audited but has not been validated by a frozen
install or a build. Its Next.js entries remain too young for the policy at
review time. Registry `time` metadata lists `next@16.5.2` at 2026-12-15
18:55:01.941 UTC, so a conservative estimated eligibility time is 2026-12-16
18:55:02 UTC (2026-12-17 00:25:02 IST), subject to rechecking policy and
registry metadata. The prior pnpm error displayed an earlier Next publication
timestamp; the later registry timestamp is used conservatively. The eight SWC
variants and `@next/env` have earlier listed times. This is not an install
authorization or a guarantee the future install will pass.

Next.js 16.5.1 and earlier in the 16.x line are affected by
[GHSA-v7pf-f7p7-pj9g](https://github.com/vercel/next.js/security/advisories/GHSA-v7pf-f7p7-pj9g);
16.5.2 is patched. The patched 15.x alternative 15.5.31 was published even
later, at 2026-12-15 21:16 UTC, and is also too young. Therefore waiting is
safer than selecting an older affected Next release. `pnpm audit --audit-level
low --json` returned zero known advisories for this candidate; this is not a
guarantee of absence of vulnerabilities. The [16.5.2 release notes](https://github.com/vercel/next.js/releases/tag/v16.5.2)
list further security fixes. pnpm 11.28.13 later documented a policy-check issue
when registries change; no registry change is planned here, but pnpm 11.25.0
should not be treated as immune to all package-manager vulnerabilities.

Next 16.5.2 advertises Node >=20.9 and React 19 compatibility; TypeScript 5.9.3
exceeds the documented 5.1 minimum. The observed pnpm 11.25.0 executable reports
its bundled Node 24.24.0 user agent, while `node --version` on PATH is 22.18.0.
Actual development and production build compatibility remains untested.
Earlier interrupted install populated E: by approximately 319.53 MiB, but its
Next directory is incomplete and its SWC package directory is empty. Next and
Windows SWC advertise about 299 MiB unpacked together; the new Lucide package
is about 35.6 MiB unpacked. Some cache objects may be reusable; exact incremental
disk use and compressed download remain unknown. Keep at least the original
1 GiB free-space planning allowance and stop for unexpected requirements.

After eligibility, and only after separate install approval, re-run policy and
security checks, then attempt the frozen install without overrides, with pnpm
store, npm cache, TEMP, dependencies and build output on E:. Do not alter the
backend environment or legacy dashboard. Raspberry Pi ARM64 and static export
remain unverified.

Status: backend dependencies installed after approval. Frozen frontend install
stopped on pnpm minimum-release-age policy; partial packages remain on E:.
Application implementation and live API access remain pending.

## Architecture

- Next.js App Router exports static assets; production serves them from the
  FastAPI process. Development uses separate pnpm and uv servers.
- The backend owns microphone, playback, provider workers, one session and its
  generation/cancellation tokens. It reuses `CloudAudioSession`,
  `CloudPipeline` and existing provider adapters, not local neural models.
- Manual capture and buffered WAV are defaults. Automatic endpointing and PCM
  streaming remain explicitly experimental. Audio stays on the backend and
  recordings and conversation history remain in memory only.
- A bounded, concurrency-safe authorization ledger must reserve provider use
  before calls, retain failed attempts and prevent restart-based allowance
  resets. Live providers stay disabled until the operator separately authorizes
  a specific allowance. Provider billing is not guaranteed by byte budgets.
- Localhost binding alone is insufficient: validate Host and allowed Origin,
  require appropriate state-changing request protections and check WebSocket
  origin before accepting. Secrets and unsafe error details never reach clients.
  Validate session generations on every asynchronous event and on reset/stop.
- Only a verified build may replace the legacy dashboard. Preserve its files,
  configuration and tests until the new session controller is accepted.

## Dependency proposal

The optional `cloud-dashboard` Python extra is locked and was installed with
inexact sync. The dry run reported five new packages and no removals:
FastAPI 0.168.1, Starlette 1.10.0, Uvicorn
0.58.0, websockets 17.4 and OpenTelemetry API 1.46.1. Pydantic 2.14.4 is
already present. The five Windows wheel sizes in `uv.lock` sum to 619,436 bytes
(approximately 0.59 MiB) before extraction. Re-run the dry run before install;
installed versions and compatible wheel selection can change the actual total.

`frontend/package.json` and `pnpm-lock.yaml` pin a candidate stack including
Next.js 16.5.2, React 19.3.1, Tailwind 4.3.5, TypeScript 5.9.3, Motion 15.0.3,
Lucide React 1.93.0 and Radix UI 1.8.4. shadcn/ui components are copied source
and use the listed utilities; no shadcn CLI is required at runtime. The lock
resolution recorded 189 packages including optional platform variants. The
subsequent frozen install downloaded some packages but stopped on release-age
policy; no frontend build is available. The npm registry did not provide
compressed transfer sizes through HEAD, so the total download size is unknown.
Published unpacked sizes for Next.js alone are 198,799,520 bytes and the Windows
x64 SWC binary 114,949,180 bytes, at least 313,748,700 bytes (299.2 MiB)
combined before other packages, pnpm store, caches and build output. React DOM,
Lucide and TypeScript add approximately 66 MiB unpacked. Budget at least 1 GiB
free on E: for the full development install and build, but this is a planning
allowance, not a verified maximum or a compressed download estimate.

Node 22.18.0 satisfies the documented Next.js 16 Node >=20.9 requirement;
pnpm 11.25.0 and CPython 3.11.9 are present. E: had approximately 71.6 GiB free
and C: 56.9 GiB at planning time. Put pnpm store, npm cache, uv cache and TEMP
on E:, and use `uv sync --inexact` to avoid removing the existing TTS/STT
environment. Do not use a sync that removes installed extras.

On Raspberry Pi OS, build/export on the Windows development machine where
practical; the static output requires no Node server at runtime. The Node native
build tools and Python binary wheels must be checked for the Pi's architecture,
OS ABI and Python version. This project's current uv lock explicitly targets
Windows; generating and testing a Linux ARM64 lock is future work. Hardware
audio drivers, Node build performance and memory use on the Pi are unverified.

References: https://nextjs.org/docs/app/getting-started/installation ,
https://nextjs.org/docs/app/guides/static-exports ,
https://tailwindcss.com/docs/installation/framework-guides/nextjs ,
https://pypi.org/project/fastapi/ and https://registry.npmjs.org/next/16.5.2 .

## Verification checkpoints

1. Install only after explicit approval and check locked dependencies and
   existing environment integrity. Measure actual transfer/disk usage.
2. Implement a mock-first, typed FastAPI controller with isolated, bounded
   provider lifecycle, secure REST/WebSocket routes and session reset.
3. Build the accessible static-export frontend and test browser reconnect,
   responsive layouts, event mode and manual recording with mock providers.
4. Test budgets, privacy, failure/cancellation, dropped frames, no local model
   imports, clean shutdown and process memory. No live cloud request is allowed
   during these checks. Propose a separate live allowance only after acceptance.
