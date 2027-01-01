"""Mochi sings: old nursery rhymes (no copyright) made from its own speaking voice.

Each word is spoken by the voice on its own (and kept, like other voices), then every note is
tuned to the melody's pitch and stretched to the note's length, with a light vibrato on long
notes. It sounds like a sing-song robot rather than a real singer, which suits a toy bear.

Songs are written as lyrics + notes:
    "Twin-kle twin-kle lit-tle star"  /  "C4 C4 G4 G4 A4 A4 G4:2"
Syllables are split by "-" and spaces; each gets one note ("G4:2" = two beats, default one).
"_" holds the previous word over one more note. "{name}", "{animal}" and "{sound}" are filled in.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

BPM = 88  # a little slow: easier for children to follow (and to sing along)
SAMPLE_RATE = 24000

E_I = "ee eye ee eye oh"
TWINKLE = "C4 C4 G4 G4 A4 A4 G4:2"
WONDER = "F4 F4 E4 E4 D4 D4 C4:2"
ABOVE = "G4 G4 F4 F4 E4 E4 D4:2"

SONGS: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "twinkle": ("Twinkle, Twinkle, Little Star", [
        ("Twin-kle twin-kle lit-tle star", TWINKLE),
        ("How I won-der what you are", WONDER),
        ("Up a-bove the world so high", ABOVE),
        ("Like a dia-mond in the sky", ABOVE),
        ("Twin-kle twin-kle lit-tle star", TWINKLE),
        ("How I won-der what you are", WONDER),
    ]),
    "abc": ("The ABC Song", [
        ("A B C D E F G", TWINKLE),
        ("H I J K L M N O P", "F4 F4 E4 E4 D4:0.5 D4:0.5 D4:0.5 D4:0.5 C4:2"),
        ("Q R S T U V", "G4 G4 F4:2 E4 E4 D4:2"),
        ("W _ _ X Y and Z", "G4:0.5 G4:0.5 G4 F4 E4 E4 D4:2"),
        ("Now I know my A B C's", TWINKLE),
        ("Next time won't you sing with me", WONDER),
    ]),
    "mary": ("Mary Had a Little Lamb", [
        ("Ma-ry had a lit-tle lamb", "E4 D4 C4 D4 E4 E4 E4:2"),
        ("lit-tle lamb lit-tle lamb", "D4 D4 D4:2 E4 G4 G4:2"),
        ("Ma-ry had a lit-tle lamb its fleece was white as snow",
         "E4 D4 C4 D4 E4 E4 E4 E4 D4 D4 E4 D4 C4:3"),
    ]),
    "row": ("Row, Row, Row Your Boat", [
        ("Row row row your boat", "C4:1.5 C4:1.5 C4 D4:0.5 E4:1.5"),
        ("gent-ly down the stream", "E4 D4:0.5 E4 F4:0.5 G4:3"),
        ("mer-ri-ly mer-ri-ly mer-ri-ly mer-ri-ly",
         "C5:0.5 C5:0.5 C5:0.5 G4:0.5 G4:0.5 G4:0.5 E4:0.5 E4:0.5 E4:0.5 C4:0.5 C4:0.5 C4:0.5"),
        ("life is but a dream", "G4 F4:0.5 E4 D4:0.5 C4:3"),
    ]),
    "birthday": ("Happy Birthday", [
        ("Hap-py birth-day to you", "G4:0.75 G4:0.25 A4 G4 C5 B4:2"),
        ("Hap-py birth-day to you", "G4:0.75 G4:0.25 A4 G4 D5 C5:2"),
        ("Hap-py birth-day dear {name} _", "G4:0.75 G4:0.25 G5 E5 C5 B4 A4:2"),
        ("Hap-py birth-day to you", "F5:0.75 F5:0.25 E5 C5 D5 C5:3"),
    ]),
    "baa": ("Baa, Baa, Black Sheep", [
        ("Baa baa black sheep have you an-y wool", "C4 C4 G4 G4 A4:0.5 A4:0.5 A4:0.5 A4:0.5 G4:2"),
        ("Yes sir yes sir three bags full", "F4 F4 E4 E4 D4 D4 C4:2"),
        ("One for the mas-ter one for the dame", "G4 G4:0.5 G4:0.5 F4 F4 E4 E4:0.5 E4:0.5 D4:2"),
        ("and one for the lit-tle boy who lives down the lane",
         "G4:0.5 G4:0.5 G4:0.5 G4:0.5 F4:0.5 F4:0.5 F4 E4:0.5 E4:0.5 E4:0.5 E4:0.5 D4:2"),
        ("Baa baa black sheep have you an-y wool", "C4 C4 G4 G4 A4:0.5 A4:0.5 A4:0.5 A4:0.5 G4:2"),
        ("Yes sir yes sir three bags full", "F4 F4 E4 E4 D4 D4 C4:2"),
    ]),
    "farm": ("Old MacDonald Had a Farm", [
        ("Old Mac-Don-ald had a farm", "C4 C4 C4 G3 A3 A3 G3:2"),
        (E_I, "E4 E4 D4 D4 C4:2"),
        ("and on his farm he had a {animal}", "G3 C4 C4 C4 G3 A3 A3 G3:2"),
        (E_I, "E4 E4 D4 D4 C4:2"),
        ("with a {sound} {sound} here and a {sound} {sound} there",
         "G3:0.5 G3:0.5 C4 C4 C4:2 G3:0.5 G3:0.5 C4 C4 C4:2"),
        ("here a {sound} there a {sound} ev-ery-where a {sound} {sound}",
         "C4:0.5 C4:0.5 C4 C4:0.5 C4:0.5 C4 C4:0.5 C4:0.5 C4:0.5 C4:0.5 C4 C4"),
        ("Old Mac-Don-ald had a farm", "C4 C4 C4 G3 A3 A3 G3:2"),
        (E_I, "E4 E4 D4 D4 C4:2"),
    ]),
}
ANIMALS = {"cow": "moo", "duck": "quack", "pig": "oink", "dog": "woof", "cat": "meow",
           "sheep": "baa", "horse": "neigh"}
NOTE_NAMES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


@dataclass
class Note:
    word: str      # the word this note belongs to (sung from that word's sound)
    part: int      # which piece of the word (0 = first)
    parts: int     # how many pieces (notes) the word is spread over
    midi: float
    beats: float


def midi_of(name: str) -> float:
    m = re.fullmatch(r"([A-G])(#|b)?(-?\d)", name)
    if not m:
        raise ValueError(f"bad note {name!r}")
    step = NOTE_NAMES[m.group(1)] + {"#": 1, "b": -1, None: 0}[m.group(2)]
    return 12 * (int(m.group(3)) + 1) + step


def parse_line(lyrics: str, notes: str, fill: dict[str, str]) -> list[Note]:
    """One line of a song -> its notes, each knowing which word (and which piece of it) to sing."""
    pieces: list[tuple[str, int]] = []  # (word, syllable count) in order, "_" extends the last
    for token in lyrics.split():
        if token == "_":
            word, n = pieces[-1]
            pieces[-1] = (word, n + 1)
            continue
        for key, value in fill.items():
            token = token.replace("{" + key + "}", value)
        syllables = token.split("-")
        pieces.append(("".join(syllables), len(syllables)))
    tones = []
    for t in notes.split():
        name, _, beats = t.partition(":")
        tones.append((midi_of(name), float(beats or 1)))
    if sum(n for _, n in pieces) != len(tones):
        raise ValueError(f"{lyrics!r}: {sum(n for _, n in pieces)} syllables but {len(tones)} notes")
    out, i = [], 0
    for word, n in pieces:
        for part in range(n):
            midi, beats = tones[i]
            out.append(Note(word, part, n, midi, beats))
            i += 1
    return out


def song_notes(key: str, arg: str | None = None) -> list[Note]:
    title, lines = SONGS[key]
    animal = arg if key == "farm" and arg in ANIMALS else "cow"
    name = clean_name(arg) if key == "birthday" else "friend"
    fill = {"name": name, "animal": animal, "sound": ANIMALS[animal]}
    notes: list[Note] = []
    for lyrics, tones in lines:
        notes += parse_line(lyrics, tones, fill)
    return notes


def clean_name(arg: str | None) -> str:
    name = re.sub(r"[^A-Za-z]", "", arg or "")[:20]
    return name.capitalize() if name else "friend"


# -- sound -------------------------------------------------------------------
def split_word(audio: np.ndarray, parts: int) -> list[np.ndarray]:
    """Cut a word into `parts` pieces at the quietest moments near even splits (syllables)."""
    if parts <= 1 or len(audio) < parts * 480:
        return [audio] * parts if parts > 1 else [audio]
    hop = 240
    env = np.sqrt(np.convolve(audio ** 2, np.ones(hop) / hop, mode="same"))
    cuts, n = [0], len(audio)
    for k in range(1, parts):
        ideal = n * k // parts
        lo, hi = max(cuts[-1] + hop, ideal - n // (parts * 3)), min(n - hop, ideal + n // (parts * 3))
        cuts.append(lo + int(np.argmin(env[lo:hi])) if hi > lo else ideal)
    cuts.append(n)
    return [audio[a:b] for a, b in zip(cuts, cuts[1:])]


def pitch_track(audio: np.ndarray, sr: int = SAMPLE_RATE) -> np.ndarray | None:
    """The voice's pitch (Hz) for every sample; None if there is no voiced sound."""
    import librosa

    hop, frame = 120, 1024
    x = audio if len(audio) >= frame + hop else np.pad(audio, (0, frame + hop - len(audio)))
    f0 = librosa.yin(x, fmin=110, fmax=900, sr=sr, frame_length=frame, hop_length=hop)
    rms = librosa.feature.rms(y=x, frame_length=frame, hop_length=hop)[0][: len(f0)]
    f0 = f0[: len(rms)]
    voiced = rms > max(0.01, 0.12 * float(np.max(rms)))
    if voiced.sum() < 2:
        return None
    idx = np.arange(len(f0))
    f0 = np.interp(idx, idx[voiced], f0[voiced])  # carry the pitch over breaths and consonants
    f0 = np.convolve(np.pad(f0, 2, mode="edge"), np.ones(5) / 5, mode="valid")
    return np.interp(np.arange(len(audio)), idx * hop + frame // 2, f0)


def vowel_span(audio: np.ndarray, sr: int = SAMPLE_RATE) -> tuple[int, int]:
    """Where the vowel is: the part louder than half of the loudest moment."""
    hop = sr // 100
    if len(audio) < 4 * hop:
        return 0, len(audio)
    env = np.sqrt(np.convolve(audio ** 2, np.ones(hop) / hop, mode="same"))
    loud = np.nonzero(env > 0.5 * float(np.max(env)))[0]
    if not len(loud):  # silence
        return 0, len(audio)
    return int(loud[0]), int(loud[-1]) + 1


def tune(audio: np.ndarray, target_hz: float, seconds: float, vibrato: bool,
         sr: int = SAMPLE_RATE) -> np.ndarray:
    """Sing this piece of a word at `target_hz` for `seconds`."""
    from .tts import time_stretch

    if len(audio) < 2:
        return np.zeros(int(seconds * sr), np.float32)
    f0 = pitch_track(audio, sr)
    factor = np.full(len(audio), 1.0) if f0 is None else target_hz / np.maximum(f0, 50.0)
    factor = np.clip(factor, 0.5, 2.0)
    out_time = np.concatenate([[0.0], np.cumsum(1.0 / factor[:-1])])
    positions = np.interp(np.arange(int(out_time[-1])), out_time, np.arange(len(audio)))
    y = np.interp(positions, np.arange(len(audio)), audio).astype(np.float32)
    want = int(seconds * sr)
    # Stretch only the vowel (the loud middle) to fill the note; consonants keep their length,
    # so words stay clear ("lit-tle star", not "lu-la clai").
    a, b = vowel_span(y, sr)
    head, body, tail = y[:a], y[a:b], y[b:]
    room = want - len(head) - len(tail)
    if room < sr // 50:  # a very short note: squeeze the whole piece instead
        body, head, tail, room = y, y[:0], y[:0], want
    if len(body) > sr // 20 and abs(room / len(body) - 1) > 0.01:
        try:
            body = time_stretch(body, room / len(body), sr)
        except ValueError:  # too short to stretch nicely: just squeeze it
            body = np.interp(np.linspace(0, len(body) - 1, room), np.arange(len(body)), body).astype(np.float32)
    y = np.concatenate([head, body, tail])[:want]
    if len(y) < want:
        y = np.concatenate([y, np.zeros(want - len(y), np.float32)])
    if vibrato and seconds >= 0.5:
        t = np.arange(want) / sr
        ramp = np.clip((t - 0.25) / 0.2, 0, 1)  # starts after a moment, like a singer
        depth = 2 ** (0.3 / 12) - 1
        positions = np.clip(np.arange(want) + np.cumsum(depth * ramp * np.sin(2 * np.pi * 5.5 * t)), 0, want - 1)
        y = np.interp(positions, np.arange(want), y).astype(np.float32)
    fade = min(int(0.025 * sr), len(y) // 4)
    if fade:
        ramp = np.linspace(0, 1, fade, dtype=np.float32)
        y[:fade] *= ramp
        y[-fade:] *= ramp[::-1]
    return y


def join(notes: list[np.ndarray], overlap_s: float = 0.025, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Put notes one after another, each starting `overlap_s` before the last one ends
    (smooth, like one breath), keeping the total length (each note's slot) the same."""
    ov = int(overlap_s * sr)
    total = sum(len(n) for n in notes)
    out = np.zeros(total + ov, np.float32)
    pos = 0
    for n in notes:
        start = max(0, pos - ov) if pos else 0
        out[start:start + len(n)] += n
        pos += len(n)
    return out[:total]


class Singer:
    """Makes songs with the robot's voice (`voice.synthesize`) and keeps them on disk."""

    def __init__(self, voice, cache_dir: Path | None = None) -> None:
        self.voice = voice
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self._lock = threading.Lock()
        self._voice_hz: float | None = None

    def word(self, word: str, hz: float | None = None) -> np.ndarray:
        """The word, said on its own (at about `hz` if the voice can do that itself)."""
        if hz is None or not hasattr(self.voice, "sing_word"):
            return np.asarray(self.voice.synthesize(f"[calm] {word}"), dtype=np.float32)
        hz = float(round(hz))
        path = None
        if self.cache_dir:
            ident = f"{type(self.voice).__name__}|{getattr(self.voice, 'voice', '')}|{word}|{hz}"
            path = self.cache_dir / "song-words" / f"{hashlib.sha1(ident.encode()).hexdigest()[:20]}.npy"
            if path.exists():
                return np.load(path)
        try:
            audio = np.asarray(self.voice.sing_word(word, hz), dtype=np.float32)
        except Exception:  # noqa: BLE001 - offline: the normal voice, tuned afterwards
            log.warning("could not make the sung word %r; using the speaking voice", word)
            return np.asarray(self.voice.synthesize(f"[calm] {word}"), dtype=np.float32)
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            np.save(path, audio)
        return audio

    def voice_hz(self) -> float:
        """The voice's usual pitch: songs are moved up or down to suit it."""
        if self._voice_hz is None:
            pitches = []
            for w in ("star", "you", "sing", "day", "high"):
                f0 = pitch_track(self.word(w))
                if f0 is not None:
                    pitches.append(float(np.median(f0)))
            self._voice_hz = float(np.median(pitches)) if pitches else 260.0
        return self._voice_hz

    def _path(self, key: str, arg: str | None) -> Path | None:
        if not self.cache_dir:
            return None
        ident = "|".join([Path(__file__).read_text(encoding="utf-8"), type(self.voice).__name__,
                          str(getattr(self.voice, "voice", "")), str(getattr(self.voice, "pitch", "")),
                          str(getattr(self.voice, "rate", "")), key, str(arg)])
        return self.cache_dir / f"song-{key}-{hashlib.sha1(ident.encode()).hexdigest()[:16]}.npy"

    def render(self, key: str, arg: str | None = None) -> np.ndarray:
        if key == "birthday":
            arg = clean_name(arg)
        elif key == "farm":
            arg = arg if arg in ANIMALS else "cow"
        else:
            arg = None
        path = self._path(key, arg)
        if path is not None and path.exists():
            return np.load(path)
        with self._lock:
            notes = song_notes(key, arg)
            mids = sorted(n.midi for n in notes)
            voice_midi = 69 + 12 * np.log2(self.voice_hz() / 440.0)
            # Put the middle of the melody a little below the voice's usual pitch
            # (raising a voice a lot sounds squeaky).
            shift = round(voice_midi - mids[len(mids) // 2]) - 1
            beat = 60.0 / BPM
            pieces: dict[str, list[np.ndarray]] = {}
            out = []
            for n in notes:
                hz = 440.0 * 2 ** ((n.midi + shift - 69) / 12)
                if n.word not in pieces:  # said at the pitch of its first note
                    pieces[n.word] = split_word(self.word(n.word, hz), n.parts)
                part = pieces[n.word][min(n.part, len(pieces[n.word]) - 1)]
                out.append(tune(part, hz, n.beats * beat, vibrato=n.beats >= 1))
                if n.part == n.parts - 1:
                    pieces.pop(n.word)  # a word sung again later is cut again
            song = join(out + [np.zeros(int(0.3 * SAMPLE_RATE), np.float32)])
            peak = float(np.max(np.abs(song))) or 1.0
            song = (song * (0.9 / peak)).astype(np.float32)
            if path is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                np.save(path, song)
            return song

    def prepare_all(self) -> None:
        """Make every song now (in the background), so singing starts at once later."""
        def work() -> None:
            for key in SONGS:
                try:
                    self.render(key, "friend" if key == "birthday" else None)
                except Exception:  # noqa: BLE001 - that song is made when asked instead
                    log.exception("could not prepare the song %s", key)

        threading.Thread(target=work, name="songs", daemon=True).start()


SING_TAG = re.compile(r"\[sing:([a-z]+)(?::([^\]]{1,24}))?\]", re.IGNORECASE)


def song_list_for_prompt() -> str:
    return ", ".join(f"{key} ({title})" for key, (title, _) in SONGS.items())
