"""Link this server to a Claude subscription, the way `claude auth login` does.

The login keeps its own Claude Code config folder (CONFIG_DIR), so it never touches the login of
whoever runs the server. Connecting runs `claude auth login --claudeai`, which prints an
authorization URL and then waits for the code Anthropic shows after sign-in. The UI opens the URL
and sends the pasted code back here, and this module writes it to the CLI's stdin.

Production (many users): set ANTHROPIC_API_KEY instead and skip the login; `claude -p` then
bills the API key. A personal Claude subscription is meant for one person's own use.
"""

import contextlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from plagiarism.config import get_settings

_settings = get_settings()
_BACKEND = Path(__file__).resolve().parents[2]   # backend/

CLAUDE_BIN = _settings.CLAUDE_BIN
CONFIG_DIR = (_BACKEND / _settings.CLAUDE_CONFIG_DIR).resolve()

# The CLI prints the URL as a terminal hyperlink (ESC ] 8 ;; URL BEL ...): stop at BEL and ESC,
# or the match swallows escape bytes and the OAuth state check fails.
AUTH_URL = re.compile(
    r"https?://(?:[\w.-]+\.)?(?:anthropic|claude)\.(?:ai|com)/[^\s<>\"'`\x07\x1b]+", re.I
)
URL_TIMEOUT_SECONDS = 20
CODE_TIMEOUT_SECONDS = 10 * 60
PROBE_TIMEOUT_SECONDS = 15
PROBE_CACHE_SECONDS = 5
MARKER = ".app-connected"


class LoginError(Exception):
    """The login could not start or take the code; the message is safe to show."""


@dataclass
class _Login:
    proc: subprocess.Popen[bytes]
    auth_url: str | None = None
    code_sent: bool = False
    output: list[str] = field(default_factory=list)
    url_seen: threading.Event = field(default_factory=threading.Event)


_lock = threading.Lock()
_login: _Login | None = None
_last_error: str | None = None
_probe_cache: dict[str, tuple[float, dict[str, Any]]] = {}


def kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Stop a process and its children (on Windows `claude` is a shim that starts node)."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                       capture_output=True, check=False)
    else:
        proc.kill()


# ---- finding the CLI ------------------------------------------------------------------------

def find_claude() -> str | None:
    """The CLI on PATH, at CLAUDE_BIN, or at the usual npm / native-installer locations."""
    if found := shutil.which(CLAUDE_BIN):
        return found
    home, appdata = Path.home(), os.environ.get("APPDATA", "")
    for c in (Path(CLAUDE_BIN), Path(appdata) / "npm" / "claude.cmd", home / ".local" / "bin" / "claude"):
        if c.is_file():
            return str(c.resolve())
    return None


def claude_bin() -> str:
    """Prefer the real executable over the npm `.cmd` shim: cmd.exe mangles JSON arguments."""
    found = find_claude() or CLAUDE_BIN
    if found.lower().endswith(".cmd"):
        exe = Path(found).parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if exe.is_file():
            return str(exe)
    return found


# ---- environments --------------------------------------------------------------------------

def is_linked() -> bool:
    return (CONFIG_DIR / MARKER).is_file()


def subscription_env() -> dict[str, str]:
    """Login, logout and probes: always the app's folder, never an API key."""
    env = os.environ.copy()
    env.pop("ANTHROPIC_API_KEY", None)
    env["CLAUDE_CONFIG_DIR"] = str(CONFIG_DIR)
    return env


def claude_env() -> dict[str, str]:
    """Environment for every `claude -p` call. Linked: the app's subscription, API key removed.
    Not linked: the machine's own Claude login, or ANTHROPIC_API_KEY if set."""
    # Sankalan: never pass on Claude credentials or session variables the server process inherited
    # (e.g. from the app that launched it) — the CLI uses only its own login.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE_CODE_", "CLAUDECODE"))}
    if is_linked():
        env["CLAUDE_CONFIG_DIR"] = str(CONFIG_DIR)
    return env


# ---- status --------------------------------------------------------------------------------

def _probe(env: dict[str, str], key: str) -> dict[str, Any]:
    """`claude auth status`: a free check that the stored login works (no model call)."""
    cached = _probe_cache.get(key)
    if cached and time.monotonic() - cached[0] < PROBE_CACHE_SECONDS:
        return cached[1]
    result: dict[str, Any] = {"ok": False, "detail": None, "error": None}
    try:
        done = subprocess.run([claude_bin(), "auth", "status"], env=env, capture_output=True,
                              text=True, timeout=PROBE_TIMEOUT_SECONDS, check=False)
        try:
            info = json.loads(done.stdout)
        except ValueError:
            info = {}
        if done.returncode == 0 and info.get("loggedIn") is True:
            who = [info.get("email"), info.get("orgName"), info.get("subscriptionType")]
            result.update(ok=True, detail=" · ".join(str(w) for w in who if w) or "signed in")
        else:
            result["error"] = (done.stdout + done.stderr).strip()[-300:] or f"exit {done.returncode}"
    except (OSError, subprocess.TimeoutExpired) as exc:
        result["error"] = f"{exc.__class__.__name__}: {exc}"
    _probe_cache[key] = (time.monotonic(), result)
    return result


def status() -> dict[str, Any]:
    """not_installed / connecting / connected (source "app", "machine" or
    "api_key") / expired / disconnected."""
    with _lock:
        live = _login is not None and _login.proc.poll() is None
        url = _login.auth_url if _login is not None and live else None
        error = _last_error
    base: dict[str, Any] = {"status": "disconnected", "source": None, "detail": None,
                            "auth_url": None, "last_error": error}
    if live:
        return {**base, "status": "connecting", "auth_url": url}
    if find_claude() is None:
        return {**base, "status": "not_installed",
                "last_error": "Install Claude Code: npm install -g @anthropic-ai/claude-code"}
    if is_linked():
        probe = _probe(subscription_env(), "app")
        if probe["ok"]:
            return {**base, "status": "connected", "source": "app", "detail": probe["detail"],
                    "last_error": None}
        return {**base, "status": "expired", "last_error": probe["error"] or error}
    if os.environ.get("ANTHROPIC_API_KEY"):
        return {**base, "status": "connected", "source": "api_key", "detail": "Anthropic API key",
                "last_error": None}
    machine = _probe(claude_env(), "machine")
    if machine["ok"]:
        return {**base, "status": "connected", "source": "machine", "detail": machine["detail"],
                "last_error": None}
    return base


# ---- login ---------------------------------------------------------------------------------

def _read_output(login: _Login) -> None:
    assert login.proc.stdout is not None
    for raw in login.proc.stdout:
        line = raw.decode("utf-8", "replace").strip()
        login.output = [*login.output, line][-10:]
        if login.auth_url is None and (m := AUTH_URL.search(line)):
            login.auth_url = m.group(0)
            login.url_seen.set()


def _watch(login: _Login) -> None:
    """Wait for the CLI to finish; on success mark the folder linked."""
    global _last_error
    timer = threading.Timer(CODE_TIMEOUT_SECONDS,
                            lambda: None if login.code_sent else kill_tree(login.proc))
    timer.start()
    code = login.proc.wait()
    timer.cancel()
    with _lock:
        if _login is not login:
            return
        if code == 0:
            (CONFIG_DIR / MARKER).write_text("linked\n", "utf-8")
            _probe_cache.clear()
            _last_error = None
        else:
            tail = " | ".join(login.output)[-300:]
            _last_error = f"claude auth login exited {code}: {tail}" if tail else f"login exited {code}"


def start_login() -> str:
    """Start `claude auth login --claudeai`; return the authorization URL to open."""
    global _login, _last_error
    with _lock:
        if _login is not None and _login.proc.poll() is None and _login.auth_url:
            return _login.auth_url
        if _login is not None:
            kill_tree(_login.proc)
        _last_error = None
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    (CONFIG_DIR / MARKER).unlink(missing_ok=True)
    try:
        proc = subprocess.Popen([claude_bin(), "auth", "login", "--claudeai"], env=subscription_env(),
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
    except OSError as exc:
        raise LoginError(f"could not start {CLAUDE_BIN!r}: {exc}. Is Claude Code installed?") from exc
    login = _Login(proc)
    with _lock:
        _login = login
    threading.Thread(target=_read_output, args=(login,), daemon=True).start()
    threading.Thread(target=_watch, args=(login,), daemon=True).start()
    deadline = time.monotonic() + URL_TIMEOUT_SECONDS
    while not login.url_seen.wait(0.2):
        if proc.poll() is not None or time.monotonic() > deadline:
            break
    if login.auth_url is None:
        kill_tree(proc)
        tail = " | ".join(login.output)[-300:]
        with _lock:
            _last_error = f"the login did not print an authorization URL. {tail}".strip()
        raise LoginError(_last_error)
    return login.auth_url


def submit_code(code: str) -> None:
    """Give the CLI the code Anthropic showed after sign-in; it then finishes the login."""
    code = code.strip()
    if not code:
        raise LoginError("paste the code Anthropic showed you")
    with _lock:
        login = _login
        if login is None or login.proc.poll() is not None:
            raise LoginError("no login is waiting for a code; click Connect to start one")
        if login.code_sent:
            raise LoginError("a code was already sent for this login")
        login.code_sent = True
    assert login.proc.stdin is not None
    try:
        login.proc.stdin.write(code.encode("utf-8") + b"\n")
        login.proc.stdin.close()
    except OSError as exc:
        raise LoginError(f"could not send the code: {exc}") from exc


def disconnect() -> None:
    """Stop any login in progress, log the app's login out and delete its folder."""
    global _login, _last_error
    with _lock:
        if _login is not None:
            kill_tree(_login.proc)
        _login = None
        _last_error = None
    if CONFIG_DIR.is_dir():
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run([claude_bin(), "auth", "logout"], env=subscription_env(),
                           capture_output=True, timeout=10, check=False)
        shutil.rmtree(CONFIG_DIR, ignore_errors=True)
    _probe_cache.clear()
