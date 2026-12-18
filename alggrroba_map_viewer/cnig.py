"""Private browser sessions for the local viewer. Only CNIG sees the login form."""
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading

from archive import preparation_lock, PreparationBusy, profile_directory

SCRIPT = Path(__file__).with_name("cnig_download.mjs").resolve()
# Outside the map collection, including when a user relocates or shares an archive.
PRIVATE = profile_directory().with_name("CNIG")
GUARD = threading.Lock()
_login = None
_error = ""


class SignInRequired(ValueError):
    pass


class TransferFailed(ValueError):
    pass


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _protect(value, *, decrypt=False):
    """Use current-user Windows DPAPI, never the machine-wide key or a plaintext fallback."""
    buf = ctypes.create_string_buffer(value)
    source = _Blob(len(value), ctypes.addressof(buf))
    result = _Blob()
    crypt = ctypes.windll.crypt32
    operation = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ValueError("Windows could not unlock the CNIG session. Reconnect under your Windows account.")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


def _read():
    try:
        payload = (PRIVATE/"session.bin").read_bytes()
    except FileNotFoundError:
        return None
    try:
        return json.loads(_protect(payload, decrypt=True))
    except (ValueError, UnicodeError) as exc:
        raise SignInRequired("Cannot read the saved CNIG session. Connect again.") from exc


def _save(state):
    encrypted = _protect(json.dumps(state).encode())
    tmp = PRIVATE/"session.tmp"
    try:
        tmp.write_bytes(encrypted)
        tmp.replace(PRIVATE/"session.bin")
    finally:
        tmp.unlink(missing_ok=True)


def _problem():
    if os.name != "nt":
        return "Automatic CNIG downloads require Windows. Manual survey files still work."
    if not shutil.which("node") or not (SCRIPT.parent/"node_modules/playwright/package.json").is_file():
        return "Install Node.js and run npm ci in the viewer folder to enable CNIG downloads."
    if not SCRIPT.is_file():
        return "The CNIG connector is missing. Update the viewer and restart it."
    return ""


def _run(action, cancel, **fields):
    """Session data travels only over private pipes. Never report raw browser output."""
    if reason := _problem():
        raise ValueError(reason)
    request = dict(action=action, cancel=str(cancel), **fields)
    try:
        proc = subprocess.run([shutil.which("node"), str(SCRIPT)], cwd=SCRIPT.parent,
            input=json.dumps(request).encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=(11 if action == "connect" else 19)*60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise TransferFailed("CNIG timed out. Check your connection and try again.") from None
    try:
        reply = json.loads(proc.stdout.splitlines()[-1])
        if not isinstance(reply, dict):
            raise ValueError()
    except (IndexError, ValueError):
        raise ValueError("The CNIG browser stopped. Check Edge or Chrome and the viewer installation.") from None
    if reply.get("type") == "ok" and proc.returncode == 0:
        return reply
    code = reply.get("code")
    if code == "cancelled" or cancel.exists():
        raise ValueError("CNIG operation cancelled.")
    # Keep the connector's safe step, reason and recovery action together.
    # Never include raw browser output or the session in a job.
    message = str(reply.get("message") or "")[:320]
    if code == "auth":
        raise SignInRequired(message or "CNIG requires sign-in. Connect your account and retry.")
    if not message:
        message = "CNIG returned no error details. Check the catalogue and retry."
    raise (TransferFailed if code == "failed" else ValueError)(message)


def _connect(ready, errors):
    global _error
    try:
        with preparation_lock(PRIVATE/"browser"):
            cancel = PRIVATE/"cancel"
            cancel.unlink(missing_ok=True)
            ready.set()
            result = _run("connect", cancel, session=None)
            if not cancel.exists():
                if not result.get("session") or result["session"].get("guest"):
                    raise ValueError("CNIG did not confirm sign-in. Connect again.")
                _save(result["session"])
    except (OSError, ValueError, PreparationBusy) as exc:
        if not ready.is_set():
            errors.append(exc)
        elif not (PRIVATE/"cancel").exists():
            _error = str(exc)[:240]
    finally:
        ready.set()


def request(action):
    global _login, _error
    with GUARD:
        running = bool(_login and _login.is_alive())
        reason = _problem()
        if action == "cnig-connect" and not running:
            if reason:
                raise ValueError(reason)
            PRIVATE.mkdir(parents=True, exist_ok=True)
            ready, errors = threading.Event(), []
            _error = ""
            _login = threading.Thread(target=_connect, args=(ready, errors), daemon=True, name="CNIG login")
            _login.start()
            ready.wait()
            if errors:
                raise errors[0]
        elif action == "cnig-cancel" and running:
            (PRIVATE/"cancel").touch()
        elif action == "cnig-disconnect":
            if running:
                raise PreparationBusy("Cancel CNIG sign-in first.")
            if PRIVATE.is_dir():
                with preparation_lock(PRIVATE/"browser"):
                    (PRIVATE/"session.bin").unlink(missing_ok=True)
            _error = ""
        elif action not in ("cnig-status", "cnig-cancel", "cnig-connect"):
            raise ValueError("Unknown CNIG action.")
        error = _error
        try:
            session = _read() if os.name == "nt" else None
        except SignInRequired as exc:
            session, error = {"expired": True}, str(exc)
        expired = bool(session and session.get("expired"))
        connected = bool(session and not session.get("guest") and not expired)
        running = bool(_login and _login.is_alive())
        state = "connecting" if running else "failed" if error else "idle"
        return dict(state=state, connected=connected, expired=expired, available=not reason, reason=reason,
                    error=error if not running else "")


def download(name, destination, cancel):
    """Fetch one server-selected filename in a short-lived, isolated browser."""
    PRIVATE.mkdir(parents=True, exist_ok=True)
    with preparation_lock(PRIVATE/"browser"):
        session = _read()
        if session and session.get("expired"):
            raise SignInRequired("CNIG requires sign-in. Reconnect to resume.")
        try:
            result = _run("download", cancel, session=session, name=name, destination=str(destination))
        except SignInRequired:
            _save({"expired": True})
            raise
        if result.get("session"):
            _save(result["session"])
        sec = str(result.get("sec", ""))
        if not sec.isascii() or not sec.isdigit() or len(sec) > 16:
            raise ValueError("CNIG returned no matching catalogue record.")
        return sec
