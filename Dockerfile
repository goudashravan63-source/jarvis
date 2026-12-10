# The Jarvis core. Use it from a browser on the same computer: it brings the microphone and speakers.
FROM python:3.14.8-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /usr/local/bin/uv
WORKDIR /jarvis
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev
ENV PATH="/jarvis/.venv/bin:$PATH" PYTHONUNBUFFERED=1 JARVIS_HOST=0.0.0.0

# named folders only: nothing personal can slip into the image
COPY app app
COPY brain brain
COPY router router
COPY safety safety
COPY tools tools
COPY voice voice
COPY ui/renderer ui/renderer
# the wake-word and end-of-speech models come with the library: fail the build if they do not load
RUN python -c "from voice.listen import WakeWord, silero; WakeWord(); silero()"

EXPOSE 8766
CMD ["python", "-m", "app"]
