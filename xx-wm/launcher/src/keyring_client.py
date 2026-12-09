# SPDX-License-Identifier: MPL-2.0
"""The shell's side of the login keyring (xx-wm/keyring, ``xx-keyring``).

The first PIN unlock after boot hands the PIN to ``xx-keyring unlock``,
which opens the oo7 login keyring; a phone with no PIN does the same with
an empty PIN. A PIN change brackets the root helper's SetPin:

1. ``prepare_change(current, new, on_ready)``: ``xx-keyring add`` makes the
   new PIN open the keyring's wrap as well (async, bounded);
2. the PIN changes (or not);
3. ``settle(current, new, done)``: ``unlock`` with the new PIN prunes the
   old one, or ``drop`` takes the new one back out.

So whichever PIN the phone ends up with opens the keyring, even if the
shell dies between the steps. PINs reach the helper on stdin only: never in
argv, never in a log. Off outside the real session (XX_WM_SESSION=1, like
helper_client.pin_helper_enabled); XX_WM_KEYRING=0/1 overrides. Nothing
here blocks the main loop: the helper runs as a Gio.Subprocess, and when
there is nothing to run the callbacks fire at once.
"""
from __future__ import annotations

import logging
import os
from typing import Callable

_log = logging.getLogger('keyring_client')

HELPER_PATHS = ('/usr/local/libexec/xx-keyring', '/usr/libexec/xx-keyring')
SECRET_SERVICE = 'org.freedesktop.secrets'
# Three Argon2 runs at most (current, new, seal) on a phone core.
PREPARE_TIMEOUT_S = 15

EXIT_OK = 0
EXIT_WRONG_PIN = 2
EXIT_FOREIGN = 3
EXIT_DAEMON = 4
EXIT_IO = 5

# The error pin_change reports when the keyring could not take the new PIN.
REFUSED = 'Could not update the keyring'

_state = {'opened': False, 'busy': False, 'watch': None, 'seen': False}
_logged: set[str] = set()


def _log_once(key: str, level: int, message: str) -> None:
    if key not in _logged:
        _logged.add(key)
        _log.log(level, message)


def enabled(environ=None) -> bool:
    env = os.environ if environ is None else environ
    override = env.get('XX_WM_KEYRING')
    if override in ('0', '1'):
        return override == '1'
    return env.get('XX_WM_SESSION') == '1'


def helper_path(environ=None) -> str | None:
    env = os.environ if environ is None else environ
    named = env.get('XX_WM_KEYRING_HELPER')
    candidates = (named,) if named else HELPER_PATHS
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def _helper() -> str | None:
    if not enabled():
        return None
    path = helper_path()
    if path is None:
        _log_once('missing', logging.INFO,
                  'xx-keyring not installed; the login keyring stays closed')
    return path


def _stdin(*values: str) -> str:
    return ''.join('%s\n' % v for v in values)


def _run_async(argv: list[str], text: str,
               on_exit: Callable[[int | None], None],
               timeout_s: float | None = None) -> None:
    """Run without blocking the main loop; ``on_exit(code)`` once, with
    None when it could not run, was killed or ran past ``timeout_s``."""
    try:
        from gi.repository import Gio, GLib
        proc = Gio.Subprocess.new(
            argv, Gio.SubprocessFlags.STDIN_PIPE
            | Gio.SubprocessFlags.STDOUT_SILENCE
            | Gio.SubprocessFlags.STDERR_PIPE)
    except Exception as exc:
        _log.warning('xx-keyring %s did not start: %s', argv[1], exc)
        on_exit(None)
        return
    timer = {'id': 0}

    def _expired() -> bool:
        timer['id'] = 0
        _log.warning('xx-keyring %s: no answer in %ss; stopped',
                     argv[1], timeout_s)
        proc.force_exit()
        return False

    if timeout_s is not None:
        timer['id'] = GLib.timeout_add(int(timeout_s * 1000), _expired)

    def _done(source, result) -> None:
        if timer['id']:
            GLib.source_remove(timer['id'])
            timer['id'] = 0
        stderr = ''
        try:
            _ok, _out, stderr = source.communicate_utf8_finish(result)
        except Exception as exc:
            stderr = str(exc)
        code = source.get_exit_status() if source.get_if_exited() else None
        if code not in (EXIT_OK, EXIT_WRONG_PIN, EXIT_FOREIGN):
            _log.warning('xx-keyring %s: exit %s: %s', argv[1], code,
                         (stderr or '').strip()[:300])
        on_exit(code)

    proc.communicate_utf8_async(text, None, _done)


def _on_appeared(_conn, _name, _owner) -> None:
    _state['seen'] = True


def _on_vanished(_conn, _name) -> None:
    # The watch's first answer is "vanished" when the daemon is not up yet;
    # only an owner that was there and left (a crash, a stop) took the
    # unlocked keyring with it.
    if _state['seen']:
        _state['seen'] = False
        _state['opened'] = False


def _watch_daemon() -> None:
    """Forget "opened" when the Secret Service leaves the bus (the daemon
    crashed or was stopped), so the next PIN unlock opens it again.
    AUTO_START asks the bus to activate it when it is not up (a session
    whose target does not start it): the activation file hands that to
    systemd's oo7-daemon.service, so it is never a second daemon."""
    if _state['watch'] is not None:
        return
    try:
        from gi.repository import Gio
        _state['watch'] = Gio.bus_watch_name(
            Gio.BusType.SESSION, SECRET_SERVICE,
            Gio.BusNameWatcherFlags.AUTO_START, _on_appeared, _on_vanished)
    except Exception as exc:
        _state['watch'] = 0
        _log_once('watch', logging.INFO,
                  'cannot watch %s: %s' % (SECRET_SERVICE, exc))


def note_unlock(pin: str, on_done: Callable[[int | None], None] | None = None
                ) -> bool:
    """The user just unlocked with ``pin`` ('' = the phone has no PIN):
    open the login keyring unless it already is. Async; ``on_done(code)``
    when the helper finished. Returns whether the helper was started."""
    finish = on_done or (lambda _code: None)
    if _state['opened'] or _state['busy']:
        return False
    helper = _helper()
    if helper is None:
        return False
    _watch_daemon()
    _state['busy'] = True

    def _exit(code: int | None) -> None:
        _state['busy'] = False
        if code == EXIT_OK:
            _state['opened'] = True
        elif code in (EXIT_WRONG_PIN, EXIT_FOREIGN):
            # Retrying cannot help until the wrap is repaired (keyring
            # README, "Recovery"); stop paying for Argon2 at every unlock.
            _state['opened'] = True
            _log_once('mismatch-%s' % code, logging.WARNING,
                      'xx-keyring cannot open the login keyring (exit %s); '
                      'see xx-wm/keyring/README.md, Recovery' % code)
        finish(code)

    _run_async([helper, 'unlock'], _stdin(pin), _exit)
    return True


def prepare_change(current: str, new: str,
                   on_ready: Callable[[bool], None]) -> None:
    """Before the PIN changes from ``current`` to ``new``:
    ``on_ready(may_change)``, at once when there is nothing to run.

    Refuses only when there is a PIN today and the helper could not record
    the new one (an I/O error, a timeout, a crash): changing the PIN then
    would leave the keyring under a PIN the phone no longer takes. A wrong
    ``current`` (the wrap is out of step) or a keyring the wrap did not
    make cannot get worse, so they let the change go ahead. From no PIN
    there is nothing to add: ``settle``'s unlock with the new PIN re-wraps
    the no-PIN entry (or makes the wrap) by itself."""
    helper = _helper()
    if helper is None or not current:
        on_ready(True)
        return

    def _exit(code: int | None) -> None:
        on_ready(code in (EXIT_OK, EXIT_WRONG_PIN, EXIT_FOREIGN))

    _run_async([helper, 'add'], _stdin(current, new), _exit,
               timeout_s=PREPARE_TIMEOUT_S)


def settle(current: str, new: str, done: bool,
           on_done: Callable[[int | None], None] | None = None) -> None:
    """After the PIN change: keep ``new`` and prune ``current`` (done), or
    take ``new`` back out (not done; nothing was added from no PIN).
    Async."""
    finish = on_done or (lambda _code: None)
    helper = _helper()
    if helper is None or (not done and not current):
        finish(None)
        return
    if done:
        def _opened(code: int | None) -> None:
            if code == EXIT_OK:
                _state['opened'] = True
            finish(code)

        _run_async([helper, 'unlock'], _stdin(new), _opened)
    else:
        _run_async([helper, 'drop'], _stdin(current, new), finish)


def _reset_for_tests() -> None:
    _state.update(opened=False, busy=False, watch=None, seen=False)
    _logged.clear()
