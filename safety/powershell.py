"""Sort a PowerShell command into safe, risky or blocked, failing closed.

SAFE is a short allowlist: one read-only command, optionally piped into read-only filters,
written with a tiny set of characters. BLOCKED catches destructive and secret-reading
commands. Everything else is RISKY, so the owner sees the exact text before it runs.
"""

import posixpath
import re
import sys

from safety.paths import delete_risk, is_secret_path
from tools.registry import Risk

MAX_SAFE_LENGTH = 2000

# --- text normalisation ----------------------------------------------------------------------

# PowerShell treats these look-alike dashes and quotes like the plain ones.
_LOOKALIKES = str.maketrans(
    {
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
    }
)


def _unescape(command: str) -> str:
    text = command.translate(_LOOKALIKES).replace("`\r\n", "").replace("`", "")
    return re.sub(r"[\"']\s*\+\s*[\"']", "", text)  # 'Get-' + 'Content'


def _plain(command: str) -> str:
    return _unescape(command).replace('"', "").replace("'", "").replace("^", "").lower()


# --- always refused --------------------------------------------------------------------------

_DESTRUCTIVE = re.compile(
    # disks
    r"(?<![-\w])format(\.com|\.exe)?\s+([a-z]:|/)"
    r"|\b(format-volume|clear-disk|initialize-disk|remove-partition|reset-physicaldisk"
    r"|remove-virtualdisk|remove-storagepool|diskpart)\b"
    r"|\bclean\s+all\b|\bcipher(\.exe)?\s+/w|physicaldrive"
    # boot and backups
    r"|\b(bcdedit|bootrec|bcdboot|bootsect|reagentc|disable-computerrestore)\b"
    r"|\bvssadmin(\.exe)?\s+(delete|resize)|shadowcopy|\bwbadmin(\.exe)?\s+delete"
    # Defender, firewall, UAC
    r"|(set|add|remove)-mppreference|disablerealtimemonitoring|disableantispyware"
    r"|disableantivirus|tamperprotection|enablelua|consentpromptbehavior|promptonsecuredesktop"
    r"|disable-netfirewall|set-netfirewallprofile\b.*-enabled?\W+(false|0)"
    r"|\bnetsh\b.*firewall.*\b(off|disable|reset|delete)\b"
    r"|\b(stop-service|set-service|remove-service|stop-process|taskkill|sc(\.exe)?|net)\b"
    r".*\b(windefend|mpssvc|wscsvc|wdnissvc|sense|securityhealthservice|msmpeng)\b"
    # hidden or generated code
    r"|frombase64|-encodedcommand|-encodedarguments|\b(iex|invoke-expression)\b"
    r"|\[scriptblock\]|\$executioncontext|assembly\]::load"
    r"|(^|[;|&{(\n])\s*[&.]\s*[($\[{]"
    r"|\bmshta\b.*https?:|\b(regsvr32|msiexec|rundll32)\b.*https?:"
    # whole-folder deletion through .NET or mirroring
    r"|::delete\(|\.delete\(|\brobocopy\b.*\s/(mir|purge|move)\b",
    re.S,
)
_ENCODED_FLAG = re.compile(r"(?<![\w])[-/]e(c|n\w*)?(?![\w-])")
_DOWNLOAD = re.compile(
    r"\b(iwr|irm|curl|wget|invoke-webrequest|invoke-restmethod|start-bitstransfer|bitsadmin)\b"
    r"|downloadstring|downloadfile|downloaddata|net\.webclient|net\.http|winhttp|msxml2"
    r"|\bcertutil\b.*urlcache"
)
_EXECUTE = re.compile(
    r"(?<![-\w.])(start-process|saps|start|invoke-item|ii|invoke-command|icm|add-type"
    r"|msiexec|rundll32|regsvr32|mshta|cscript|wscript)(?![-\w])"
    r"|(^|[;|&\n])\s*[&.]\s|\.(exe|bat|cmd|ps1|vbs|msi|scr|hta)(?![\w/.])"
)
_SECRET_TEXT = re.compile(
    r"\.env(?![a-z0-9_])|(?<![$\w{])env:|getenvironmentvariable"
    r"|\$\{?env:\w*(key|token|secret|passw|credential)"
    r"|\bid_(rsa|dsa|ecdsa|ed25519)|login data|logins\.json|key[34]\.db|\.git-credentials"
    r"|google_(token|client)|client_secret"
    r"|\b(cmdkey|vaultcmd|mimikatz|sekurlsa|lsass)\b|passwordvault|minidump|key=clear"
    r"|export-pfxcertificate|\breg(\.exe)?\s+(save|export)\s+hk(lm|ey_local_machine)"
    r"\\(sam|security|system)"
)
_PROPERTY = re.compile(r"^\$[\w:]+(\.\w+)+$")  # $_.Key is a property, not a key file


def _mentions_secret(plain: str) -> bool:
    if _SECRET_TEXT.search(plain):
        return True
    if is_secret_path(plain.replace("\n", " ") + "/x"):  # a secret folder anywhere in the text
        return True
    for token in re.split(r"[\s,;|&(){}<>=]+", plain):
        if token and not _PROPERTY.match(token):
            if any(is_secret_path(part) for part in (token, *token.split(":")) if part):
                return True
    return False


# --- deleting --------------------------------------------------------------------------------

_DELETE = re.compile(r"(?<![-\w.$])(remove-item|ri|rm|rmdir|rd|del|erase)(?![-\w])")
_RECURSE = re.compile(r"((?<![\w])(-r(e(c(u(r(se?)?)?)?)?)?|-rf|-fr)|/s)(?![\w])")
_SYSTEM_TOP = {"windows", "program files", "program files (x86)", "programdata", "$recycle.bin"}
_STATEMENT_BREAK = re.compile(r"[;|&\r\n{}()]")
_ARGUMENT = re.compile(r"\"([^\"]*)\"|'([^']*)'|([^\s,]+)")


def _protected(path: str) -> bool:
    """True unless the text is a literal full path well inside an ordinary folder."""
    text = path.replace("\\", "/").lower()
    if not re.match(r"[a-z]:/", text) or re.search(r"[*?$%~\[\]]", text):
        return True
    parts = [p.rstrip(". ") for p in posixpath.normpath(text[2:]).split("/") if p.rstrip(". ")]
    if len(parts) < 2 or parts[0] in _SYSTEM_TOP:
        return True
    if parts[0] == "users":
        inside = parts[2:]  # below C:\Users\<name>
        if not inside:
            return True
        if inside[0] == "appdata":
            return len(inside) <= 2
        if inside[0] == "onedrive":
            return len(inside) <= 2
        return len(inside) <= 1
    return False


def _in_system_folder(token: str) -> bool:
    return bool(
        re.match(
            r"([a-z]:/(windows|program files|programdata)"
            r"|\$env:(systemroot|windir|programfiles|programdata))",
            token,
        )
    )


def _bad_delete(command: str, plain: str) -> bool:
    if not _DELETE.search(plain):
        return False
    if _RECURSE.search(plain):
        text = _unescape(command).strip()
        if _STATEMENT_BREAK.search(text):
            return True
        words = [a or b or c for a, b, c in _ARGUMENT.findall(text)]
        if not words or not _DELETE.fullmatch(words[0].lower()):
            return True  # wrapped in cmd /c or similar
        if any(re.match(r"-\w+:(?!\$(true|false)$)", w, re.I) for w in words):
            return True  # -Path:x would hide a target from the check below
        targets = [w for w in words[1:] if not re.match(r"-|/[a-zA-Z]$", w)]
        if not targets or any(_protected(t) for t in targets):
            return True
        # Links and short names can hide a protected folder; ask Windows about the real one.
        return sys.platform == "win32" and any(delete_risk(t) is Risk.BLOCKED for t in targets)
    spaced = plain.replace("\\", "/").replace("program files", "program_files")
    for token in re.split(r"[\s,;|&(){}]+", spaced):
        token = token.replace("program_files", "program files")
        if _in_system_folder(token):
            return True
        looks_like_root = re.fullmatch(
            r"([a-z]:|~|\$home|\$env:userprofile|[a-z]:/users(/[^/]+)?)(/[^/]*)?/?", token
        )
        if looks_like_root and ("*" in token or token.rstrip("/").endswith((":", "~"))):
            return True
    return False


_OWN_FILES = re.compile(r"(jarvis/(safety|tools|router|brain|logs)\b|\blogs/actions\.log)")
_CHANGES = re.compile(
    r">|(?<![-\w.$])(set-content|add-content|clear-content|out-file|new-item|remove-item|ri|rm|del"
    r"|erase|rmdir|rd|move-item|move|mv|copy-item|copy|cp|rename-item|ren|set-item|sc)(?![-\w])"
)


def _tampers_with_jarvis(plain: str) -> bool:
    """The safety layer, the tools and the action log must not be edited from the shell."""
    slashed = plain.replace("\\", "/")
    return bool(_OWN_FILES.search(slashed) and _CHANGES.search(slashed))


def is_destructive(text: str) -> bool:
    """Commands that are refused outright, also when they would only be typed into a window."""
    plain = _plain(text)
    if _DESTRUCTIVE.search(plain) or _mentions_secret(plain) or _bad_delete(text, plain):
        return True
    if _tampers_with_jarvis(plain):
        return True
    if re.search(r"\b(powershell|pwsh)\b", plain) and _ENCODED_FLAG.search(plain):
        return True
    runnable = re.sub(r"\b(curl|wget|certutil|bitsadmin|powershell|pwsh)\.exe\b", r"\1", plain)
    return bool(_DOWNLOAD.search(runnable) and _EXECUTE.search(runnable))


# --- reading files from the shell ------------------------------------------------------------

_READER = re.compile(
    r"(?<![-\w.$])(get-content|gc|cat|type|select-string|sls|findstr|more|format-hex|fhx"
    r"|import-csv|ipcsv|import-clixml|import-powershelldatafile|copy-item|copy|cp|cpi|xcopy"
    r"|robocopy|move-item|move|mv|mi|rename-item|ren|rni|compress-archive|certutil"
    r"|fc|comp|find|tar|makecab|esentutl|expand|select-xml)(?![-\w])"
    r"|readall\w*|readlines|::open\w*|streamreader|filestream|opentext|openread|copyto"
    r"|-infile|uploadfile|upload-file|\bcurl(\.exe)?\b.*(\s-[tfd]\s|=@|\s@)"
)


def _unclear_read(command: str) -> bool:
    """A command that reads or copies files must name them literally, so secrets can't slip in."""
    plain = _plain(command)
    if not _READER.search(plain):
        return False
    outside_quotes = re.sub(r"'[^']*'", "''", _unescape(command))
    return bool(
        re.search(r"[$({\[;|&\r\n@]", outside_quotes)
        or re.search(r"[*?\[]|~\d", plain)  # wildcards and short (8.3) names
        or _RECURSE.search(plain)
    )


# --- the read-only allowlist -----------------------------------------------------------------

_TOKEN = re.compile(
    r"""\ *(?:(?P<pipe>\|)
        |(?:(?P<single>'[^']*')|(?P<double>"[^"$`]*")|(?P<word>[A-Za-z0-9_.:\\/*?=,+~\-]+))
         (?=\ |\||$))""",
    re.X,
)
_PATH_COMMANDS = {"get-childitem", "gci", "dir", "ls", "test-path"}
_SOURCES = _PATH_COMMANDS | {
    "get-process",
    "gps",
    "get-service",
    "gsv",
    "get-date",
    "get-computerinfo",
    "get-volume",
    "get-disk",
    "get-psdrive",
    "get-netipaddress",
    "get-netadapter",
    "get-uptime",
    "get-location",
}
# Native programs: only these exact arguments (others can change settings or reach other PCs).
_NATIVE = {
    "ipconfig": r"/all",
    "hostname": r"(?!)",
    "whoami": r"/(all|user|groups|priv)",
    "systeminfo": r"(?!)",
    "tasklist": r"/(v|svc)",
    "netstat": r"-[anoe]+",
    "getmac": r"(?!)",
}
_FILTERS = {
    "select-object",
    "select",
    "sort-object",
    "sort",
    "where-object",
    "where",
    "measure-object",
    "measure",
    "format-table",
    "ft",
    "format-list",
    "fl",
    "out-string",
    "group-object",
    "group",
}
# Text searchers read files when given one, so they only get a pattern and no file objects.
_SEARCHERS = {
    "findstr": r"/[ivnrlxbe]",
    "select-string": r"-(pattern|simplematch|casesensitive|notmatch|allmatches)",
    "sls": r"-(pattern|simplematch|casesensitive|notmatch|allmatches)",
}


def _segments(command: str) -> list[list[str]] | None:
    if len(command) > MAX_SAFE_LENGTH or any(not " " <= c <= "~" for c in command):
        return None
    segments: list[list[str]] = [[]]
    position, end = 0, len(command.rstrip(" "))
    while position < end:
        match = _TOKEN.match(command, position)
        if not match:
            return None
        position = match.end()
        if match["pipe"]:
            segments.append([])
        elif match["word"]:
            segments[-1].append(match["word"])
        else:
            if not segments[-1]:
                return None  # a quoted command name
            value = (match["single"] or match["double"])[1:-1]
            if '"' in value:
                return None  # PowerShell 5.1 hands it to programs unescaped: more arguments
            segments[-1].append(value)
    return segments if all(segments) else None


def _safe_arguments(name: str, arguments: list[str]) -> bool:
    for argument in arguments:
        if argument.startswith("-") and (":" in argument or argument.lower().startswith("-c")):
            return False  # -Param:value, -ComputerName, -CimSession
        flag = argument[1:].lower() if argument.startswith("-") else ""
        if name in _SOURCES - _PATH_COMMANDS and flag and "session".startswith(flag):
            return False  # -Session is an alias of -CimSession: another computer
        for part in argument.split(","):
            part = part.strip()
            if part.replace("/", "\\").startswith(("\\\\", "\\??")):
                return False  # network share, also in its device form
            if name in _PATH_COMMANDS and ":" in part and not re.fullmatch(r"[A-Za-z]:[^:]*", part):
                return False  # env:, HKLM:, Cert: and other non-file drives
    return True


def _is_read_only(command: str) -> bool:
    segments = _segments(command)
    if not segments:
        return False
    source = segments[0][0].lower()
    for index, (first, *arguments) in enumerate(segments):
        name = first.lower()
        if index == 0:
            if name in _NATIVE:
                if not all(re.fullmatch(_NATIVE[name], a.lower()) for a in arguments):
                    return False
            elif name not in _SOURCES or not _safe_arguments(name, arguments):
                return False
        elif name in _SEARCHERS:
            # findstr takes options with a dash too (-f:, -g: read files)
            flags = [a for a in arguments if a.startswith(("/", "-") if name == "findstr" else "-")]
            if source in _PATH_COMMANDS or len(arguments) - len(flags) != 1:
                return False
            if not all(re.fullmatch(_SEARCHERS[name], f.lower()) for f in flags):
                return False
        elif name not in _FILTERS or not _safe_arguments(name, arguments):
            return False
    return True


def classify_powershell(command: str) -> Risk:
    if not isinstance(command, str):
        return Risk.BLOCKED
    if is_destructive(command):
        return Risk.BLOCKED
    if _is_read_only(command):
        return Risk.SAFE
    return Risk.BLOCKED if _unclear_read(command) else Risk.RISKY
