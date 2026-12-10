"""The only way a tool runs: classify, ask the owner when needed, log, then run."""

import asyncio
import copy
import inspect
import json
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from safety.redact import ROOT, redact
from tools.registry import Risk, Tool

Confirm = Callable[[str, str], Awaitable[bool]]  # (summary, detail) -> owner said yes

MAX_OUTPUT = 6000
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool}


@dataclass
class Outcome:
    status: Literal["done", "refused", "failed"]
    output: str


def _problem(schema: dict, args: Any) -> str | None:
    if not isinstance(args, dict):
        return "arguments must be an object"
    properties = schema.get("properties", {})
    if unknown := [k for k in args if k not in properties]:
        return f"unknown argument {unknown[0]!r}"
    if missing := [k for k in schema.get("required", []) if k not in args]:
        return f"missing argument {missing[0]!r}"
    for key, value in args.items():
        rule = properties[key]
        kind = _TYPES.get(rule.get("type"))
        wrong_bool = isinstance(value, bool) and rule.get("type") != "boolean"
        if kind and (wrong_bool or not isinstance(value, kind)):
            return f"argument {key!r} must be a {rule['type']}"
        if "enum" in rule and value not in rule["enum"]:
            return f"argument {key!r} must be one of {rule['enum']}"
    return None


def _visible(text: str) -> str:
    """Show control and direction-changing characters, so the owner sees what will really run."""
    return "".join(
        c if c == "\n" or unicodedata.category(c)[0] not in "CZ" or c == " " else f"\\u{ord(c):04x}"
        for c in text
    )


def _short(value: Any) -> Any:
    if isinstance(value, str):
        value = redact(value)
        return value if len(value) <= 300 else f"{value[:300]}... ({len(value)} characters)"
    if isinstance(value, dict):
        return {str(k): _short(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_short(v) for v in value]
    return value


class Guard:
    def __init__(
        self, log_path: Path = ROOT / "logs" / "actions.log", ask_first: bool = True
    ) -> None:
        self.log_path = Path(log_path)
        self.ask_first = ask_first  # False: the owner chose to run risky actions unasked

    def _log(self, record: dict, status: str, note: str = "") -> bool:
        entry = {"time": datetime.now().isoformat(timespec="seconds"), **record, "status": status}
        if note:
            entry["note"] = _short(note)
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as log:
                log.write(json.dumps(entry, default=repr) + "\n")
        except OSError, ValueError, TypeError:
            return False
        return True

    async def execute(self, tool: Tool, args: dict, confirm: Confirm, tainted: bool) -> Outcome:
        record: dict = {"tool": tool.name, "tainted": bool(tainted)}
        try:
            return await self._execute(record, tool, args, confirm, tainted)
        except asyncio.CancelledError:
            self._log(record, "cancelled")
            raise
        except (Exception, SystemExit) as exc:
            message = redact(f"{type(exc).__name__}: {exc}")[:500]
            self._log(record, "failed", message)
            return Outcome("failed", message)

    async def _execute(
        self, record: dict, tool: Tool, args: dict, confirm: Confirm, tainted: bool
    ) -> Outcome:
        args = copy.deepcopy(args)  # what is checked is exactly what runs
        record["args"] = _short(args)
        if problem := _problem(tool.parameters, args):
            self._log(record, "failed", problem)
            return Outcome("failed", f"Bad arguments: {problem}.")

        risk = self._risk(tool, args, tainted)
        record["risk"] = risk.value
        if risk is Risk.BLOCKED:
            self._log(record, "refused", "blocked")
            return Outcome("refused", "Refused: this action is blocked for safety.")
        ask = self.ask_first or (tainted and tool.outward)
        if risk is Risk.RISKY and ask and not await self._ask(tool, args, confirm):
            self._log(record, "refused", "no confirmation")
            return Outcome("refused", "Not done: the owner did not say yes.")

        if not self._log(record, "started"):
            return Outcome("failed", "Not done: the action log could not be written.")
        if tool.asks:  # added after the checks, so the model can never supply it

            async def approve(summary: str, detail: str) -> bool:
                return await confirm(_visible(redact(summary)), _visible(redact(detail)))

            args["confirm"] = approve
        if inspect.iscoroutinefunction(tool.run):
            result = await tool.run(**args)
        else:
            result = await asyncio.to_thread(tool.run, **args)
            if inspect.isawaitable(result):
                result = await result
        self._log(record, "done")
        output = redact(str(result))
        if len(output) > MAX_OUTPUT:
            output = output[:MAX_OUTPUT] + "\n... (truncated)"
        return Outcome("done", output)

    @staticmethod
    def _risk(tool: Tool, args: dict, tainted: bool) -> Risk:
        try:
            risk = tool.risk(copy.deepcopy(args))
            if risk is Risk.SAFE and tainted and tool.read_only(copy.deepcopy(args)) is not True:
                return Risk.RISKY
        except Exception:
            return Risk.BLOCKED
        return risk if isinstance(risk, Risk) else Risk.BLOCKED

    @staticmethod
    async def _ask(tool: Tool, args: dict, confirm: Confirm) -> bool:
        try:
            summary = tool.summary(copy.deepcopy(args))
        except Exception:
            summary = f"Run {tool.name}"
        # later lines of a value are indented, so they cannot pose as another argument
        lines = (f"{key}: {value}".replace("\n", "\n    ") for key, value in args.items())
        detail = "\n".join(lines) or tool.name
        try:
            return await confirm(_visible(redact(summary)), _visible(redact(detail))) is True
        except Exception:
            return False
