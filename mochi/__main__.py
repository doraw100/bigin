"""Command line entry point.

  python -m mochi chat            # talk by keyboard (no mic/camera needed)
  python -m mochi chat --fake     # same, without an API key (canned replies)
  python -m mochi run             # full robot: mic + camera + parent app
  python -m mochi app             # parent app only
"""

from __future__ import annotations

import argparse
import logging
import os
import threading
from pathlib import Path

from .robot import Robot


def start_app_server(robot: Robot, host: str, port: int) -> None:
    import uvicorn

    from .admin.api import create_app

    server = uvicorn.Server(uvicorn.Config(create_app(robot), host=host, port=port, log_level="warning"))
    threading.Thread(target=server.run, name="parent-app", daemon=True).start()
    print(f"保護者アプリ: http://<このPCのIPアドレス>:{port}  (同じPCなら http://localhost:{port})")


def start_phone_server(robot: Robot, host: str, port: int, data_dir: Path) -> None:
    """The same app over https: phones allow the mic and camera only on https pages."""
    import uvicorn

    from .admin.api import create_app
    from .phone import ensure_certificate, lan_addresses

    addresses = lan_addresses()
    cert, key = ensure_certificate(data_dir / "tls", addresses)
    server = uvicorn.Server(uvicorn.Config(create_app(robot), host=host, port=port, log_level="warning",
                                           ssl_certfile=str(cert), ssl_keyfile=str(key)))
    threading.Thread(target=server.run, name="phone-app", daemon=True).start()
    where = addresses[0] if addresses else "<このPCのIPアドレス>"
    print("", flush=True)
    print("スマホを Mochi にするときは、スマホの Chrome でこのアドレスを開いてください:", flush=True)
    print(f"    https://{where}:{port}/phone", flush=True)
    print("（初回は「この接続ではプライバシーが保護されません」と出ます。"
          "「詳細設定」→「アクセスする」で進めます。家の中だけの接続です）", flush=True)
    print("", flush=True)


def chat(robot: Robot) -> None:
    people = {p["name"].lower(): p["id"] for p in robot.db.list_people()}
    current: int | None = next(iter(people.values()), None)
    print("キーボードで英語の会話を試せます。コマンド:")
    print("  /as 名前   話す人を切り替え    /see 名前  カメラに映ったことにする")
    print("  /end       会話を区切る        /quit      終了")
    if current:
        print(f"今の話し手: {robot.db.get_person(current)['name']}")
    threading.Thread(target=robot.run, name="robot", daemon=True).start()
    while True:
        try:
            line = input().strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        cmd, _, arg = line.partition(" ")
        people = {p["name"].lower(): p["id"] for p in robot.db.list_people()}
        if cmd == "/quit":
            break
        if cmd == "/end":
            robot.events.put(("end",))
        elif cmd in ("/as", "/see"):
            pid = people.get(arg.strip().lower())
            if not pid:
                print(f"'{arg}' は登録されていません。登録済み: {', '.join(people) or 'なし'}")
                continue
            if cmd == "/as":
                current = pid
                print(f"話し手: {arg}")
            else:
                robot.events.put(("seen", [pid]))
        else:
            robot.events.put(("text", line, current))
    robot.stop()


def main() -> None:
    parser = argparse.ArgumentParser(prog="mochi")
    parser.add_argument("mode", choices=["chat", "run", "app"])
    parser.add_argument("--data", default=os.environ.get("MOCHI_DATA_DIR", "data"))
    parser.add_argument("--models", default="models", help="folder with face model files")
    parser.add_argument("--fake", action="store_true", help="use canned replies instead of Claude")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--no-mic", action="store_true")
    parser.add_argument("--no-camera", action="store_true")
    parser.add_argument("--no-app", action="store_true")
    parser.add_argument("--phone", action="store_true",
                        help="use a phone (Chrome, https://<PC>:PHONE_PORT/phone) as mic, speaker and camera")
    parser.add_argument("--phone-port", type=int, default=8443)
    parser.add_argument("--stt-model", default="base.en",
                        help="faster-whisper model, e.g. tiny.en (fastest, English only), base.en (more accurate), small, small.en")
    parser.add_argument("--stt-language", default="en",
                        help='language the child speaks: "en" (English only) or "auto" to also hear Japanese')
    parser.add_argument("--stt", choices=["auto", "gemini", "whisper"], default="auto",
                        help="speech recognizer: gemini (cloud, English and Japanese; needs GEMINI_API_KEY), "
                             "whisper (on this computer), auto = gemini when the key is set")
    parser.add_argument("--brain", choices=["auto", "live", "turns"], default="auto",
                        help="live = OpenAI GPT-Live hears, thinks and speaks (phone mode only; needs "
                             "OPENAI_API_KEY); turns = hear -> Claude -> voice, one turn at a time; "
                             "auto = live when the key is set and --phone is used")
    parser.add_argument("--camera-device", type=int, default=0)
    parser.add_argument("--voice", default="af_heart", help="Kokoro voice, e.g. af_heart, af_bella, bf_emma")
    parser.add_argument("--cloud-voice", default="",
                        help="ElevenLabs voice ID: speak with the cloud voice (needs ELEVENLABS_API_KEY)")
    parser.add_argument("--cloud-model", default="eleven_v4_turbo", help="ElevenLabs model ID")
    parser.add_argument("--cloud-pitch", type=float, default=1.0, help="pitch change for the cloud voice")
    parser.add_argument("--azure-voice", default="",
                        help="Azure Speech voice, e.g. en-US-AnaNeural (needs AZURE_SPEECH_KEY and AZURE_SPEECH_REGION)")
    parser.add_argument("--azure-pitch", type=float, default=1.0, help="pitch change for the Azure voice")
    parser.add_argument("--pitch", type=float, default=1.0,
                        help="raise the voice's pitch, e.g. 1.15 for a child-like voice (Kokoro only)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")

    use_gemini = args.stt == "gemini" or (args.stt == "auto" and bool(os.environ.get("GEMINI_API_KEY")))
    if args.stt == "gemini" and not os.environ.get("GEMINI_API_KEY"):
        print("Gemini のキーがないため、パソコンの聞き取り（Whisper）を使います。", flush=True)
        use_gemini = False

    live_key = bool(os.environ.get("OPENAI_API_KEY"))
    use_live = args.brain == "live" or (args.brain == "auto" and args.phone and live_key)
    if use_live and not args.phone:
        raise SystemExit("GPT-Live は今はスマホモード（--phone）だけで使えます")
    if use_live and not live_key:
        raise SystemExit("OpenAI の API キーがありません。set-openai-key.cmd で登録してください")
    if use_live and args.mode != "run":
        raise SystemExit("GPT-Live は run モードで使います")

    llm = None
    if args.fake or use_live:  # with GPT-Live, Claude is not used (no Claude key needed)
        from .llm import FakeChat

        llm = FakeChat()

    robot = Robot(args.data, llm=llm, model_dir=args.models)
    if use_live:
        from .live.manager import LiveManager
        from .live.openai_live import MODEL
        from .phone import PhoneLink

        robot.phone = PhoneLink()
        robot.live = LiveManager(robot.db, robot.settings, robot.phone, robot.status)
        robot.phone.live = robot.live
        robot.phone.voice_fx = robot.settings().child_voice_strength
        s = robot.settings()
        print(f"会話: OpenAI {MODEL}（聞く・考える・話すを 1 つの AI で。13 歳以上の登録した人だけ）", flush=True)
        print(f"声: {s.live_voice}  子どもっぽさ {s.child_voice_strength}/100  "
              f"1 日の上限 {s.live_daily_minutes or 'なし'} 分  黙って {s.live_idle_timeout_s} 秒で待機  "
              f"{s.live_leave_minutes:g} 分見えなければ切る", flush=True)
    if args.mode == "run" and not args.no_mic and not use_live:
        from .audio.tts import default_voice

        s = robot.settings()
        robot.speaker.voice = default_voice(s.speech_rate, args.models, args.voice, args.pitch)
        if args.cloud_voice:
            from .audio.cloud_tts import ElevenLabsVoice

            if ElevenLabsVoice.configured():
                cloud = ElevenLabsVoice(args.cloud_voice, args.cloud_model, s.speech_rate, args.cloud_pitch,
                                        fallback=robot.speaker.voice if hasattr(robot.speaker.voice, "synthesize")
                                        else None)
                cloud.on_usage = lambda model, chars, usd: robot.db.add_usage(
                    f"elevenlabs/{model}", "voice", 0, 0, 0, chars, usd)
                robot.speaker.voice = cloud
                print(f"クラウドの声（ElevenLabs {args.cloud_model}）で話します。つながらないときはパソコンの声になります。",
                      flush=True)
            else:
                print("ElevenLabs のキーがないため、パソコンの声（Kokoro）で話します。", flush=True)
        if args.azure_voice:
            from .audio.azure_tts import AzureVoice

            if AzureVoice.configured():
                azure = AzureVoice(args.azure_voice, s.speech_rate, args.azure_pitch,
                                   fallback=robot.speaker.voice if hasattr(robot.speaker.voice, "synthesize")
                                   else None)
                azure.on_usage = lambda voice, chars, usd: robot.db.add_usage(
                    f"azure/{voice}", "voice", 0, 0, 0, chars, usd)
                robot.speaker.voice = azure
                print(f"クラウドの声（Azure {args.azure_voice}）で話します。つながらないときはパソコンの声になります。",
                      flush=True)
            else:
                print("Azure のキーがないため、パソコンの声（Kokoro）で話します。", flush=True)
        v = robot.speaker.voice
        if args.phone:
            from .phone import PhoneLink

            if not hasattr(v, "_play_remote"):
                raise SystemExit("スマホで話すには Kokoro か Azure の声が必要です")
            robot.phone = PhoneLink()
            v.sink = robot.phone  # the voice comes out of the phone
            if getattr(v, "fallback", None) is not None:
                v.fallback.sink = robot.phone
        if hasattr(robot.llm, "prewarm"):
            from .persona import build_system_prompt

            robot.llm.prewarm(build_system_prompt(s))  # the AI reads its instructions now
        if hasattr(v, "warm_up"):
            v.warm_up()  # load the voice now, not during the first reply
        if hasattr(v, "prepare_phrases"):
            from .conversation import BUDGET_LINE, LIMIT_LINE, REDIRECT_LINE
            from .persona import COMMON_LINES, REACTIONS

            v.cache_dir = Path(args.data) / "voice_cache"  # made voices are kept for next time
            # Every reply starts with a reaction: make them (and frequent lines) ready now.
            v.prepare_phrases(REACTIONS + COMMON_LINES + (BUDGET_LINE, LIMIT_LINE, REDIRECT_LINE))
            from .audio.singing import Singer

            robot.singer = Singer(v, v.cache_dir)
            robot.singer.prepare_all()  # songs are made in the background (once; kept on disk)
        print(f"声: {getattr(v, 'voice', type(v).__name__)}  高さ {getattr(v, 'pitch', 1.0)}  "
              f"話す速さ {v.rate}  （ふつう = 1.0）", flush=True)
        hearing = (f"Gemini（英語と日本語。つながらないときは {args.stt_model}）" if use_gemini
                   else args.stt_model)
        print(f"聞き取り: {hearing}  話し終わりの待ち時間 {s.end_of_turn_silence_ms / 1000} 秒  "
              f"途中で話しかけたら止まる: {'はい' if s.barge_in else 'いいえ'}  "
              f"すぐ答える: {'はい' if s.quick_reply else 'いいえ'}", flush=True)

    if args.mode == "app":
        import uvicorn

        from .admin.api import create_app

        uvicorn.run(create_app(robot), host=args.host, port=args.port)
        return

    if not args.no_app:
        start_app_server(robot, args.host, args.port)

    if args.mode == "chat":
        chat(robot)
        return

    if not args.no_mic and not use_live:
        robot.enable_microphone(args.stt_model, language=None if args.stt_language == "auto" else args.stt_language,
                                remote=args.phone, cloud=use_gemini)
    if not args.no_camera:
        try:
            robot.enable_camera(None if args.phone else args.camera_device)
        except FileNotFoundError as e:
            print(f"カメラなしで起動します: {e}")
    if robot.phone is not None:
        robot.phone.mic, robot.phone.camera = robot.mic, robot.camera
        if robot.mic is not None:
            robot.mic.speaking_now = robot.phone.speaking
            robot.mic.echo_now = robot.phone.echo_audible
            robot.mic.echo_percentile = 90
            robot.mic.barge_min_rms = 0.15
            # The phone's mic turns quiet sounds up (auto gain): a voice near it is ~0.4, small
            # noises and far-away talk ~0.03-0.08. Quieter than this is not someone talking to Mochi.
            robot.voice_floor = 0.1
        start_phone_server(robot, args.host, args.phone_port, Path(args.data))
    print(f"{robot.settings().robot_name} が起きました。Ctrl+C で終了します。")
    try:
        robot.run()
    except KeyboardInterrupt:
        robot.stop()


if __name__ == "__main__":
    main()
