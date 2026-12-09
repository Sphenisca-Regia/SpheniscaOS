# SPDX-License-Identifier: MPL-2.0
"""Window list and switching on Hyprland, through the xx-hypr-ipc helper.

The helper (xx-wm/hypr-ipc, Rust) talks to Hyprland's sockets. This module
only runs ``xx-hypr-ipc shell`` and maps its JSON lines onto the backend
contract XxwmBackend already gives ToplevelManager: ``{"windows": [...]}``
goes to ``apply_snapshot``, and ``activate`` and ``close`` become
``{"op": ...}`` lines on the helper's stdin. Handles are Hyprland window
addresses (``0x…`` strings).

The helper runs and is read on a worker thread. A request is a single
non-blocking write of less than PIPE_BUF bytes, so the main loop never
waits on it. When the helper ends, it is started again.

Every wait here is bounded: ``shutdown`` closes the helper's stdin and kills
it if it has not ended _STOP_GRACE seconds later, ``join`` waits a given
time for the worker, and ``locked`` runs ``xx-hypr-ipc locked`` with a
timeout.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import threading
import time

import xxwm_backend

log = logging.getLogger('hypr_backend')

HELPER = 'xx-hypr-ipc'
_RETRY_MIN = 0.5
_RETRY_MAX = 5.0
_STABLE_RUN = 10.0
# How long the helper gets to end after its stdin closes, then again after
# a kill.
_STOP_GRACE = 2.0
# How long ``join`` waits for the worker by default.
_JOIN_TIMEOUT = 5.0
# How long ``locked`` waits for ``xx-hypr-ipc locked``; the helper's own
# request deadline is 5 s, so this cuts a stalled Hyprland short.
_LOCKED_TIMEOUT = 2.0
# Where hypr/install.sh and a distro package put the helper.
_PREFIXES = ('/usr/local/libexec', '/usr/libexec')


def helper_path() -> str | None:
    """The helper: $XX_HYPR_IPC, else $XX_WM_LIBEXEC/xx-hypr-ipc (set by
    the Hyprland session), else on PATH, else the install prefixes."""
    candidates = [os.environ.get('XX_HYPR_IPC')]
    libexec = os.environ.get('XX_WM_LIBEXEC')
    if libexec:
        candidates.append(os.path.join(libexec, HELPER))
    candidates.append(shutil.which(HELPER))
    candidates += [os.path.join(prefix, HELPER) for prefix in _PREFIXES]
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def present() -> bool:
    """True inside a Hyprland session with the helper installed. Cheap
    environment and file checks, safe on the main loop."""
    return bool(os.environ.get('HYPRLAND_INSTANCE_SIGNATURE')) and \
        helper_path() is not None


def locked(timeout: float = _LOCKED_TIMEOUT,
           helper: str | None = None) -> bool | None:
    """Whether Hyprland reports the session locked: True, False, or None
    when it cannot be told (no helper, no Hyprland, an error or the
    timeout). Blocking for up to ``timeout``: worker threads only."""
    path = helper or helper_path()
    if not path:
        return None
    try:
        out = subprocess.run(
            [path, 'locked'], stdin=subprocess.DEVNULL, capture_output=True,
            timeout=timeout, check=False, close_fds=True)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning('xx-hypr-ipc locked: %s', exc)
        return None
    answer = out.stdout.decode('utf-8', errors='replace').strip()
    if out.returncode != 0 or answer not in ('true', 'false'):
        log.warning('xx-hypr-ipc locked: rc=%s %.80r %.200r', out.returncode,
                    answer, out.stderr.decode('utf-8', errors='replace'))
        return None
    return answer == 'true'


class HyprBackend(xxwm_backend.XxwmBackend):
    """ToplevelManager backend fed by ``xx-hypr-ipc shell``."""

    def __init__(self, helper: str | None = None) -> None:
        super().__init__(path=helper or helper_path())
        self._proc: subprocess.Popen[bytes] | None = None
        self._wake = threading.Event()

    # -- backend contract (the rest is XxwmBackend's) ---------------------------

    def activate(self, handle: object) -> None:
        self._send({'op': 'activate', 'id': handle})

    def close(self, handle: object) -> None:
        self._send({'op': 'close', 'id': handle})

    def shutdown(self) -> None:
        """Stop without blocking: close the helper's stdin (it ends when
        stdin closes) and kill it if it is still running _STOP_GRACE
        seconds later."""
        self._closing = True
        self._wake.set()
        proc = self._proc
        if proc is None:
            return
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass
        timer = threading.Timer(_STOP_GRACE, _kill_if_running, (proc,))
        timer.daemon = True
        timer.start()

    def join(self, timeout: float = _JOIN_TIMEOUT) -> bool:
        """Wait up to ``timeout`` for the worker to end (after
        ``shutdown``); True if it has. Blocking: not on the main loop."""
        thread = self._thread
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    # -- internals ------------------------------------------------------------

    def _send(self, request: dict) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            log.warning('xx-hypr-ipc is not running; %s dropped', request.get('op'))
            return
        try:
            os.write(proc.stdin.fileno(), (json.dumps(request) + '\n').encode())
        except (OSError, ValueError) as exc:
            log.warning('xx-hypr-ipc %s failed: %s', request.get('op'), exc)

    def feed(self, line: str) -> None:
        """One line from the helper."""
        try:
            obj = json.loads(line)
        except ValueError:
            log.warning('xx-hypr-ipc sent a bad line: %.80r', line)
            return
        if not isinstance(obj, dict):
            return
        windows = obj.get('windows')
        if isinstance(windows, list):
            self.apply_snapshot(windows)
        elif obj.get('connected') is False:
            log.info('xx-hypr-ipc cannot reach Hyprland')
        elif obj.get('ok') is False:
            log.warning('xx-hypr-ipc %s: %s', obj.get('reply'), obj.get('error'))

    def _run(self) -> None:
        delay = _RETRY_MIN
        while not self._closing:
            started = time.monotonic()
            try:
                self._follow()
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                log.warning('xx-hypr-ipc: %s', exc)
            if self._closing:
                return
            if time.monotonic() - started > _STABLE_RUN:
                delay = _RETRY_MIN
            log.info('xx-hypr-ipc ended; starting it again in %.1fs', delay)
            self._wake.wait(delay)
            delay = min(delay * 2, _RETRY_MAX)

    def _follow(self) -> None:
        if not self._path:
            raise OSError('no xx-hypr-ipc helper')
        proc = subprocess.Popen(
            [self._path, 'shell'], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, close_fds=True)
        self._proc = proc
        try:
            if proc.stdin is not None:
                try:
                    os.set_blocking(proc.stdin.fileno(), False)
                except (OSError, ValueError):
                    return  # stdin already closed: shutdown came first
            if self._closing:
                return
            for raw in proc.stdout or ():
                if self._closing:
                    return
                line = raw.decode('utf-8', errors='replace').strip()
                if line:
                    self.feed(line)
        finally:
            self._proc = None
            _stop(proc)


def _stop(proc: subprocess.Popen[bytes]) -> None:
    """End the helper (worker thread): closing stdin ends it; kill it if it
    does not end within _STOP_GRACE seconds."""
    for stream in (proc.stdin, proc.stdout):
        if stream is not None:
            try:
                stream.close()
            except (OSError, ValueError):
                pass
    try:
        proc.wait(timeout=_STOP_GRACE)
    except subprocess.TimeoutExpired:
        _kill_if_running(proc)


def _kill_if_running(proc: subprocess.Popen[bytes]) -> None:
    """Kill the helper if it is still running and reap it, waiting at most
    _STOP_GRACE (a process stuck in the kernel is left to init)."""
    if proc.poll() is not None:
        return
    try:
        proc.kill()
        proc.wait(timeout=_STOP_GRACE)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning('xx-hypr-ipc did not end after a kill: %s', exc)
