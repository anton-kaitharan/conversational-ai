# Olaf — Conversational Voice Agent

Olaf is a conversational voice agent designed for natural, playful spoken interaction with children and adults. It captures speech, transcribes it, generates a short response in character, and speaks the response aloud. The project includes a local operator dashboard for managing sessions and observing the voice pipeline.

## How it works

The sequential cloud pipeline uses Groq for speech recognition and dialogue and Fish Audio for voice synthesis. Conversation history provides context across turns. Responses are checked for spoken format and child appropriate content before playback.

```text
Microphone → Speech capture → Groq STT → Groq dialogue → Fish Audio → Speaker
```

The operator interface includes a Next.js frontend and a Python FastAPI backend. The dashboard exposes session state, audio configuration, turn diagnostics and provider usage. Its default launch is mock mode. Live provider execution requires credentials, explicit configuration and provider allowances.

## Features and current status

- Manual voice turns with microphone capture and speaker playback
- Olaf dialogue with conversational context and spoken response validation
- Cloud speech recognition, dialogue and synthesis adapters
- Local dashboard for session controls and audio diagnostics
- Experimental speculative streaming that prepares responses before final turn confirmation
- Simulated hands-free sessions with wake controls, inactivity reset and stop handling
- Local speech and synthesis experiments retained from earlier development

Experimental streaming and hands-free dashboard acceptance currently use mock provider fixtures. Real wake-word detection and live hands-free operation remain unverified. The isolated Deepgram Flux transport has loopback acceptance coverage. Live cloud wake is disabled.

## Getting started

The Python environment targets Windows 11 and Python 3.11 with [uv](https://docs.astral.sh/uv/). Physical sessions require a microphone and speakers.

```powershell
uv sync --python 3.11 --extra cloud-dashboard
uv run --no-sync python scripts/olaf_api.py
```

Open [http://127.0.0.1:8766](http://127.0.0.1:8766). Stop the server with Ctrl+C.

### Try the mock streaming lifecycle

```powershell
uv run --no-sync python scripts/olaf_api.py --enable-mock-streaming --handsfree-mock --port 8768
```

Open [http://127.0.0.1:8768](http://127.0.0.1:8768), select the hands-free mock mode, activate the session and use the simulated wake control. This runs scripted turns using local fixtures.

### Frontend development

The dashboard frontend lives in `frontend/`. Its package scripts and dependency versions are defined in `frontend/package.json` and `frontend/pnpm-lock.yaml`.

### Cloud configuration

See `.env.example` for configuration names, including `GROQ_API_KEY`, `FISH_API_KEY` and the optional `DEEPGRAM_API_KEY` for experimental work. Store credentials locally in `.env` and keep them out of Git. Live dashboard execution also requires explicit server options and stage allowances. See [LIVE_READINESS_CHECKLIST.md](LIVE_READINESS_CHECKLIST.md) for current readiness and limitations.

## Repository guide

| Location | Purpose |
| --- | --- |
| `src/santa/audio/` | Audio capture, endpointing and playback adapters |
| `src/santa/stt/` | Speech recognition adapters |
| `src/santa/dialogue/` | Character dialogue, history and response validation |
| `src/santa/tts/` | Speech synthesis and streaming adapters |
| `src/santa/voice/` | Voice turn orchestration |
| `src/santa/cloud_dashboard/` | FastAPI session controller and dashboard integration |
| `src/santa/speculation/` | Experimental streaming and speculative turn coordination |
| `frontend/` | Next.js operator interface |
| `scripts/` and `tests/` | Launchers, diagnostics and automated coverage |

The Python package retains the historical `santa` name. Some older scripts, policies and configuration names still use Santa terminology. The Groq dialogue prompt describes Olaf, while the shared legacy dialogue policy still contains Santa wording.

## Project documentation

- [Project plan](PROJECT_PLAN.md) records phase progress and acceptance results.
- [Hands-free conversation](docs/hands-free-conversation.md) explains simulated wake behavior and remaining physical validation.
- [Speculative voice architecture](docs/speculative-voice-architecture.md) describes streaming experiments and measured limits.
- [Cloud wake assessment](docs/cloud-wake-assessment.md) documents the experimental wake approach.
- [Changelog](CHANGELOG.md) records development changes.
