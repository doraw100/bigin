"""Speech output. Sentences are queued and spoken one by one so the robot starts
talking before the whole reply is ready, and can be stopped instantly (barge-in)."""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable

log = logging.getLogger(__name__)


class Voice:
    """Base class: implement `_say(text)`; `stop()` should interrupt it if possible."""

    def _say(self, text: str) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def stop(self) -> None:
        pass


class ConsoleVoice(Voice):
    def __init__(self, robot_name: str = "Mochi") -> None:
        self.robot_name = robot_name

    def _say(self, text: str) -> None:
        print(f"{self.robot_name}: {text}", flush=True)


class Pyttsx3Voice(Voice):
    """Offline voice that works on Windows/macOS/Linux. Fine for testing; switch to a
    natural-sounding cloud voice for the real robot."""

    def __init__(self, rate: float = 0.9) -> None:
        import pyttsx3

        self.engine = pyttsx3.init()
        self.engine.setProperty("rate", int(self.engine.getProperty("rate") * rate))

    def _say(self, text: str) -> None:
        self.engine.say(text)
        self.engine.runAndWait()

    def stop(self) -> None:
        self.engine.stop()


class Speaker:
    """Speaks queued sentences in a background thread."""

    def __init__(self, voice: Voice, on_start: Callable[[], None] | None = None,
                 on_done: Callable[[], None] | None = None) -> None:
        self.voice = voice
        self.on_start, self.on_done = on_start, on_done
        self._q: queue.Queue[str | None] = queue.Queue()
        self._idle = threading.Event()
        self._idle.set()
        threading.Thread(target=self._run, name="speaker", daemon=True).start()

    def say(self, sentence: str) -> None:
        self._idle.clear()
        self._q.put(sentence)

    def interrupt(self) -> None:
        """Child started talking: drop everything queued and stop speaking."""
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass
        self.voice.stop()

    def wait(self, timeout: float | None = None) -> bool:
        self._q.put(None)  # marker: becomes idle once everything before it is spoken
        return self._idle.wait(timeout)

    def _run(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                if self._q.empty():
                    self._idle.set()
                    if self.on_done:
                        self.on_done()
                continue
            if self.on_start:
                self.on_start()
            try:
                self.voice._say(item)
            except Exception:
                log.exception("speech failed")
