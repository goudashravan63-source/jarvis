"""Streamed speech must not break up when a chunk is late. Runs the real audio.js in Node."""

import itertools
import json
import shutil
import subprocess
from pathlib import Path

import pytest

AUDIO = Path(__file__).resolve().parent.parent / "ui" / "renderer" / "js" / "audio.js"
CHUNK = 0.2  # seconds of speech in one chunk

# A sound card with a clock we move by hand: it records when each chunk was told to start.
HARNESS = """
const starts = [];
let clock = 0;
const node = () => ({ connect() {}, disconnect() {} });
globalThis.AudioContext = class {
  state = 'running';
  destination = {};
  get currentTime() { return clock; }
  createAnalyser() { return node(); }
  createBuffer(_channels, length, rate) {
    const data = new Float32Array(length);
    return { duration: length / rate, getChannelData: () => data };
  }
  createBufferSource() {
    const source = { ...node(), stop() {} };
    source.start = (at) => starts.push([at, source.buffer.duration]);
    return source;
  }
};
const { createAudio } = await import(process.argv[1]);
const audio = createAudio({ onFrame() {}, onMicLost() {}, onPlayingChange() {}, onDrained() {} });
const chunk = Buffer.alloc(CHUNK_BYTES).toString('base64');
for (const at of JSON.parse(process.argv[2])) { clock = at; audio.speakPcm(chunk); }
console.log(JSON.stringify(starts));
""".replace("CHUNK_BYTES", str(int(CHUNK * 24000 * 2)))


def play(arrivals: list[float]) -> tuple[float, list[float]]:
    """(wait before the first sound, length of every break) for chunks arriving at these times."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    done = subprocess.run(
        [node, "--input-type=module", "-e", HARNESS, AUDIO.as_uri(), json.dumps(arrivals)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    starts = json.loads(done.stdout)
    breaks = [
        round(at - (before + length), 3)
        for (before, length), (at, _) in itertools.pairwise(starts)
        if at - (before + length) > 0.001
    ]
    return starts[0][0] - arrivals[0], breaks


def times(late: dict[int, float], count: int = 20) -> list[float]:
    """Chunks arriving as fast as they are spoken, some of them held up."""
    return [round(i * CHUNK + late.get(i, 0.0), 3) for i in range(count)]


def test_speech_starts_quickly() -> None:
    wait, breaks = play(times({}))
    assert wait <= 0.25
    assert breaks == []


def test_slightly_late_chunks_are_not_heard() -> None:
    _, breaks = play(times({3: 0.15, 4: 0.1, 9: 0.15}))
    assert breaks == []


def test_one_long_stall_does_not_leave_speech_breaking_up() -> None:
    # a one-second stall, then the line stays uneven
    late = {i: 1.0 for i in range(5, 20)}
    late.update({8: 1.3, 12: 1.3, 16: 1.35})
    _, breaks = play(times(late))
    assert len(breaks) == 1
