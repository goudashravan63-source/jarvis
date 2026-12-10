# Jarvis v1: build contract

Goal: voice-first desktop Jarvis, dark UI, very fast replies, full laptop access behind a safety layer.

## Layout and owners
| Folder | What | Owner |
|---|---|---|
| `router/`, `brain/` | LLM failover (done), chat + tool loop | core |
| `voice/`, `app/` | wake word, STT, TTS, WebSocket server | core |
| `tools/`, `safety/` | laptop tools, risk gate, action log | tools agent |
| `ui/` | web UI (`ui/renderer/`) + Electron shell | UI agent |

## Tools and safety (Python 3.14, deps available: psutil, httpx, stdlib)
`tools/registry.py`:
```python
class Risk(StrEnum): SAFE, RISKY, BLOCKED
@dataclass(frozen=True)
class Tool:
    name: str; description: str; parameters: dict   # JSON schema, type=object
    run: Callable[..., str] | Callable[..., Awaitable[str]]   # kwargs; returns short text
    risk: Callable[[dict], Risk]
    summary: Callable[[dict], str]    # plain English, shown when asking for "yes"
    untrusted: bool = False           # output may hold text written by other people
def load_tools() -> dict[str, Tool]   # imports every module in tools/, each exposes TOOLS: list[Tool]
```
The owner adds a tool by dropping a new module into `tools/`.

`safety/guard.py`:
```python
Confirm = Callable[[str, str], Awaitable[bool]]   # (summary, detail) -> owner said yes
class Guard:
    def __init__(self, log_path: Path = ROOT/"logs/actions.log")
    async def execute(self, tool: Tool, args: dict, confirm: Confirm, tainted: bool) -> Outcome
@dataclass
class Outcome: status: Literal["done","refused","failed"]; output: str
```
SAFE runs at once. RISKY needs confirm. BLOCKED never runs. `tainted=True` (an untrusted tool already
ran this turn) upgrades any tool that can send data out or change things to RISKY. Never raises
(except CancelledError). Every call is logged. Secrets (`.env`, key files, credential stores) are
never readable. Keep schemas tiny: all tool schemas together under ~1,650 tokens (Groq limit 8K/min).

## Server protocol (`http://127.0.0.1:8766`)
Server serves `ui/renderer/` at `/` (index.html) and a WebSocket at `/ws?token=T`.
The page reads T from its own URL (`/?token=T`). No build step, no CDN: everything works offline.

Client → server (JSON text frames):
- `{"type":"text","text":str}` typed message
- `{"type":"confirm","id":str,"ok":bool}`
- `{"type":"listen"}` start listening now (orb click / hotkey)
- `{"type":"stop"}` interrupt: stop thinking/speaking
- `{"type":"speech_done"}` the audio queue finished playing
- binary frames: mic audio, 16 kHz mono int16 little-endian, ~80 ms (1280 samples) per frame, sent continuously while mic is on

Server → client:
- `{"type":"hello","voice":"elevenlabs"|"system","wake":bool,"providers":[str]}`
- `{"type":"state","state":"idle"|"listening"|"thinking"|"speaking"}`
- `{"type":"transcript","text":str}` what the owner said
- `{"type":"delta","text":str}` reply text, streamed
- `{"type":"done","first_ms":int,"total_ms":int}`
- `{"type":"speak","text":str,"audio":str|null}` base64 mp3; null → speak `text` with `speechSynthesis`. Queue them in order. Send `speech_done` when the queue empties.
- `{"type":"stop_audio"}` drop the queue now
- `{"type":"tool","id":str,"name":str,"summary":str,"status":"running"|"done"|"refused"|"failed"}`
- `{"type":"confirm","id":str,"summary":str,"detail":str}` show Yes/No; `{"type":"confirm_closed","id":str}` hides it
- `{"type":"error","message":str}`

## UI design direction
Subject: Tony Stark's workshop assistant on a real laptop. One signature element: a large living
reactor core (canvas/WebGL) that visibly differs per state and reacts to mic and voice amplitude.
Everything else quiet. Dark only. Palette: abyss #05070D, hull #0C1220, core ice #7DE3FF,
deep arc #2468FF, confirm amber #FFB347 (only for "needs your yes"), fault #FF5C6C.
Type: Michroma for the wordmark only, IBM Plex Sans for everything else (self-hosted via @fontsource,
files copied into `ui/renderer/fonts/`). No ALL-CAPS eyebrow labels. 60 fps, respect reduced motion.

## Live voice (added later)
Server to UI: `speak_pcm {audio}` (base64, 24 kHz mono 16-bit, played back to back),
`speak_end` (the UI answers `speech_done` once everything has sounded), `reminder {text}`.
