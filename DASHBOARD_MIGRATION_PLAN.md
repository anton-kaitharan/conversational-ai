# Olaf dashboard migration plan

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
