"""What a tool is, and how the tools in this folder are found."""

import importlib
import logging
import pkgutil
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class Risk(StrEnum):
    SAFE = "safe"
    RISKY = "risky"
    BLOCKED = "blocked"


def _changes_things(args: dict) -> bool:
    return False


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict  # JSON schema, type=object
    run: Callable[..., str] | Callable[..., Awaitable[str]]
    risk: Callable[[dict], Risk]
    summary: Callable[[dict], str]  # plain English, shown when asking for "yes"
    untrusted: bool = False  # output may hold text written by other people
    # True only if the call can neither change anything nor send data out. The guard asks first
    # for everything else once untrusted text has been read, so the default is the careful one.
    read_only: Callable[[dict], bool] = _changes_things
    # sends, changes or remembers something: asks after untrusted text even with confirmations off
    outward: bool = False
    # run() also takes `confirm`, to ask the owner about a step in the middle of its work
    asks: bool = False


def schema(properties: dict, *required: str) -> dict:
    return {"type": "object", "properties": properties, "required": list(required)}


def load_tools() -> dict[str, Tool]:
    """Import every module in tools/ and collect its TOOLS. A broken module is skipped."""
    found: dict[str, Tool] = {}
    for info in pkgutil.iter_modules([str(Path(__file__).parent)]):
        if info.name.startswith("_") or info.name == "registry":
            continue
        try:
            module = importlib.import_module(f"{__package__}.{info.name}")
        except Exception:
            logging.getLogger(__name__).exception("Could not load tools/%s", info.name)
            continue
        for tool in getattr(module, "TOOLS", []):
            if tool.name in found:
                logging.getLogger(__name__).error("Duplicate tool %s ignored", tool.name)
                continue
            found[tool.name] = tool
    return found
