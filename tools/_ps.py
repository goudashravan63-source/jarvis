"""Start PowerShell without secrets, without a profile and without any quoting layer."""

import base64
import os
import subprocess
from pathlib import Path

from safety.redact import ROOT, SECRET_NAME

_PRELUDE = (
    "$ProgressPreference='SilentlyContinue'\n[Console]::OutputEncoding=[Text.Encoding]::UTF8\n"
)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def clean_env() -> dict[str, str]:
    hidden = set()
    try:
        for line in (ROOT / ".env").read_text("utf-8", errors="replace").splitlines():
            hidden.add(line.partition("=")[0].strip().upper())
    except OSError:
        pass
    return {
        name: value
        for name, value in os.environ.items()
        if not SECRET_NAME.search(name) and name.upper() not in hidden
    }


def powershell(script: str, timeout: float = 10) -> str:
    """Run a script and return its output. The script reaches PowerShell byte for byte."""
    root = os.environ.get("SystemRoot", "C:\\Windows")
    encoded = base64.b64encode((_PRELUDE + script).encode("utf-16-le")).decode("ascii")
    process = subprocess.Popen(
        [
            str(Path(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")),
            "-NoProfile",
            "-NonInteractive",
            "-OutputFormat",
            "Text",
            "-EncodedCommand",
            encoded,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=clean_env(),
        cwd=Path.home(),
        creationflags=NO_WINDOW,
    )
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(process.pid)],
            capture_output=True,
            creationflags=NO_WINDOW,
            check=False,
        )
        process.communicate()
        raise TimeoutError(f"PowerShell took longer than {timeout:.0f} seconds.") from None
    output = out.decode("utf-8", errors="replace").strip()
    if process.returncode != 0:
        error = err.decode("utf-8", errors="replace").strip() or output
        raise RuntimeError(error[:1000] or f"PowerShell exit code {process.returncode}")
    return output
