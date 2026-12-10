"""The laptop tools. Nothing here opens apps, touches real files or changes settings."""

import json
import sys
import time
from pathlib import Path

import pytest

from tools import apps, desktop, files, shell, system, web
from tools.registry import Risk, Tool, load_tools

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

EXPECTED = {
    "open_app",
    "close_app",
    "open_url",
    "find_files",
    "read_file",
    "write_file",
    "delete_file",
    "window",
    "system_info",
    "media",
    "brightness",
    "screenshot",
    "clipboard",
    "keyboard",
    "power",
    "run_powershell",
}


@pytest.fixture(scope="module")
def tools():
    return load_tools()


def test_all_tools_load_with_valid_schemas(tools):
    assert set(tools) >= EXPECTED
    for name, tool in tools.items():
        assert isinstance(tool, Tool) and tool.name == name and tool.description
        assert tool.parameters["type"] == "object"
        assert set(tool.parameters.get("required", [])) <= set(tool.parameters["properties"])


def test_schemas_are_tiny(tools):
    payload = [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.parameters,
            },
        }
        for t in tools.values()
    ]
    assert len(json.dumps(payload, separators=(",", ":"))) <= 7600  # about 1,900 tokens


def test_untrusted_tools_are_marked(tools):
    for name in ("read_file", "find_files", "run_powershell", "window", "clipboard"):
        assert tools[name].untrusted, name


@pytest.mark.parametrize(
    ("name", "args", "expected"),
    [
        ("open_app", {"name": "chrome"}, Risk.SAFE),
        ("close_app", {"name": "chrome"}, Risk.SAFE),
        ("open_url", {"target": "youtube.com"}, Risk.SAFE),
        ("open_url", {"target": "weather in Hyderabad"}, Risk.SAFE),
        ("open_url", {"target": "file:///C:/Windows/System32/calc.exe"}, Risk.BLOCKED),
        ("open_url", {"target": "javascript:alert(1)"}, Risk.BLOCKED),
        ("open_url", {"target": "ms-msdt:/id x"}, Risk.BLOCKED),
        ("open_url", {"target": "\\\\evil\\share\\a.exe"}, Risk.BLOCKED),
        ("open_url", {"target": "C:\\Windows\\System32\\calc.exe"}, Risk.BLOCKED),
        ("open_url", {"target": "https://user:pw@example.com"}, Risk.BLOCKED),
        ("window", {"action": "list"}, Risk.SAFE),
        ("system_info", {}, Risk.SAFE),
        ("media", {"action": "mute"}, Risk.SAFE),
        ("brightness", {"level": 50}, Risk.SAFE),
        ("screenshot", {}, Risk.SAFE),
        ("clipboard", {"action": "get"}, Risk.SAFE),
        ("keyboard", {"text": "hello"}, Risk.RISKY),
        ("keyboard", {"hotkey": "ctrl+s"}, Risk.RISKY),
        ("keyboard", {"text": "format c:"}, Risk.BLOCKED),
        ("keyboard", {}, Risk.BLOCKED),
        ("power", {"action": "lock"}, Risk.SAFE),
        ("power", {"action": "sleep"}, Risk.RISKY),
        ("run_powershell", {"command": "Get-Process"}, Risk.SAFE),
        ("run_powershell", {"command": "Stop-Process -Name x"}, Risk.RISKY),
        ("run_powershell", {"command": "format c:"}, Risk.BLOCKED),
    ],
)
def test_risk_of_each_call(tools, name, args, expected):
    assert tools[name].risk(args) is expected
    assert tools[name].summary(args)


def test_a_url_carrying_a_secret_is_blocked(tools, monkeypatch):
    monkeypatch.setenv("DEMO_API_KEY", "topsecretvalue99")
    risk = tools["open_url"].risk({"target": "https://x.example/?k=topsecretvalue99"})
    assert risk is Risk.BLOCKED


def test_only_reading_tools_are_read_only(tools):
    reading = {
        "find_files": {"query": "a"},
        "read_file": {"path": "a"},
        "system_info": {},
        "window": {"action": "list"},
        "clipboard": {"action": "get"},
    }
    for name, tool in tools.items():
        if name in EXPECTED:
            assert tool.read_only(reading.get(name, {})) is (name in reading), name
    assert not tools["window"].read_only({"action": "focus", "title": "x"})
    assert not tools["clipboard"].read_only({"action": "set", "text": "x"})


@windows_only
def test_file_tool_risks(tools, tmp_path):
    note = str(tmp_path / "a.txt")
    assert tools["read_file"].risk({"path": note}) is Risk.SAFE
    assert tools["read_file"].risk({"path": str(tmp_path / ".env")}) is Risk.BLOCKED
    assert tools["read_file"].risk({"path": "\\\\evil\\s\\a"}) is Risk.BLOCKED
    assert tools["write_file"].risk({"path": note, "content": "x"}) is Risk.RISKY
    assert tools["delete_file"].risk({"path": note}) is Risk.RISKY
    assert tools["find_files"].risk({"query": "a", "folder": "\\\\evil\\s"}) is Risk.BLOCKED
    home = Path.home()
    for folder in ("C:\\", "C:\\Users", str(home), str(home / "Documents"), "C:\\Windows"):
        assert tools["delete_file"].risk({"path": folder}) is Risk.BLOCKED, folder


# --- files ---------------------------------------------------------------------------------


@windows_only
def test_write_read_find(tmp_path):
    target = tmp_path / "sub" / "note.txt"
    assert "note.txt" in files.write_file(str(target), "hello ")
    files.write_file(str(target), "world", append=True)
    assert files.read_file(str(target)) == "hello world"
    assert str(target.resolve()) in files.find_files("note", str(tmp_path))
    assert str(target.resolve()) in files.find_files("*.txt", str(tmp_path))
    assert "No files" in files.find_files("zebra", str(tmp_path))


@windows_only
def test_long_and_binary_files(tmp_path):
    (tmp_path / "big.txt").write_text("a" * 20000, "utf-8")
    shown = files.read_file(str(tmp_path / "big.txt"))
    assert len(shown) < 5000 and "truncated" in shown
    (tmp_path / "b.bin").write_bytes(b"\x00\x01\x02")
    with pytest.raises(ValueError, match="binary"):
        files.read_file(str(tmp_path / "b.bin"))


@windows_only
def test_tools_refuse_secrets_even_without_the_guard(tmp_path):
    (tmp_path / ".env").write_text("K=1", "utf-8")
    with pytest.raises(PermissionError):
        files.read_file(str(tmp_path / ".env"))
    with pytest.raises(PermissionError):
        files.write_file(str(tmp_path / ".env"), "x")
    with pytest.raises(PermissionError):
        files.delete_file(str(tmp_path / ".env"))
    assert ".env" not in files.find_files("env", str(tmp_path))
    assert (tmp_path / ".env").read_text("utf-8") == "K=1"


def test_delete_goes_to_the_recycle_bin(tmp_path, monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows only")
    target = tmp_path / "old.txt"
    target.write_text("x", "utf-8")
    sent = []
    monkeypatch.setattr(files, "recycle", sent.append)
    assert "Recycle Bin" in files.delete_file(str(target))
    assert sent == [target.resolve()]
    with pytest.raises(FileNotFoundError):
        files.delete_file(str(tmp_path / "missing.txt"))


# --- apps ----------------------------------------------------------------------------------

INDEX = {
    "Google Chrome": "C:\\x\\Google Chrome.lnk",
    "Visual Studio Code": "C:\\x\\Visual Studio Code.lnk",
    "Calculator": "store:Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
    "WhatsApp": "store:5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App",
    "Word": "C:\\x\\Word.lnk",
}


@pytest.mark.parametrize(
    ("asked", "found"),
    [
        ("chrome", "Google Chrome"),
        ("Google Chrome", "Google Chrome"),
        ("vs code", "Visual Studio Code"),
        ("calculater", "Calculator"),
        ("whats app", "WhatsApp"),
        ("word", "Word"),
    ],
)
def test_fuzzy_app_matching(asked, found):
    assert apps.match_app(asked, INDEX) == found


@pytest.mark.parametrize("asked", ["", "photoshop", "a", "e"])
def test_unknown_apps_do_not_match(asked):
    assert apps.match_app(asked, INDEX) is None


def test_uninstallers_are_never_indexed(tmp_path):
    for name in ("Foo.lnk", "Uninstall Foo.lnk", "Foo Uninstaller.lnk", "readme.txt"):
        (tmp_path / name).write_text("", "utf-8")
    assert list(apps.scan_shortcuts([tmp_path])) == ["Foo"]


def test_open_app_launches_the_match_quickly(monkeypatch):
    launched = []
    monkeypatch.setattr(apps, "_shortcuts", lambda: dict(INDEX))
    monkeypatch.setattr(apps, "_store_apps", lambda wait: {})
    monkeypatch.setattr(apps, "launch", launched.append)
    started = time.perf_counter()
    assert apps.open_app("chrome") == "Opening Google Chrome."
    assert time.perf_counter() - started < 1
    assert launched == [INDEX["Google Chrome"]]
    with pytest.raises(LookupError):
        apps.open_app("photoshop")


def test_close_app_matches_windows_by_name_not_substring():
    windows = [
        desktop.Window(1, "Inbox - Mail - Google Chrome", "chrome.exe", 10),
        desktop.Window(2, "main.py - Visual Studio Code", "Code.exe", 11),
        desktop.Window(3, "Untitled - Notepad", "Notepad.exe", 12),
        desktop.Window(4, "Program Manager", "explorer.exe", 13),
    ]
    assert [w.handle for w in apps.windows_of("chrome", windows)] == [1]
    assert [w.handle for w in apps.windows_of("visual studio code", windows)] == [2]
    assert [w.handle for w in apps.windows_of("notepad", windows)] == [3]
    assert apps.windows_of("e", windows) == []
    assert apps.windows_of("explorer", windows) == []


# --- web, system, desktop, shell -----------------------------------------------------------


def test_open_url_builds_a_web_address(monkeypatch):
    opened = []
    monkeypatch.setattr(web, "browse", opened.append)
    web.open_url("youtube.com")
    web.open_url("https://example.com/a?b=1")
    web.open_url("weather in Hyderabad & more")
    assert opened == [
        "https://youtube.com",
        "https://example.com/a?b=1",
        "https://www.google.com/search?q=weather+in+Hyderabad+%26+more",
    ]
    with pytest.raises(PermissionError):
        web.open_url("file:///C:/x")


def test_system_info_reports_the_basics():
    text = system.system_info()
    assert "CPU" in text and "RAM" in text and "Disk" in text


def test_brightness_only_accepts_a_number_in_range(monkeypatch):
    scripts = []
    monkeypatch.setattr(system, "powershell", lambda script, timeout=10: scripts.append(script))
    system.brightness(250)
    assert "Brightness=100" in scripts[0]
    with pytest.raises(ValueError):
        system.brightness("50; calc")


@pytest.mark.parametrize(
    ("combo", "keys"),
    [("ctrl+s", [0x11, 0x53]), ("Win + D", [0x5B, 0x44]), ("alt+f4", [0x12, 0x73])],
)
def test_hotkeys_are_parsed(combo, keys):
    assert desktop.parse_hotkey(combo) == keys


@pytest.mark.parametrize("combo", ["", "ctrl+", "ctrl+banana"])
def test_unknown_hotkeys_are_rejected(combo):
    with pytest.raises(ValueError):
        desktop.parse_hotkey(combo)


def test_powershell_gets_no_secrets_in_its_environment(monkeypatch):
    for name in ("GROQ_API_KEY", "MY_TOKEN", "DB_PASSWORD", "CLIENT_SECRET"):
        monkeypatch.setenv(name, "value-to-hide")
    env = shell.clean_env()
    assert "value-to-hide" not in env.values()
    assert any(name.upper() == "PATH" for name in env)


@windows_only
def test_powershell_runs_a_read_only_command_exactly():
    assert shell.run_powershell("Get-Date -Format 'yyyy'").strip().isdigit()


@windows_only
def test_powershell_reports_failure():
    with pytest.raises(RuntimeError):
        shell.run_powershell("Get-Process no-such-process-zz")


@windows_only
def test_run_powershell_refuses_blocked_commands_even_without_the_guard():
    with pytest.raises(PermissionError):
        shell.run_powershell("format c:")


def test_png_encoding_of_pixels():
    data = desktop.encode_png(2, 1, bytes([0, 0, 255, 0, 255, 0, 0, 0]))  # BGRX
    assert data.startswith(b"\x89PNG\r\n\x1a\n") and data.endswith(b"IEND\xaeB`\x82")


@pytest.mark.parametrize(
    ("asked", "url"),
    [
        ("LinkedIn", "https://www.linkedin.com"),
        ("linked in", "https://www.linkedin.com"),
        ("Instagram", "https://www.instagram.com"),
        ("amazon", "https://www.amazon.in"),
    ],
)
def test_open_app_opens_a_known_website_when_no_app_is_installed(monkeypatch, asked, url):
    opened = []
    monkeypatch.setattr(apps, "_shortcuts", lambda: dict(INDEX))
    monkeypatch.setattr(apps, "_store_apps", lambda wait: {})
    monkeypatch.setattr(apps, "launch", lambda target: pytest.fail("no app to launch"))
    monkeypatch.setattr(web, "browse", opened.append)
    assert apps.open_app(asked) == f"Opening {asked} in the browser."
    assert opened == [url]


def test_an_installed_app_wins_over_the_website(monkeypatch):
    launched = []
    monkeypatch.setattr(apps, "_shortcuts", lambda: {"LinkedIn": "linkedin.lnk"})
    monkeypatch.setattr(apps, "_store_apps", lambda wait: {})
    monkeypatch.setattr(apps, "launch", launched.append)
    monkeypatch.setattr(web, "browse", lambda url: pytest.fail("the app should open"))
    assert apps.open_app("LinkedIn") == "Opening LinkedIn."
    assert launched == ["linkedin.lnk"]
