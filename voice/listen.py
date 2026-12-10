"""Wake word and end-of-speech detection on 16 kHz mono int16 frames sent by the UI."""

from collections import deque
from collections.abc import Callable

import numpy as np

SAMPLE_RATE = 16000
FRAME = 1280  # 80 ms
WAKE_THRESHOLD = 0.5
SPEECH_THRESHOLD = 0.5
END_SILENCE = 9  # frames of quiet that end a sentence (~0.7 s)
NO_SPEECH = 75  # give up after ~6 s of nothing
MAX_FRAMES = 190  # ~15 s
PRE_ROLL = 5


class WakeWord:
    """openWakeWord 'Hey Jarvis' (runs locally; audio stays on the laptop until it fires)."""

    def __init__(self) -> None:
        import openwakeword
        from openwakeword.model import Model

        self._model = Model(wakeword_model_paths=[openwakeword.models["hey_jarvis"]["model_path"]])

    def __call__(self, frame: np.ndarray) -> bool:
        if max(self._model.predict(frame).values()) < WAKE_THRESHOLD:
            return False
        self.reset()
        return True

    def reset(self) -> None:
        for scores in self._model.prediction_buffer.values():
            scores.clear()
        # the model keeps recent audio features; flush them so one "Hey Jarvis" fires once
        silence = np.zeros(FRAME, dtype=np.int16)
        for _ in range(16):
            self._model.predict(silence)
        for scores in self._model.prediction_buffer.values():
            scores.clear()


def silero() -> Callable[[np.ndarray], float]:
    from openwakeword.vad import VAD

    vad = VAD()
    return lambda frame: float(vad.predict(frame, frame_size=640))


class Recorder:
    """Collects one spoken sentence."""

    def __init__(self, speech_score: Callable[[np.ndarray], float]) -> None:
        self._score = speech_score
        self._before: deque[np.ndarray] = deque(maxlen=PRE_ROLL)
        self.start()

    def start(self) -> None:
        self._frames: list[np.ndarray] = []
        self._before.clear()
        self._seen = 0
        self._quiet = 0
        self._speaking = False
        self._done = False

    @property
    def hearing(self) -> bool:
        """Someone is in the middle of a sentence."""
        return self._speaking and not self._done

    def feed(self, frame: np.ndarray) -> tuple[bool, bytes]:
        """(finished, audio). Finished with empty audio means nobody spoke."""
        self._seen += 1
        voiced = self._score(frame) >= SPEECH_THRESHOLD
        if not self._speaking:
            if not voiced:
                self._before.append(frame)
                return self._seen >= NO_SPEECH, b""
            self._speaking = True
            self._frames.extend(self._before)
        self._frames.append(frame)
        self._quiet = 0 if voiced else self._quiet + 1
        if self._quiet >= END_SILENCE or self._seen >= MAX_FRAMES:
            self._done = True
            return True, np.concatenate(self._frames).tobytes()
        return False, b""
