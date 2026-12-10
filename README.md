# Jarvis

A personal, voice-first assistant: wake word "Hey Jarvis", spoken answers, app control, memory.
Built to run on free tiers, with a local model for when there is no internet.

## Run on Windows (all features)

1. Install [uv](https://docs.astral.sh/uv/), [Node.js](https://nodejs.org/), Git and
   [Ollama](https://ollama.com/).
2. Clone this repo, then:
   ```powershell
   uv sync
   Copy-Item .env.example .env   # type your keys after the = signs
   ollama pull qwen3.5:4b        # offline brain, about 3.3 GB
   ```
3. Double-click `Start Jarvis.cmd`. The first start downloads the offline speech model
   (about 500 MB).

More setup (Gmail, Calendar, Telegram, browser extension): `docs/setup.md`.

## Run with Docker

1. Install Docker Desktop. For the offline brain, install Ollama on the computer too.
2. Create `.env` from `.env.example`. Add a line `JARVIS_TOKEN=` with a long random text of your own.
3. ```powershell
   docker compose up --build -d
   ```
4. Open `http://localhost:8766/?token=YOUR_TOKEN` and allow the microphone.

In Docker, Jarvis can chat, listen, speak, remember and look things up. It **cannot** open apps,
control Windows or read your screen: use the Windows way for those.

## Offline

When there is no internet, or every free key has run out:

| Part | Used instead |
|---|---|
| Brain | Ollama on this computer (slower, less clever) |
| Speech to text | Whisper on this computer |
| Voice | the Windows or browser voice |

## Moving to another device

Your keys (`.env`) and your personal files (`data/`) are never in Git. Copy them yourself,
for example with a USB drive.

## Develop

```powershell
uv run pytest          # tests (no keys or internet needed)
uv run ruff check .    # lint
uv run ruff format .   # format
```

CI (GitHub Actions) runs lint, format check, tests and the Docker build on every push.
