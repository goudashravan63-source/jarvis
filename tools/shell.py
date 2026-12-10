"""PowerShell for everything the other tools don't cover."""

from safety.powershell import classify_powershell
from safety.redact import redact
from tools._ps import clean_env, powershell
from tools.registry import Risk, Tool, schema

__all__ = ["TOOLS", "clean_env", "run_powershell"]
MAX_OUTPUT = 4000


def run_powershell(command: str) -> str:
    if classify_powershell(command) is Risk.BLOCKED:
        raise PermissionError("That command is blocked for safety.")
    output = redact(powershell(command, timeout=30)) or "Done (no output)."
    return output if len(output) <= MAX_OUTPUT else output[:MAX_OUTPUT] + "\n... (truncated)"


TOOLS = [
    Tool(
        name="run_powershell",
        outward=True,
        description="Run Windows PowerShell when no other tool fits.",
        parameters=schema({"command": {"type": "string"}}, "command"),
        run=run_powershell,
        risk=lambda args: classify_powershell(args.get("command", "")),
        summary=lambda args: f"Run this command: {args.get('command', '')}",
        untrusted=True,
    )
]
