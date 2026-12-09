# SPDX-License-Identifier: MPL-2.0
"""The shell's side of the login keyring (xx-wm/keyring, ``xx-keyring``).

The first PIN unlock after boot hands the PIN to ``xx-keyring unlock``,
which asks the root helper for the wrap key (KeyringKey: the PIN is
checked against the same lockout as the lock screen) and opens the oo7
login keyring; a phone with no PIN does the same with an empty PIN. The
PIN is asked once per boot: later unlocks, and fingerprint unlocks, do
not touch the keyring (fingerprint never opens it). A PIN change brackets
the root helper's SetPin:

1. ``prepare_change(current, new, on_ready)``: ``xx-keyring add`` makes the
   new PIN open the keyring's wrap as well (async, bounded); a wrong
   ``current`` or a lockout refuses here, before SetPin;
2. the PIN changes (or not);
3. ``settle(current, new, done)``: ``unlock`` with the new PIN prunes the
   old one, or ``drop`` takes the new one back out.

So whichever PIN the phone ends up with opens the keyring, even if the
shell dies between the steps. When the helper lost its pepper (a reset of
its state), the old keyring cannot be opened any more: ``needs_reset()``
says so and ``reset(pin, on_done)`` starts a fresh one (the old files are
moved aside, never deleted). PINs reach xx-keyring on stdin only: never in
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

# xx-keyring's exit codes (xx-wm/keyring/src/cli.rs).
EXIT_OK = 0
EXIT_STALE = 2
EXIT_FOREIGN = 3
EXIT_DAEMON = 4
EXIT_IO = 5
EXIT_WRONG_PIN = 6
EXIT_LOCKED_OUT = 7
EXIT_HELPER = 8
EXIT_RESET = 9
EXIT_NOT_RESET = 10

# Codes that say "this cannot be fixed by trying again": logged once.
_EXPECTED = (EXIT_OK, EXIT_STALE, EXIT_FOREIGN, EXIT_WRONG_PIN,
             EXIT_LOCKED_OUT, EXIT_RESET, EXIT_NOT_RESET)

# The error pin_change reports when the keyring could not take the new PIN.
REFUSED = 'Could not update the keyring'

_state = {'opened': False, 'busy': False, 'watch': None, 'seen': False,
          'reset': False}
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


def _seconds(out: str | None) -> int:
    """The lockout seconds xx-keyring prints on stdout (exit 7)."""
    try:
        return max(0, int((out or '').strip().splitlines()[0]))
    except (ValueError, IndexError):
        return 0


def _run_async(argv: list[str], text: str,
               on_exit: Callable[[int | None, str], None],
               timeout_s: float | None = None) -> None:
    """Run without blocking the main loop; ``on_exit(code, stdout)`` once,
    with code None when it could not run, was killed or ran past
    ``timeout_s``. stdout carries no secret (at most lockout seconds)."""
    try:
        from gi.repository import Gio, GLib
        proc = Gio.Subprocess.new(
            argv, Gio.SubprocessFlags.STDIN_PIPE
            | Gio.SubprocessFlags.STDOUT_PIPE
            | Gio.SubprocessFlags.STDERR_PIPE)
    except Exception as exc:
        _log.warning('xx-keyring %s did not start: %s', argv[1], exc)
        on_exit(None, '')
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
        out = stderr = ''
        try:
            _ok, out, stderr = source.communicate_utf8_finish(result)
        except Exception as exc:
            stderr = str(exc)
        code = source.get_exit_status() if source.get_if_exited() else None
        if code not in _EXPECTED:
            _log.warning('xx-keyring %s: exit %s: %s', argv[1], code,
                         (stderr or '').strip()[:300])
        on_exit(code, out or '')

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

    def _exit(code: int | None, _out: str) -> None:
        _state['busy'] = False
        if code == EXIT_OK:
            _state['opened'] = True
            _state['reset'] = False
        elif code == EXIT_RESET:
            # The helper's pepper is gone (or the wrap is damaged): the old
            # keyring can never open again. Settings offers a fresh one.
            _state['opened'] = True
            _state['reset'] = True
            _log_once('reset', logging.WARNING,
                      'xx-keyring: saved passwords from before the reset '
                      "can't be opened; Settings > Screen lock offers a "
                      'fresh keyring')
        elif code in (EXIT_STALE, EXIT_FOREIGN, EXIT_WRONG_PIN):
            # Retrying cannot help until the wrap is repaired (keyring
            # README, "Recovery"), and every retry of a PIN the helper
            # refuses would count toward its lockout: stop here.
            _state['opened'] = True
            _log_once('mismatch-%s' % code, logging.WARNING,
                      'xx-keyring cannot open the login keyring (exit %s); '
                      'see xx-wm/keyring/README.md, Recovery' % code)
        # Locked out, helper or daemon unavailable, I/O: the next unlock
        # tries again (a locked-out ask is not counted).
        finish(code)

    _run_async([helper, 'unlock'], _stdin(pin), _exit)
    return True


# Why prepare_change refused (the second argument of ``on_ready``).
WRONG_PIN = 'wrong-pin'
LOCKED_OUT = 'locked-out'


def prepare_change(current: str, new: str,
                   on_ready: Callable[[bool, str | None, int], None],
                   pin_held: bool = True) -> None:
    """Before the PIN changes from ``current`` to ``new``:
    ``on_ready(may_change, why, retry_after)``, at once when there is
    nothing to run. ``why`` is None, WRONG_PIN, LOCKED_OUT (with
    ``retry_after`` seconds) or REFUSED.

    The helper checks ``current`` here, counted like any PIN attempt, so a
    wrong one is refused before SetPin (which would count it again).
    Otherwise refuses only when there is a PIN today and xx-keyring could
    not record the new one (an I/O error, a timeout, a crash): changing
    the PIN then would leave the keyring under a PIN the phone no longer
    takes. A wrap out of step, a keyring the wrap did not make, or one
    that needs a reset cannot get worse, so they let the change go ahead;
    so does an unreachable helper when it does not hold the PIN
    (``pin_held`` False: the keyring cannot open then anyway). From no PIN
    there is nothing to add: ``settle``'s unlock with the new PIN re-wraps
    the no-PIN entry (or makes the wrap) by itself."""
    helper = _helper()
    if helper is None or not current:
        on_ready(True, None, 0)
        return

    def _exit(code: int | None, out: str) -> None:
        if code in (EXIT_OK, EXIT_STALE, EXIT_FOREIGN, EXIT_RESET):
            on_ready(True, None, 0)
        elif code == EXIT_WRONG_PIN:
            on_ready(False, WRONG_PIN, 0)
        elif code == EXIT_LOCKED_OUT:
            on_ready(False, LOCKED_OUT, _seconds(out))
        elif code == EXIT_HELPER and not pin_held:
            on_ready(True, None, 0)
        else:
            on_ready(False, REFUSED, 0)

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
        def _opened(code: int | None, _out: str) -> None:
            if code == EXIT_OK:
                _state['opened'] = True
            finish(code)

        _run_async([helper, 'unlock'], _stdin(new), _opened)
    else:
        _run_async([helper, 'drop'], _stdin(current, new),
                   lambda code, _out: finish(code))


def needs_reset() -> bool:
    """The last unlock found a keyring sealed before the helper's state
    was reset: saved passwords from before can't be opened."""
    return bool(_state['reset'])


def reset(pin: str, on_done: Callable[[int | None, int], None]) -> bool:
    """Start a fresh keyring after a reset: ``xx-keyring reset`` checks
    ``pin`` with the helper (counted), then moves the old keyring and its
    wrap aside (renamed, never deleted). ``on_done(code, retry_after)``;
    the fresh keyring is made at the next unlock after a restart (the
    running keyring daemon still holds the old one). Returns whether
    xx-keyring was started."""
    helper = _helper()
    if helper is None:
        return False

    def _exit(code: int | None, out: str) -> None:
        if code in (EXIT_OK, EXIT_NOT_RESET):
            _state['reset'] = False
        on_done(code, _seconds(out) if code == EXIT_LOCKED_OUT else 0)

    _run_async([helper, 'reset'], _stdin(pin), _exit,
               timeout_s=PREPARE_TIMEOUT_S)
    return True


def _reset_for_tests() -> None:
    _state.update(opened=False, busy=False, watch=None, seen=False,
                  reset=False)
    _logged.clear()
