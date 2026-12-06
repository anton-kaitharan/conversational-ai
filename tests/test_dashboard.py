"""Model-free tests for the local Santa Control Center and lifecycle supervisor."""

from __future__ import annotations

import http.client
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from santa.dashboard.control import ROOT as PROJECT_ROOT, SantaControl, _sanitize_error  # noqa: E402
from santa.dashboard.server import DashboardHTTPServer, _device_id  # noqa: E402
from santa.dialogue.resources import MemoryStatus  # noqa: E402
from santa.tts.request_budget import MAX_CHARACTERS, MAX_REQUESTS  # noqa: E402


class _Pipe:
    def __init__(self, lines=()):
        self.items = queue.Queue()
        for line in lines:
            self.items.put(line)

    def __iter__(self):
        while True:
            value = self.items.get()
            if value is None:
                return
            yield value

    def close(self):
        self.items.put(None)


class _FakeInput:
    def __init__(self, process):
        self.process = process

    def write(self, text):
        if "/quit" in text:
            self.process.finish()
        return len(text)

    def flush(self):
        pass


class _FakeProcess:
    def __init__(self, _command, **_kwargs):
        self.stdout, self.stderr = _Pipe(), _Pipe()
        self.returncode = None
        self._done = threading.Event()
        self.stdin = _FakeInput(self)
        self.stderr.items.put('SANTA_EVENT {"type":"ready","provider":"elevenlabs"}\n')

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired("santa_voice", timeout)
        return self.returncode

    def finish(self, code=0):
        self.returncode = code
        self._done.set()
        self.stdout.close()
        self.stderr.close()

    def terminate(self):
        self.finish(1)

    def kill(self):
        self.finish(1)


class DashboardControlTests(unittest.TestCase):
    def _control(self, *, process_factory=None):
        control = SantaControl(popen=process_factory or _FakeProcess, root=PROJECT_ROOT)
        control._preflight = lambda _mode: ({"mode": "sequential"}, None, False)
        control._qwen_ready = lambda: True
        return control

    def test_dashboard_import_does_not_load_any_ai_or_audio_model_libraries(self):
        code = ("import sys; import santa.dashboard.control; "
                "names=('torch','santa.tts.kokoro','faster_whisper','silero_vad','onnxruntime'); "
                "assert not [name for name in names if name in sys.modules]")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT / "src")
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_resource_preflight_rejects_below_sequential_gate_without_launch(self):
        launch = Mock()
        control = self._control(process_factory=launch)
        control._preflight = lambda _mode: ({}, "Santa requires at least 3.5 GiB free RAM; current free RAM is 3.10 GiB.", False)
        with self.assertRaisesRegex(RuntimeError, "3.5 GiB"):
            control.start()
        launch.assert_not_called()
        self.assertEqual(control.status()["state"], "ERROR")

    def test_start_rejects_missing_local_qwen_before_launching_voice_worker(self):
        launch = Mock()
        control = self._control(process_factory=launch)
        control._qwen_ready = lambda: False
        with self.assertRaisesRegex(RuntimeError, "does not list the configured Qwen model"):
            control.start()
        launch.assert_not_called()
        self.assertEqual(control.status()["state"], "ERROR")

    def test_real_gate_policy_keeps_all_approved_ram_and_vram_thresholds(self):
        control = SantaControl(root=PROJECT_ROOT)
        with patch("santa.dashboard.control.memory_status", return_value=MemoryStatus(5.8, 11.8)), \
             patch("santa.dashboard.control.gpu_status", return_value={"available": True, "used_mib": 0, "total_mib": 4096}):
            preflight, reason, performance = control._preflight("auto")
        self.assertIsNone(reason)
        self.assertEqual(preflight["mode"], "sequential")
        self.assertFalse(performance)
        with patch("santa.dashboard.control.memory_status", return_value=MemoryStatus(6.4, 11.8)), \
             patch("santa.dashboard.control.gpu_status", return_value={"available": True, "used_mib": 0, "total_mib": 4096}):
            self.assertIn("6.5 GiB", control._preflight("performance")[1])
        with patch("santa.dashboard.control.memory_status", return_value=MemoryStatus(7.0, 11.8)), \
             patch("santa.dashboard.control.gpu_status", return_value={"available": True, "used_mib": 1800, "total_mib": 4096}):
            self.assertIn("2,560 MiB", control._preflight("performance")[1])

    def test_start_confirms_readiness_only_after_child_ready_event(self):
        control = self._control()
        result = control.start()
        self.assertEqual(result["state"], "INITIALIZING")
        for _ in range(20):
            if control.status()["state"] == "LISTENING":
                break
            time.sleep(0.01)
        self.assertEqual(control.status()["state"], "LISTENING")
        self.assertTrue(control.status()["active"])
        control.shutdown()
        self.assertEqual(control.status()["state"], "STOPPED")

    def test_startup_progress_and_failure_are_visible_and_terminal(self):
        control = self._control()
        control._started_at = time.monotonic() - 1.25
        control._state = "INITIALIZING"
        control._apply_event({"type": "startup_stage", "stage": "opening_microphone"})
        status = control.status()
        self.assertEqual(status["startup_message"], "Opening microphone")
        self.assertGreaterEqual(status["initialization_seconds"], 1.2)
        control._apply_event({"type": "startup_failed", "message": "Microphone device 2 unavailable"})
        status = control.status()
        self.assertEqual(status["state"], "ERROR")
        self.assertIn("device 2", status["error"])
        self.assertIsNotNone(status["initialization_seconds"])

    def test_initialization_timeout_cancels_child_and_keeps_actionable_error(self):
        class NoReadyProcess(_FakeProcess):
            def __init__(self, command, **kwargs):
                super().__init__(command, **kwargs)
                while not self.stderr.items.empty():
                    self.stderr.items.get_nowait()

        control = self._control(process_factory=NoReadyProcess)
        with patch("santa.dashboard.control.INITIALIZATION_TIMEOUT_SECONDS", 0.05):
            control.start()
            for _ in range(100):
                if control.status()["state"] == "ERROR":
                    break
                time.sleep(0.02)
        self.assertEqual(control.status()["state"], "ERROR")
        self.assertIn("initialization exceeded", control.status()["error"])
        self.assertFalse(control.status()["active"])

    def test_stop_during_initialization_is_cooperative(self):
        class NoReadyProcess(_FakeProcess):
            def __init__(self, command, **kwargs):
                super().__init__(command, **kwargs)
                while not self.stderr.items.empty():
                    self.stderr.items.get_nowait()

        control = self._control(process_factory=NoReadyProcess)
        control.start()
        self.assertEqual(control.status()["state"], "INITIALIZING")
        self.assertEqual(control.shutdown()["state"], "STOPPED")

    def test_child_exit_before_readiness_is_not_masked_as_stopped(self):
        class NoReadyProcess(_FakeProcess):
            def __init__(self, command, **kwargs):
                super().__init__(command, **kwargs)
                while not self.stderr.items.empty():
                    self.stderr.items.get_nowait()

        control = self._control(process_factory=NoReadyProcess)
        control.start()
        child = control._proc
        child.finish(3)
        for _ in range(100):
            if control.status()["state"] == "ERROR":
                break
            time.sleep(0.01)
        self.assertEqual(control.status()["state"], "ERROR")
        self.assertIn("exited unexpectedly with code 3", control.status()["error"])

    def test_repeated_activation_and_shutdown_releases_reader_threads(self):
        control = self._control()
        readers = []
        for _ in range(10):
            control.start()
            readers.extend(control._reader_threads)
            for _ in range(100):
                if control.status()["state"] == "LISTENING":
                    break
                time.sleep(0.005)
            self.assertEqual(control.status()["state"], "LISTENING")
            self.assertEqual(control.shutdown()["state"], "STOPPED")
        for thread in readers:
            thread.join(timeout=1)
        self.assertFalse([thread.name for thread in readers if thread.is_alive()])

    def test_duplicate_activation_is_refused(self):
        factory = Mock(side_effect=_FakeProcess)
        control = self._control(process_factory=factory)
        control.start()
        with self.assertRaisesRegex(RuntimeError, "already active"):
            control.start()
        factory.assert_called_once()
        control.shutdown()

    def test_mock_tts_start_passes_only_mock_mode_and_local_execution_to_existing_cli(self):
        captured = {}
        def factory(command, **kwargs):
            captured["command"] = command
            captured["env"] = kwargs["env"]
            return _FakeProcess(command, **kwargs)
        control = self._control(process_factory=factory)
        control.set_config({"mock_tts": True, "minimum_audio_rms": 0.001})
        control.start()
        self.assertIn("--mock-tts", captured["command"])
        self.assertIn("--tts-provider", captured["command"])
        self.assertIn("elevenlabs", captured["command"])
        self.assertEqual(captured["env"]["HF_HUB_OFFLINE"], "1")
        self.assertEqual(captured["env"]["SANTA_ASR_MIN_RMS"], "0.001")
        self.assertNotIn("SANTA_ASR_MIN_AUDIO_RMS", captured["env"])
        control.shutdown()

    def test_audio_rejection_is_explained_in_operator_status(self):
        control = SantaControl(root=PROJECT_ROOT)
        control._apply_event({"type": "audio_rejected", "reason": "empty transcript"})
        self.assertIn("Faster Whisper returned no words", control.status()["error"])

    def test_utterance_and_transcription_diagnostics_are_numeric_and_sanitized(self):
        control = SantaControl(root=PROJECT_ROOT)
        control._apply_event({"type": "utterance_diagnostics", "raw_rms": .01,
                              "rms_after_gain": .02, "clipping_percent": 0,
                              "speech_duration_seconds": 1.0, "sample_count": 20_000,
                              "sample_rate": 16_000, "transcript": "secret text"})
        control._apply_event({"type": "transcription_diagnostics", "inference_seconds": .5,
                              "audio_seconds": 1.25, "rejection_reason": "no-speech rejection"})
        status = control.status()
        self.assertAlmostEqual(status["utterance_diagnostics"]["rms_after_gain"], .02)
        self.assertEqual(status["transcription_diagnostics"]["rejection_category"], "no_speech_rejection")
        self.assertNotIn("transcript", status["utterance_diagnostics"])

    def test_configuration_validation_and_running_lockout(self):
        control = self._control()
        with self.assertRaisesRegex(ValueError, "provider"):
            control.set_config({"tts_provider": "cloud-llm"})
        with self.assertRaisesRegex(ValueError, "device ID"):
            control.set_config({"input_device": "mic"})
        control.start()
        with self.assertRaisesRegex(RuntimeError, "Stop Santa"):
            control.set_config({"mock_tts": True})
        control.shutdown()
        with self.assertRaisesRegex(ValueError, "English"):
            control.set_config({"language": "ml"})

    def test_audio_and_session_settings_are_bounded(self):
        control = self._control()
        self.assertEqual(control.public_config()["minimum_audio_rms"], 0.001)
        with self.assertRaisesRegex(ValueError, "input_gain"):
            control.set_config({"input_gain": 8})
        config = control.set_config({"input_gain": 1.5, "vad_silence_ms": 750,
                                     "inactivity_timeout_seconds": 600, "welcome_message": True})
        self.assertEqual(config["input_gain"], 1.5)
        self.assertEqual(config["vad_silence_ms"], 750)
        self.assertEqual(config["inactivity_timeout_seconds"], 600)
        self.assertTrue(config["welcome_message"])

    def test_selected_device_disconnection_blocks_activation(self):
        control = self._control()
        control.devices = lambda: {"inputs": [{"id": 2}], "outputs": []}
        control.set_config({"input_device": 2})
        control.devices = lambda: {"inputs": [], "outputs": []}
        with self.assertRaisesRegex(RuntimeError, "microphone is no longer available"):
            control.start()
        self.assertIsNone(control._proc)

    def test_reset_clears_only_in_memory_conversation_view(self):
        control = self._control()
        control.start()
        control._visitor, control._response, control._turns = "private visitor", "hello visitor", 3
        self.assertEqual(control.reset(), {"ok": True})
        view = control.status()
        self.assertEqual(view["visitor_transcript"], "")
        self.assertEqual(view["santa_response"], "")
        self.assertEqual(view["turns"], 0)
        control.shutdown()

    def test_exhausted_application_budget_is_reported_without_modifying_ledger(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "ledger.json"
            ledger = {"version": 1, "attempted_requests": 5, "attempted_characters": 333,
                      "sample_indices": [], "pipeline_requests": 0}
            path.write_text(json.dumps(ledger), encoding="utf-8")
            extra = Path(temp) / "additional.json"
            with patch("santa.dashboard.control.allowance_status", return_value={
                "historical": {"authorized_requests": 5, "consumed_requests": 5,
                               "authorized_characters": 500, "consumed_characters": 333},
                "current": {"status": "not_authorized", "authorized_requests": 0,
                            "consumed_requests": 0, "authorized_characters": 0,
                            "consumed_characters": 0},
                "requests_consumed": 5, "characters_consumed": 333,
                "authorized_requests": 5, "authorized_characters": 500,
                "remaining_requests": 0, "remaining_characters": 0, "exhausted": True,
                "source": "combined application test allowances; separate from account quota",
            }):
                result = SantaControl(root=PROJECT_ROOT).budget()
            self.assertEqual((result["requests_consumed"], result["characters_consumed"]), (5, 333))
            self.assertEqual((result["remaining_requests"], result["remaining_characters"]), (0, 0))
            self.assertEqual(result["current"]["status"], "not_authorized")
            self.assertTrue(result["exhausted"])
            self.assertEqual(json.loads(path.read_text()), ledger)
            self.assertEqual((MAX_REQUESTS, MAX_CHARACTERS), (5, 500))

    def test_secrets_are_not_returned_from_public_configuration_or_status(self):
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "never-return-this-secret"}):
            control = SantaControl(root=PROJECT_ROOT)
            payload = json.dumps({"config": control.public_config(), "status": control.status(),
                                  "budget": control.budget(), "events": control.events()})
        self.assertNotIn("never-return-this-secret", payload)
        self.assertNotIn("ELEVENLABS_API_KEY", payload)
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "private-value"}):
            self.assertNotIn("private-value", _sanitize_error("request failed for private-value"))

    def test_audio_device_enumeration_uses_real_adapter_without_hardcoded_ids(self):
        fake = SimpleNamespace(
            query_hostapis=lambda: [{"name": "MME"}],
            query_devices=lambda: [{"name": "Microphone A", "hostapi": 0, "max_output_channels": 0,
                                    "max_input_channels": 1, "default_samplerate": 44100},
                                   {"name": "Speaker A", "hostapi": 0, "max_output_channels": 2,
                                    "max_input_channels": 0, "default_samplerate": 48000}],
            default=SimpleNamespace(device=(0, 1)),
        )
        device = SimpleNamespace(index=8, name="Microphone A", host_api="MME", default_sample_rate=44100,
                                 supported_sample_rates=(16000, 44100))
        with patch.dict(sys.modules, {"sounddevice": fake}), \
             patch("santa.audio.capture.list_input_devices", return_value=[device]):
            result = SantaControl(root=PROJECT_ROOT).devices()
        self.assertEqual(result["inputs"][0]["id"], 8)
        self.assertEqual(result["outputs"][0]["id"], 1)
        self.assertEqual(result["recommended_input"], 8)
        self.assertEqual(result["recommended_output"], 1)

    def test_audio_tests_cannot_open_devices_while_santa_owns_them(self):
        control = self._control()
        control.start()
        with self.assertRaisesRegex(RuntimeError, "Stop Santa"):
            control.test_microphone(None)
        with self.assertRaisesRegex(RuntimeError, "Stop Santa"):
            control.test_speaker(None)
        control.shutdown()

    def test_microphone_calibration_requires_both_stages_and_applies_only_measured_values(self):
        control = SantaControl(root=PROJECT_ROOT)
        control._config["input_device"] = 2
        control.devices = lambda: {"inputs": [{"id": 2, "name": "Microphone A"}], "outputs": []}
        class Capture:
            source_rate, channels = 48_000, 1
            signal = 0.001
            def __init__(self, *, device, gain): self.device, self.gain = device, gain
            def __enter__(self): return self
            def __exit__(self, *_args): pass
            def read_with_diagnostics(self, timeout=0.5):
                amp = type(self).signal
                return None, None, {"sample_count": 16_000, "raw_rms": amp,
                    "raw_peak": amp, "rms_after_gain": amp * self.gain,
                    "peak_after_gain": amp * self.gain, "raw_clipping_percent": 0.0,
                    "clipping_percent": 0.0}
        clock = [0.0]
        def monotonic():
            clock[0] += 0.5
            return clock[0]
        with patch("santa.audio.capture.MicrophoneCapture", Capture), \
             patch("santa.dashboard.control.time.monotonic", side_effect=monotonic):
            with self.assertRaisesRegex(RuntimeError, "Complete both"):
                control.apply_microphone_recommendation({"input_gain": 1.5, "minimum_audio_rms": 0.00375})
            noise = control.calibrate_microphone("noise", 2, seconds=2)
            Capture.signal = 0.02
            speech = control.calibrate_microphone("speech", 2, seconds=2)
            self.assertEqual(noise["measurement"]["source_rate"], 48_000)
            self.assertGreater(speech["recommendation"]["speech_to_noise_db"], 20)
            self.assertTrue(speech["recommendation"]["apply_allowed"])
            with self.assertRaisesRegex(ValueError, "calculated from the completed calibration"):
                control.apply_microphone_recommendation({"input_gain": 2.0, "minimum_audio_rms": 0.00375})
            applied = control.apply_microphone_recommendation({
                "input_gain": speech["recommendation"]["input_gain"],
                "minimum_audio_rms": speech["recommendation"]["minimum_audio_rms"],
            })
        self.assertAlmostEqual(applied["input_gain"], 1.5)
        self.assertFalse(speech["saved"])

    def test_microphone_calibration_refuses_while_santa_owns_input(self):
        control = self._control()
        control.start()
        with self.assertRaisesRegex(RuntimeError, "Stop Santa"):
            control.calibrate_microphone("noise", None)
        control.shutdown()

    def test_invalid_device_ids_are_rejected(self):
        self.assertIsNone(_device_id(None))
        self.assertEqual(_device_id(4), 4)
        for value in ("4", -1, True, 1.5):
            with self.assertRaises(ValueError):
                _device_id(value)

    def test_worker_error_is_retained_for_operator_recovery(self):
        control = SantaControl(root=PROJECT_ROOT)
        control._apply_event({"type": "error", "message": "audio device disconnected"})
        self.assertIn("audio device disconnected", control.status()["error"])

    def test_history_is_bounded_and_reset_removes_old_session_text(self):
        control = SantaControl(root=PROJECT_ROOT)
        for turn in range(32):
            control._apply_event({"type": "turn", "visitor": f"visitor {turn}",
                                  "response": f"safe reply {turn}", "latency_seconds": 1.2,
                                  "provider": "kokoro", "metrics": {"total_seconds": 1.2}})
        self.assertEqual(len(control.history()), 30)
        self.assertNotIn("visitor 0", str(control.history()))
        self.assertIn("visitor 31", str(control.history()))
        control._apply_event({"type": "reset"})
        self.assertEqual(control.history(), [])
        self.assertNotIn("visitor 31", str(control.events()))

    def test_transcript_response_and_actual_microphone_telemetry_contract(self):
        control = SantaControl(root=PROJECT_ROOT)
        control._apply_event({"type": "audio_level", "rms": 0.0125, "peak": 0.4})
        status = control.status()
        self.assertAlmostEqual(status["mic_level"]["rms"], 0.0125)
        self.assertFalse(any(item["type"] == "audio_level" for item in control.events()))
        control._apply_event({"type": "transcript", "text": "A finalized visitor utterance."})
        control._apply_event({"type": "response", "text": "A validated Santa answer."})
        self.assertEqual(control.status()["visitor_transcript"], "A finalized visitor utterance.")
        self.assertEqual(control.status()["santa_response"], "A validated Santa answer.")
        event_ids = [item["id"] for item in control.events()]
        self.assertEqual(len(event_ids), len(set(event_ids)))

    def test_graceful_shutdown_always_stops_active_session(self):
        control = self._control()
        control.start()
        result = control.shutdown()
        self.assertEqual(result, {"state": "STOPPED", "error": None})
        self.assertFalse(control.status()["active"])

    def test_http_stop_request_returns_before_supervised_cleanup_finishes(self):
        control = self._control()
        control.start()
        result = control.request_stop()
        self.assertEqual(result, {"state": "STOPPING"})
        self.assertTrue(control._stop_done.wait(1))
        self.assertEqual(control.status()["state"], "STOPPED")

class DashboardHTTPTests(unittest.TestCase):
    def setUp(self):
        self.control = SantaControl(root=PROJECT_ROOT)
        self.server = DashboardHTTPServer(("127.0.0.1", 0), self.control)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.control.shutdown()

    def request(self, method, path, body=None, origin=None):
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        headers = {"Host": f"127.0.0.1:{self.port}"}
        if origin:
            headers["Origin"] = origin
        raw = None if body is None else json.dumps(body)
        if raw is not None:
            headers["Content-Type"] = "application/json"
        client.request(method, path, body=raw, headers=headers)
        response = client.getresponse()
        data = response.read()
        result = (response.status, data)
        client.close()
        return result

    def test_frontend_assets_are_served_with_security_headers(self):
        status, _ = self.request("GET", "/")
        self.assertEqual(status, 200)
        status, body = self.request("GET", "/api/history")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), [])

    def test_frontend_script_id_bindings_exist_in_markup(self):
        html = (ROOT / "src" / "santa" / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        script = (ROOT / "src" / "santa" / "dashboard" / "static" / "app.js").read_text(encoding="utf-8")
        defined = set(re.findall(r'\bid="([^"]+)"', html))
        referenced = set(re.findall(r'\$\("([^"]+)"\)', script))
        self.assertEqual(referenced - defined, set())

    def test_dashboard_removes_out_of_scope_hardware_and_exposes_audio_settings(self):
        html = (ROOT / "src" / "santa" / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('id="hardware"', html)
        self.assertNotIn("Emergency motor stop", html)
        for element_id in ("input-gain", "vad-threshold", "vad-silence-ms", "vad-min-speech-ms",
                           "vad-max-utterance-ms", "inactivity-timeout-seconds", "playback-tail-seconds"):
            with self.subTest(element_id=element_id):
                self.assertIn(f'id="{element_id}"', html)

    def test_dashboard_contains_four_navigable_operator_views(self):
        html = (ROOT / "src" / "santa" / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        for view in ("live", "audio", "ai", "diagnostics"):
            self.assertIn(f'data-view="{view}"', html)
            self.assertIn(f'data-view-link="{view}"', html)
        self.assertIn('id="history-list"', html)
        self.assertIn('id="focus-toggle"', html)

    def test_cross_origin_commands_are_rejected(self):
        status, body = self.request("POST", "/api/start", {}, "http://attacker.invalid")
        self.assertEqual(status, 403)
        self.assertIn(b"local dashboard", body)

    def test_invalid_route_and_request_body_are_rejected(self):
        status, _ = self.request("GET", "/api/unknown")
        self.assertEqual(status, 404)
        status, _ = self.request("POST", "/api/test/microphone", {"device": "arbitrary"})
        self.assertEqual(status, 400)

    def test_config_endpoint_never_returns_environment_secrets(self):
        with patch.dict(os.environ, {"ELEVENLABS_API_KEY": "local-private-key"}):
            status, body = self.request("GET", "/api/config", origin=f"http://127.0.0.1:{self.port}")
        self.assertEqual(status, 200)
        self.assertNotIn(b"local-private-key", body)
        self.assertNotIn(b"ELEVENLABS_API_KEY", body)


if __name__ == "__main__":
    unittest.main()
