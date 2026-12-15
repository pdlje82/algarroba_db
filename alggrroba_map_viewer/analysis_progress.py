"""Request-local progress for read-only GIS analysis.

The browser opts in to newline-delimited JSON. The HTTP connection is also the
cancellation handle. No job IDs, status files, or state shared between clients.
"""
import _thread
from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
from queue import Empty, Queue
import subprocess
import sys
from threading import Thread
import time


READS = frozenset({"inspect", "daily-rain", "rain-events", "regional-history", "terrain-analysis"})
WORKERS = READS | {"regional-rain-shape", "regional-dynamics"}
_current = ContextVar("analysis_progress", default=None)


def active():
    return _current.get() is not None


@contextmanager
def reporting(send):
    """Emit stage changes and completions immediately. Limit intermediate traffic."""
    previous = None
    last = 0

    def emit(item):
        nonlocal previous, last
        now = time.monotonic()
        stage = item["label"], item["total"], item["unit"]
        if (previous == stage and now - last < .12 and
                (item["done"] is None or item["done"] != item["total"])):
            return
        send({"progress": item})
        previous, last = stage, now

    reset = _current.set((emit, send))
    try:
        yield
    finally:
        _current.reset(reset)


def report(label, done=None, total=None, unit=""):
    """Safe in shared computation paths that also run outside interactive queries."""
    target = _current.get()
    if target:
        target[0](dict(label=label, done=done, total=total, unit=unit))


def stream(handler, query):
    """Send only to the requesting tab. Ordinary JSON clients keep the existing API."""
    handler.close_connection = True
    handler.send_response(200)
    handler.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Connection", "close")
    handler.end_headers()

    def send(message):
        line = json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        handler.wfile.write((line + "\n").encode())
        handler.wfile.flush()

    try:
        with reporting(send):
            report("Checking saved observations")
            result = query()
            send({"result": result})
    except ConnectionError:
        # The browser aborted this request. Do not send an error on the closed stream.
        return
    except Exception as error:
        send({"error": str(error) or "The analysis stopped. Please retry."})


def worker_input():
    """Opt-in workers get a private cancellation pipe to the owning viewer.

    Windows starts QGIS Python through a .bat wrapper. Cancelling via stdin
    reaches this Python process directly, without looking up or killing PIDs.
    """
    body = json.loads(sys.stdin.buffer.readline())

    def on_close():
        try:
            if os.name == "nt":
                # Blocking reads on this handle can deadlock DLL initialization
                # when the QGIS distribution loads NumPy. Peek raises on EOF.
                import _winapi
                import msvcrt
                handle = msvcrt.get_osfhandle(sys.stdin.fileno())
                while True:
                    _winapi.PeekNamedPipe(handle, 0)
                    time.sleep(.2)
            else:
                os.read(sys.stdin.fileno(), 1)
        except OSError:
            pass
        _thread.interrupt_main()

    Thread(target=on_close, daemon=True).start()
    return body


def worker_message(message):
    print("ECO_PROGRESS " + json.dumps(message["progress"]), flush=True)


def run_worker(command, *, cwd, env, input, timeout, creationflags):
    """Forward stage updates while the main thread watches the browser and deadline."""
    emit, send = _current.get()
    # Check the requesting tab after waiting for any earlier reader's lock.
    send({"progress": {"label": "Opening local analysis data"}})
    env = {**env, "ECO_READ_PROGRESS": "1"}
    process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, creationflags=creationflags)
    messages = Queue()

    def drain():
        try:
            with process.stdout:
                for line in process.stdout:
                    if line.startswith((b"ECO_PROGRESS ", b"ECO_RESULT ")):
                        messages.put(line)
        finally:
            messages.put(None)

    Thread(target=drain, daemon=True).start()
    deadline = time.monotonic() + timeout
    result = b""
    try:
        process.stdin.write(input + b"\n")
        process.stdin.flush()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, timeout)
            try:
                line = messages.get(timeout=min(.5, remaining))
            except Empty:
                # A closed connection cancels even while loading GIS libraries.
                send({"tick": True})
                continue
            if line is None:
                process.wait(timeout=max(0, deadline - time.monotonic()))
                return result
            if line.startswith(b"ECO_PROGRESS "):
                emit(json.loads(line[len("ECO_PROGRESS "):]))
            else:
                result = line
    finally:
        process.stdin.close()
        if process.poll() is None:
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
