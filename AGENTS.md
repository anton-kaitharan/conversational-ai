# Repository guidance

## Scope
- Follow the phase boundaries in `PROJECT_PLAN.md`; do not implement a later phase until explicitly requested.
- Keep the system offline-first. Do not add cloud inference, Docker, databases, or unrelated dependencies. The Phase 5.4 operator dashboard is explicitly approved as a lightweight Python HTTP server with static HTML, CSS, and vanilla JavaScript; do not add a Node build or frontend framework.
- Do not download model weights or install packages without reporting their sizes and receiving explicit approval.
- Prefer CPU inference and optional, isolated hardware adapters. Do not add GPU runtimes unless measured requirements justify them.
- Keep secrets, recordings, caches, model weights, and virtual environments out of Git.

## Engineering
- Target CPython 3.11 on Windows 11 and manage the project with `uv`.
- Keep modules small and behind interfaces. Device access belongs in adapters; conversation policy must not depend directly on audio or serial APIs.
- Use type hints, standard-library facilities where practical, and clear error messages for unavailable devices/models.
- Keep diagnostics lightweight and safe: read-only inspection, no system changes, downloads, or audio recording.
- Update README and PROJECT_PLAN when architecture or acceptance criteria change.
