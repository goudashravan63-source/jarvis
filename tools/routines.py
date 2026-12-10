"""Routines: one sentence that opens several things. The owner edits data/routines.yaml."""

import yaml

from safety.redact import ROOT
from tools import apps, briefing, web
from tools.registry import Risk, Tool, schema

PATH = ROOT / "data" / "routines.yaml"
DEFAULT = """# Say the name to run it. open: app names, websites or https addresses.
# briefing: true also tells you the day's weather and plans.
start my work:
  open: [Visual Studio Code, GitHub, Gmail]
  briefing: true
time pass:
  open: [YouTube]
"""


def _load() -> dict:
    if not PATH.exists():
        PATH.parent.mkdir(parents=True, exist_ok=True)
        PATH.write_text(DEFAULT, "utf-8")
    found = yaml.safe_load(PATH.read_text("utf-8-sig"))
    return found if isinstance(found, dict) else {}


def run_routine(name: str) -> str:
    routines = {str(k).casefold(): v for k, v in _load().items()}
    steps = routines.get(name.strip().casefold())
    if not isinstance(steps, dict):
        raise LookupError(f"No routine {name!r}. There are: {', '.join(routines) or 'none'}.")
    said = []
    for item in steps.get("open") or []:
        try:
            is_address = str(item).startswith(("http://", "https://"))
            said.append(web.open_url(str(item)) if is_address else apps.open_app(str(item)))
        except (LookupError, OSError, PermissionError) as exc:
            said.append(f"Could not open {item}: {exc}")
    if steps.get("briefing"):
        said.append(briefing.briefing())
    return "\n".join(said) or "That routine is empty."


TOOLS = [
    Tool(
        name="run_routine",
        description="Run one of the user's routines, such as 'start my work'.",
        parameters=schema({"name": {"type": "string"}}, "name"),
        run=run_routine,
        risk=lambda a: Risk.SAFE,
        summary=lambda a: f"Run the routine {a.get('name', '')}",
        untrusted=True,
    )
]
