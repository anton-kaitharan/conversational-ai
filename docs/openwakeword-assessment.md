# Local wake-word assessment

Status: research only. No runtime, models, training, or live traffic were added.
The cloud transcript gate remains an isolated experimental alternative.

The latest PyPI release is openwakeword 0.6.0, released in February 2024.
Its Python requirement is >=3.7 and its universal wheel is 60.7 kB; the
Windows runtime supports ONNX. The project targets 16 kHz mono PCM16 and
recommends frames in multiples of 80 ms. It documents Raspberry Pi use, but
Pi 5 ARM64 and the current dependency versions have not been tested here.
https://pypi.org/project/openwakeword/0.6.0/
https://github.com/dscripka/openWakeWord

Installed in this Python 3.11 environment: NumPy 2.4.6, ONNX Runtime 1.32.0,
sounddevice 0.5.2, webrtcvad-wheels 2.0.14.post1, tqdm 4.70.1 and requests
2.34.2. openwakeword, SciPy and scikit-learn are absent. PyPI 0.6.0 declares
SciPy and scikit-learn as requirements, and their transitive dependencies must
be resolved; on Linux it also declares tflite-runtime even for ONNX use. Do not
assume that the current repository main branch has the same metadata as the
released wheel. Windows/Python 3.11 binary compatibility, NumPy 2 compatibility,
exact dependency versions and total download/installed size remain unverified.
No reliable installed-size figure can be claimed before dependency resolution.

The package wheel is not the complete model set. Shared mel and embedding
models are approximately 1.1 and 1.3 MB according to a third-party mirror;
the custom phrase classifier is additional and its size is unknown. Do not
invoke the automatic bulk model downloader. No CPU, RAM, accuracy, false-wake,
or latency measurements for Olaf have been made.

Upstream licenses its code Apache-2.0 and states that included pretrained
models use CC BY-NC-SA 4.0. A public college event is not automatically
commercial or non-commercial; obtain an informed licensing determination.
Upstream issue 338 asks whether the shared mel and embedding graphs have
different terms and remains unresolved. A custom trained classifier does not
by itself settle the licenses of shared models, training datasets or voices.
https://github.com/dscripka/openWakeWord/issues/338

Upstream offers a Google Colab notebook for custom models. A future authorized
experiment would inspect the notebook and every training data and model license,
specify Hi Olaf and optionally Hey Olaf, generate positive examples and suitable
negative examples, train in cloud compute, export ONNX, then validate the
artifact and its provenance. The documented simple notebook can yield weak
models and a later upstream issue reports a missing download, so its present
reliability must be checked before use. Cloud compute and generated audio have
their own provider terms and possible cost. No suitable licensed Olaf model has
been verified. https://github.com/dscripka/openWakeWord/issues/331

Proposed integration uses the existing microphone owner, aggregating bounded
20 ms PCM frames into 80 ms chunks for the local detector. Retain enough bounded
pre-roll for the entire wake phrase and immediate follow-up, then reuse the
accounted Flux and coordinator path only after detection. Suppress detection
through playback and cooldown, rearm after quiet and the 30-second timeout,
and release model and capture resources on Stop. Existing 300 ms pre-roll is
not proven sufficient for the whole phrase. Manual and simulated modes remain.

Proposed Windows installation after separate approval and a reviewed resolver
plan, with caches and temporary files on E::

```powershell
$env:UV_CACHE_DIR = 'E:\uv-cache'
$env:TEMP = 'E:\temp'
$env:TMP = 'E:\temp'
uv add 'openwakeword==0.6.0'
```

This command can change the Python lockfile and install transitive dependencies.
First resolve versions and sizes without installation, check advisories and
disk space, and obtain approval for the exact set. Model downloads and training
require separate approval. Do not install training extras in production.

Porcupine is lightweight and supports custom phrases, but its AccessKey,
payment and public-event license are unresolved. Cloud wake reuses Flux but
transmits speech before wake confirmation and incurs audio usage. openWakeWord
offers local offline inference and avoids an account, but custom-model quality,
feature-model licensing, package compatibility and event suitability are
unverified. Local inference is the preferred direction once those gaps are
resolved and measured; none of these options is accepted for production yet.
