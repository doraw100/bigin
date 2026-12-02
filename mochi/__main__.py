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

from .robot import Robot


def start_app_server(robot: Robot, host: str, port: int) -> None:
    import uvicorn

    from .admin.api import create_app

    server = uvicorn.Server(uvicorn.Config(create_app(robot), host=host, port=port, log_level="warning"))
    threading.Thread(target=server.run, name="parent-app", daemon=True).start()
    print(f"保護者アプリ: http://<このPCのIPアドレス>:{port}  (同じPCなら http://localhost:{port})")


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
    parser.add_argument("--stt-model", default="small", help="faster-whisper model size")
    parser.add_argument("--camera-device", type=int, default=0)
    parser.add_argument("--voice", default="af_heart", help="Kokoro voice, e.g. af_heart, af_bella, bf_emma")
    parser.add_argument("--pitch", type=float, default=1.0,
                        help="raise the voice's pitch, e.g. 1.15 for a child-like voice (Kokoro only)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")

    llm = None
    if args.fake:
        from .llm import FakeChat

        llm = FakeChat()

    robot = Robot(args.data, llm=llm, model_dir=args.models)
    if args.mode == "run" and not args.no_mic:
        from .audio.tts import default_voice

        robot.speaker.voice = default_voice(robot.settings().speech_rate, args.models, args.voice, args.pitch)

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

    if not args.no_mic:
        robot.enable_microphone(args.stt_model)
    if not args.no_camera:
        try:
            robot.enable_camera(args.camera_device)
        except FileNotFoundError as e:
            print(f"カメラなしで起動します: {e}")
    print(f"{robot.settings().robot_name} が起きました。Ctrl+C で終了します。")
    try:
        robot.run()
    except KeyboardInterrupt:
        robot.stop()


if __name__ == "__main__":
    main()
