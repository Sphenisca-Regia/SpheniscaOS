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


class HyprBackend(xxwm_backend.XxwmBackend):
    """ToplevelManager backend fed by ``xx-hypr-ipc shell``."""

    def __init__(self, helper: str | None = None) -> None:
        super().__init__(path=helper or helper_path())
        self._proc: subprocess.Popen[bytes] | None = None

    # -- backend contract (the rest is XxwmBackend's) ---------------------------

    def activate(self, handle: object) -> None:
        self._send({'op': 'activate', 'id': handle})

    def close(self, handle: object) -> None:
        self._send({'op': 'close', 'id': handle})

    def shutdown(self) -> None:
        self._closing = True
        proc = self._proc
        if proc is not None and proc.stdin is not None:
            try:
                proc.stdin.close()  # the helper ends when its stdin closes
            except OSError:
                pass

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
            except OSError as exc:
                log.warning('xx-hypr-ipc: %s', exc)
            if self._closing:
                return
            if time.monotonic() - started > _STABLE_RUN:
                delay = _RETRY_MIN
            log.info('xx-hypr-ipc ended; starting it again in %.1fs', delay)
            threading.Event().wait(delay)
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
                os.set_blocking(proc.stdin.fileno(), False)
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
    does not end within two seconds."""
    for stream in (proc.stdin, proc.stdout):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
