"""Run the localhost Olaf dashboard API (mock by default; live is opt-in)."""
import sys
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mock-budget-db', type=Path)
    parser.add_argument('--enable-live', action='store_true', help='Permit explicit selection of live mode; requires live allowances')
    parser.add_argument('--enable-mock-streaming', action='store_true',
                        help='Enable the synthetic, loopback-only speculative dashboard engine')
    parser.add_argument('--live-budget-db', type=Path)
    parser.add_argument('--input-device', type=int)
    parser.add_argument('--output-device', type=int)
    parser.add_argument('--port', type=int, default=8766, help='Local dashboard port (default: 8766)')
    parser.add_argument('--gain', type=float, default=1.0)
    for name in ('stt', 'llm', 'tts'):
        parser.add_argument(f'--mock-{name}-allowance')
        parser.add_argument(f'--live-{name}-allowance')
    return parser


def main(argv: list[str] | None = None) -> None:
    import uvicorn
    from santa.cloud_dashboard.api import create_app
    from santa.cloud_dashboard.budget import BudgetLedger
    from santa.cloud_dashboard.controller import SessionController

    parser = build_parser()
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error('--port must be between 1 and 65535')
    ids = {name: getattr(args, f'mock_{name}_allowance') for name in ('stt', 'llm', 'tts')}
    if bool(args.mock_budget_db) != all(ids.values()) or (not args.mock_budget_db and any(ids.values())):
        parser.error('Provide a mock budget database and all three allowance IDs together')
    live_ids = {name: getattr(args, f'live_{name}_allowance') for name in ('stt', 'llm', 'tts')}
    if args.enable_live != bool(args.live_budget_db and all(live_ids.values())) or (
            not args.enable_live and (args.live_budget_db or any(live_ids.values()))):
        parser.error('Live mode requires --enable-live, a live budget database, and all three live allowance IDs')
    if args.enable_mock_streaming and (args.enable_live or args.live_budget_db or any(live_ids.values())):
        parser.error('--enable-mock-streaming cannot be combined with live-provider options')
    if args.enable_mock_streaming and (args.mock_budget_db or any(ids.values())):
        parser.error('--enable-mock-streaming owns a fresh disposable mock ledger; do not supply mock allowances')

    runtime = None
    live_ledger = live_factory = None
    if args.enable_live:
        import os
        from santa.config import load_dotenv
        from santa.cloud_dashboard.live_budget import LiveLimits
        from santa.audio.cloud_runtime import make_providers, SoundDevicePlayback
        from santa.dialogue.groq import Config
        from santa.stt.groq import GroqSTTConfig
        from santa.tts.fish_audio import MODEL_ID, VOICE_ID, FishAudioClient, configured_api_key
        load_dotenv(ROOT / '.env')
        live_ledger = BudgetLedger(args.live_budget_db)
        limits = LiveLimits(live_ledger, live_ids, remote_enabled=True)
        GroqSTTConfig.from_environment().validate()
        llm_config = Config.from_environment(); llm_config.validate()
        if llm_config.reasoning_effort != 'low':
            parser.error('Live mode requires GROQ_LLM_REASONING_EFFORT=low')
        fish_key = configured_api_key()
        voice = os.environ.get('FISH_VOICE_ID', VOICE_ID)
        model = os.environ.get('FISH_MODEL_ID', MODEL_ID)
        FishAudioClient(fish_key, voice_id=voice, model_id=model)
        def live_factory(output_device):
            return (*make_providers(limits, fish_key, voice, model), SoundDevicePlayback(output_device))
    if args.enable_mock_streaming:
        from santa.cloud_dashboard.mock_streaming import MockStreamingRuntime
        try:
            runtime = MockStreamingRuntime(ROOT)
        except Exception as exc:
            parser.error(f'Could not start the local mock streaming fixture: {type(exc).__name__}')
        control = runtime.controller
    else:
        control = SessionController(mock_ledger=BudgetLedger(args.mock_budget_db) if args.mock_budget_db else None,
                                    mock_allowances=ids if args.mock_budget_db else None,
                                    live_ledger=live_ledger, live_allowances=live_ids if live_ledger else None,
                                    live_factory=live_factory)
    try:
        control.configure({'input_device': args.input_device, 'output_device': args.output_device, 'gain': args.gain})
    except (RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    app = create_app(control, shutdown_hooks=runtime.shutdown_hooks() if runtime else (), port=args.port)
    try:
        uvicorn.run(app, host='127.0.0.1', port=args.port, log_level='warning')
    finally:
        if runtime is not None:
            runtime.close_fixtures()


if __name__ == '__main__':
    main()
