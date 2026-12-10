# SPDX-License-Identifier: MPL-2.0
"""Lock settings: change or remove the PIN, change the device password,
and the PIN check other settings put in front of security changes.

Change PIN verifies the current PIN — through the root helper when it
holds the PIN (async: helper_client.pin_change, lockout enforced
root-side), else against the local config hash — respects the
escalating lockout, and stores the twice-confirmed new PIN through
helper_client.pin_change (config first, then moved into the helper when
it is installed). PIN digits are never logged —
this module logs nothing at all. Change device password opens `passwd`
in a terminal, the same terminal-table path as system updates.

Saved passwords (the login keyring, keyring_client) open with the PIN
once after each restart; fingerprint never opens them. They are tied
to this phone: the root helper's device secret is never backed up, so a
reinstall makes them unreadable, and the note says so ("Saved passwords
are tied to this phone: …"). When the root
helper's state was reset, the keyring sealed before it can't be opened:
a "Saved passwords" row then offers a fresh keyring (the old files are
moved aside by xx-keyring, never deleted).
"""
from __future__ import annotations

import time

import settings_page
import settings_ui as ui
from pin_rules import MIN_PIN, valid_pin
from shell_log import log_exc


def _lockout_remaining(config) -> int:
    """Seconds left on the persisted lockout, by the lock screen's rule:
    never more than the fail count earns, and nothing when the wall clock
    went back before the lockout started — an RTC reset must not block a
    PIN change for years."""
    try:
        from lock_lines import resume_lockout_secs
        fails, until = config.get_lockout_state()
        start = config.get_lockout_start()
        secs = resume_lockout_secs(fails, until, start, time.time())
    except Exception:
        return 0
    return secs or 0


def _note_wrong_pin(config, fail_count: int) -> None:
    try:
        from lock_lines import _lockout_secs
        secs = _lockout_secs(fail_count)
    except Exception:
        secs = 0
    try:
        if secs > 0:
            now = time.time()
            config.set_lockout_state(fail_count, now + secs, start=now)
        else:
            config.set_lockout_state(fail_count, 0.0)
    except Exception:
        log_exc('settings_lock._note_wrong_pin: time.time')


KEYRING_REFUSED = 'Could not update the keyring — PIN not changed.'


def _keyring_refused():
    try:
        import keyring_client
        return keyring_client.REFUSED
    except Exception:
        return None


def _keyring_prepare(current: str, new: str, on_ready,
                     pin_held: bool = True) -> None:
    """``on_ready(may_change, refusal)`` once the keyring wrap knows
    ``new`` (at once when there is nothing to wrap, else from the main
    loop); ``refusal`` is the message to show when it may not."""
    answered: list = []

    def _once(may_change: bool, why=None, retry_after: int = 0) -> None:
        if answered:
            return
        answered.append(True)
        if may_change:
            on_ready(True, '')
            return
        try:
            import keyring_client
            if why == keyring_client.WRONG_PIN:
                on_ready(False, 'Current PIN is wrong.')
                return
            if why == keyring_client.LOCKED_OUT:
                on_ready(False, 'Locked out — try again in %ds.'
                         % int(retry_after or 0))
                return
        except Exception:
            log_exc('settings_lock._keyring_prepare: keyring_client')
        on_ready(False, KEYRING_REFUSED)

    try:
        import keyring_client
        keyring_client.prepare_change(current, new, _once, pin_held=pin_held)
    except Exception:
        log_exc('settings_lock: keyring_client.prepare_change')
        _once(True)


def _now_or_later(start, pending: str, failed: str,
                  on_async) -> tuple[bool | None, str]:
    """Run ``start(deliver)``. A verdict delivered before ``start`` returns
    is the return value; a later one goes to ``on_async(ok, message)``
    and the return is ``(None, pending)``."""
    state = {'returned': False}
    early: list = []

    def _deliver(ok: bool, message: str) -> None:
        if not state['returned']:
            early.append((ok, message))
        elif on_async is not None:
            on_async(ok, message)

    try:
        start(_deliver)
    except Exception:
        log_exc('settings_lock._now_or_later: start')
        if not early:
            early.append((False, failed))
    state['returned'] = True
    if early:
        return early[0]
    return None, pending


def _keyring_settle(current: str, new: str, done: bool) -> None:
    try:
        import keyring_client
        keyring_client.settle(current, new, done)
    except Exception:
        log_exc('settings_lock: keyring_client.settle')


def validate_new_pin(current: str, new: str, confirm: str) -> str | None:
    """Error string for a PIN change, None when the new PIN is usable."""
    if not new:
        return 'Enter a new PIN.'
    if not valid_pin(new):
        return 'Use %d or more digits, numbers only.' % MIN_PIN
    if new != confirm:
        return 'New PINs do not match.'
    if new == current:
        return 'The new PIN must differ from the current one.'
    return None


def _helper_change(config, current: str, new: str, on_async) -> None:
    import helper_client

    def _done(done: bool, retry_after: int, error) -> None:
        if done:
            try:
                config.clear_lockout_state()
            except Exception:
                log_exc('settings_lock._done: config.clear_lockout_state')
            on_async(True, 'PIN changed.')
        elif error is not None and error == _keyring_refused():
            on_async(False, KEYRING_REFUSED)
        elif error is not None:
            on_async(False, 'Could not reach the PIN service.')
        elif retry_after > 0:
            on_async(False, 'Locked out — try again in %ds.' % retry_after)
        else:
            on_async(False, 'Current PIN is wrong.')

    helper_client.pin_change(config, current, new, _done)


def change_pin(config, current: str, new: str, confirm: str,
               on_async=None) -> tuple[bool | None, str]:
    """Verify `current`, then store `new`.

    A live lockout refuses the change; a wrong current PIN escalates
    the lockout like the lock screen does; success clears it. When the
    root helper holds the PIN the check is async: the return is
    ``(None, message)`` and ``on_async(ok, message)`` fires later (no
    ``on_async`` → refused). A local hash is checked here; storing it is
    async too while the login keyring learns the new PIN. Never logs —
    PIN digits must not reach any log.
    """
    if getattr(config, 'pin_in_helper', False):
        error = validate_new_pin(current, new, confirm)
        if error is not None:
            return False, error
        if on_async is None:
            return False, 'Could not verify the current PIN.'
        try:
            _helper_change(config, current, new, on_async)
        except Exception:
            return False, 'Could not verify the current PIN.'
        return None, 'Checking current PIN…'
    if _lockout_remaining(config) > 0:
        return False, 'Locked out — try again when the timer ends.'
    try:
        correct = config.verify_pin(current)
    except Exception:
        return False, 'Could not verify the current PIN.'
    if not correct:
        try:
            fails, _until = config.get_lockout_state()
        except Exception:
            fails = 0
        _note_wrong_pin(config, fails + 1)
        return False, 'Current PIN is wrong.'
    error = validate_new_pin(current, new, confirm)
    if error is not None:
        return False, error

    def _start(deliver) -> None:
        def _stored(done: bool, _retry: int, error) -> None:
            if not done:
                deliver(False, KEYRING_REFUSED
                        if error is not None and error == _keyring_refused()
                        else 'Could not save the new PIN.')
                return
            try:
                config.clear_lockout_state()
            except Exception:
                log_exc('settings_lock.change_pin: config.clear_lockout_state')
            deliver(True, 'PIN changed.')

        import helper_client
        # Local hash path: the keyring wrap learns the new PIN (async when
        # there is a current one), then config, then moved into the helper.
        helper_client.pin_change(config, current, new, _stored)

    return _now_or_later(_start, 'Saving the new PIN…',
                         'Could not save the new PIN.', on_async)


def _helper_verdict(retry_after: int, error) -> str:
    if error is not None:
        return 'Could not reach the PIN service.'
    if retry_after > 0:
        return 'Locked out — try again in %ds.' % retry_after
    return 'Current PIN is wrong.'


def verify_current_pin(config, pin: str, on_result) -> None:
    """``on_result(ok, message)`` once ``pin`` is checked against the
    current PIN, by the same rules as Change PIN: the helper verifies a
    helper-held PIN (async, lockout root-side); a local hash respects and
    escalates the persisted lockout. No PIN set: ok at once."""
    if getattr(config, 'pin_hash', None) is None:
        on_result(True, '')
        return
    if getattr(config, 'pin_in_helper', False):
        def _done(matched: bool, retry_after: int, error) -> None:
            if matched:
                on_result(True, '')
            else:
                on_result(False, _helper_verdict(retry_after, error))

        try:
            import helper_client
            helper_client.pin_verify(config, pin, _done)
        except Exception:
            on_result(False, 'Could not verify the current PIN.')
        return
    if _lockout_remaining(config) > 0:
        on_result(False, 'Locked out — try again when the timer ends.')
        return
    try:
        correct = config.verify_pin(pin)
    except Exception:
        on_result(False, 'Could not verify the current PIN.')
        return
    if not correct:
        try:
            fails, _until = config.get_lockout_state()
        except Exception:
            fails = 0
        _note_wrong_pin(config, fails + 1)
        on_result(False, 'Current PIN is wrong.')
        return
    try:
        config.clear_lockout_state()
    except Exception:
        log_exc('settings_lock.verify_current_pin: config.clear_lockout_state')
    on_result(True, '')


def ask_pin(win, anchor, title: str, commit_label: str, on_ok):
    """Run ``on_ok()`` only after the current PIN is entered on a one-field
    sheet (Smart Lock trust, Restore). No PIN set: runs at once. A wrong
    PIN keeps the sheet open with the reason; a helper verdict arrives
    after the sheet closed, so a refusal then lands in the status line."""
    config = getattr(win, 'config', None)
    if getattr(config, 'pin_hash', None) is None:
        on_ok()
        return None
    held: dict = {}

    def _commit(values: dict) -> str | None:
        early: list = []
        state = {'sheet': True}

        def _verdict(ok: bool, message: str) -> None:
            if state['sheet']:
                early.append((ok, message))
            elif ok:
                on_ok()
            else:
                _status(win, message)

        verify_current_pin(config, values.get('pin', ''), _verdict)
        state['sheet'] = False
        for entry in (held.get('entries') or {}).values():
            try:
                entry.set_text('')
            except Exception:
                log_exc('settings_lock._commit: entry.set_text')
        if not early:
            return None
        ok, message = early[0]
        if not ok:
            return message
        on_ok()
        return None

    box, entries = ui.form_sheet(win, anchor, title,
                                 [('pin', 'PIN', '', 'pin')],
                                 commit_label, _commit)
    held['entries'] = entries
    return box, entries


def _status(win, message: str) -> None:
    try:
        win._show_status(message)
    except Exception:
        log_exc('settings_lock._status: win._show_status')


def remove_pin(config, current: str,
               on_async=None) -> tuple[bool | None, str]:
    """Verify ``current``, then forget the PIN (swipe up unlocks).

    Same contract as change_pin: a helper-held PIN is cleared root-side
    by ClearPin, which checks ``current`` against its own lockout, and
    answers through ``on_async(ok, message)``; a local hash is checked
    here under the persisted lockout. Either way the login keyring's wrap
    brackets it (keyring_client): it learns the empty PIN first, and
    keeps it or drops it again by the outcome."""
    if getattr(config, 'pin_in_helper', False):
        if on_async is None:
            return False, 'Could not verify the current PIN.'

        def _start(deliver) -> None:
            # ClearPin's verdict always comes through on_async, like
            # SetPin's; only a refusal before it is sent can return.
            def _reply(ok: bool, result) -> None:
                try:
                    done, retry = result if ok else (False, 0)
                except (TypeError, ValueError):
                    ok, done, retry = False, False, 0
                _keyring_settle(current, '', bool(done))
                if done:
                    try:
                        config.clear_pin()
                        config.clear_lockout_state()
                    except Exception:
                        log_exc('settings_lock._reply: config.clear_pin')
                    on_async(True, 'PIN removed.')
                    return
                on_async(False, _helper_verdict(
                    int(retry or 0), None if ok else 'unavailable'))

            def _ready(may_change: bool, refusal: str) -> None:
                if not may_change:
                    deliver(False, refusal)
                    return
                try:
                    import helper_client
                    helper_client.clear_pin(current, _reply)
                except Exception:
                    log_exc('settings_lock.remove_pin: helper_client.clear_pin')
                    _keyring_settle(current, '', False)
                    deliver(False, 'Could not verify the current PIN.')

            _keyring_prepare(current, '', _ready)

        return _now_or_later(_start, 'Checking current PIN…',
                             'Could not verify the current PIN.', on_async)
    if getattr(config, 'pin_hash', None) is None:
        return False, 'No PIN is set.'
    verdict: list = []
    verify_current_pin(config, current,
                       lambda ok, message: verdict.append((ok, message)))
    if not verdict or not verdict[0][0]:
        return False, (verdict[0][1] if verdict
                       else 'Could not verify the current PIN.')

    def _start(deliver) -> None:
        def _ready(may_change: bool, refusal: str) -> None:
            if not may_change:
                deliver(False, refusal)
                return
            try:
                config.clear_pin()
            except Exception:
                log_exc('settings_lock.remove_pin: config.clear_pin')
                _keyring_settle(current, '', False)
                deliver(False, 'Could not remove the PIN.')
                return
            _keyring_settle(current, '', True)
            deliver(True, 'PIN removed.')

        _keyring_prepare(current, '', _ready, pin_held=False)

    return _now_or_later(_start, 'Removing the PIN…',
                         'Could not remove the PIN.', on_async)


KEYRING_ONCE_NOTE = ('Your PIN opens saved passwords once after each '
                     'restart. Fingerprint does not open them.')
# The keyring is sealed under a device secret the root helper keeps and
# never backs up (a backup would undo it), so a reinstall loses them.
# It starts with "Saved passwords" (owner, 2026-12-09), so the PIN-once
# sentence before it in the same row starts with "Your PIN" instead.
KEYRING_DEVICE_NOTE = ('Saved passwords are tied to this phone: '
                       'reinstalling the system erases them.')
KEYRING_NOTE = KEYRING_ONCE_NOTE + ' ' + KEYRING_DEVICE_NOTE
KEYRING_RESET_TITLE = 'Saved passwords'
KEYRING_RESET_SUBTITLE = "From before the reset can't be opened"
KEYRING_RESET_NOTE = ("Saved passwords from before the reset can't be "
                      'opened. Start a fresh keyring to save new ones; the '
                      'old files are kept aside, not deleted. Restart the '
                      'phone to finish.')
KEYRING_RESET_DONE = 'Fresh keyring ready — restart the phone to finish.'


def _reset_verdict(code, retry_after: int) -> tuple[bool, str]:
    import keyring_client as kc
    if code == kc.EXIT_OK:
        return True, KEYRING_RESET_DONE
    if code == kc.EXIT_NOT_RESET:
        return True, 'Saved passwords open again; nothing to reset.'
    if code == kc.EXIT_WRONG_PIN:
        return False, 'Current PIN is wrong.'
    if code == kc.EXIT_LOCKED_OUT:
        return False, 'Locked out — try again in %ds.' % int(retry_after or 0)
    if code == kc.EXIT_HELPER:
        return False, 'Could not reach the PIN service.'
    return False, 'Could not start a fresh keyring.'


def reset_keyring(pin: str, on_result) -> str | None:
    """Start a fresh keyring after a reset: ``on_result(ok, message)``
    later; returns an error string when it could not start at all."""
    try:
        import keyring_client
        started = keyring_client.reset(
            pin, lambda code, retry: on_result(*_reset_verdict(code, retry)))
    except Exception:
        log_exc('settings_lock.reset_keyring: keyring_client.reset')
        started = False
    if not started:
        return 'Saved passwords are not available here.'
    return None


def keyring_needs_reset() -> bool:
    try:
        import keyring_client
        return keyring_client.needs_reset()
    except Exception:
        return False


def change_device_password() -> tuple[bool, str]:
    """Open `passwd` in a terminal (same terminal table as updates)."""
    from update_checker import run_terminal_command
    return run_terminal_command('passwd')


class LockSection(settings_page._Section):
    """Change PIN, Remove PIN and change device password."""

    key = 'lock'
    title = 'Screen lock'

    def __init__(self) -> None:
        self._status = None
        self._pin_row = None
        self._remove_row = None
        self._keyring_row = None
        self._pin_entries: dict = {}

    def build(self, win) -> list:
        self._pin_row = ui.nav_row('Change PIN', '',
                                   lambda r: self._open_pin(win, r))
        self._remove_row = ui.nav_row('Remove PIN', '',
                                      lambda r: self._open_remove(win, r))
        self._keyring_row = ui.nav_row(
            KEYRING_RESET_TITLE, KEYRING_RESET_SUBTITLE,
            lambda r: self._open_keyring_reset(win, r))
        built = ui.group(self.title, [
            self._pin_row,
            self._remove_row,
            self._keyring_row,
            ui.nav_row('Change device password…', 'Opens passwd in a terminal',
                       lambda _r: self._on_change_password(win)),
            ui.note_row(KEYRING_NOTE)], note='')
        self._status = built[2]
        self.refresh(win)
        return built

    def refresh(self, win) -> None:
        try:
            has_pin = bool(win.config.pin_hash)
        except Exception:
            has_pin = False
        ui.set_subtitle(self._pin_row, 'PIN is set' if has_pin
                        else 'No PIN · swipe up unlocks')
        try:
            self._remove_row.set_visible(has_pin)
        except AttributeError:
            pass
        try:
            self._keyring_row.set_visible(keyring_needs_reset())
        except AttributeError:
            pass

    def _open_pin(self, win, anchor):
        box, self._pin_entries = ui.form_sheet(
            win, anchor, 'Change PIN',
            [('current', 'Current PIN', '', 'pin'),
             ('new', 'New PIN', '', 'pin'),
             ('confirm', 'New PIN again', '', 'pin')],
            'Change PIN', lambda values: self._on_change_pin(win, values))
        return box, self._pin_entries

    def _on_change_pin(self, win, values: dict) -> str | None:
        """Sheet commit: an error string keeps the sheet open."""
        def _later(ok: bool, message: str) -> None:
            self._say(message)
            if ok:
                self.refresh(win)
            try:
                win._show_status(message)
            except Exception:
                log_exc('settings_lock._later: win._show_status')

        ok, message = change_pin(win.config, values.get('current', ''),
                                 values.get('new', ''),
                                 values.get('confirm', ''), on_async=_later)
        # Typed PINs never linger: every attempt clears the fields.
        for entry in (getattr(self, '_pin_entries', None) or {}).values():
            try:
                entry.set_text('')
            except Exception:
                log_exc('settings_lock._on_change_pin: entry.set_text')
        if ok is None:
            # The helper answers async: the sheet closes, the verdict
            # lands in the section note and a status toast.
            self._say(message)
            return None
        if not ok:
            return message
        self._say(message)
        self.refresh(win)
        try:
            win._show_status('PIN changed.')
        except Exception:
            log_exc('settings_lock._on_change_pin: win._show_status')
        return None

    def _open_remove(self, win, anchor):
        box, self._pin_entries = ui.form_sheet(
            win, anchor, 'Remove PIN',
            [('current', 'Current PIN', '', 'pin')],
            'Remove PIN', lambda values: self._on_remove_pin(win, values))
        return box, self._pin_entries

    def _on_remove_pin(self, win, values: dict) -> str | None:
        def _later(ok: bool, message: str) -> None:
            self._say(message)
            if ok:
                self.refresh(win)
            _status(win, message)

        ok, message = remove_pin(win.config, values.get('current', ''),
                                 on_async=_later)
        for entry in (getattr(self, '_pin_entries', None) or {}).values():
            try:
                entry.set_text('')
            except Exception:
                log_exc('settings_lock._on_remove_pin: entry.set_text')
        if ok is False:
            return message
        self._say(message)
        if ok:
            self.refresh(win)
            _status(win, message)
        return None

    def _open_keyring_reset(self, win, anchor):
        try:
            has_pin = bool(win.config.pin_hash)
        except Exception:
            has_pin = False
        fields = [('pin', 'PIN', '', 'pin')] if has_pin else []
        box, self._pin_entries = ui.form_sheet(
            win, anchor, 'Start a fresh keyring', fields,
            'Start a fresh keyring',
            lambda values: self._on_keyring_reset(win, values),
            note=KEYRING_RESET_NOTE)
        return box, self._pin_entries

    def _on_keyring_reset(self, win, values: dict) -> str | None:
        def _later(ok: bool, message: str) -> None:
            self._say(message)
            if ok:
                self.refresh(win)
            _status(win, message)

        error = reset_keyring(values.get('pin', ''), _later)
        for entry in (getattr(self, '_pin_entries', None) or {}).values():
            try:
                entry.set_text('')
            except Exception:
                log_exc('settings_lock._on_keyring_reset: entry.set_text')
        return error

    def _on_change_password(self, win) -> None:
        ok, detail = change_device_password()
        self._say('Password prompt opened in terminal.' if ok else detail)
        if ok:
            try:
                win._show_status('Password prompt opened in terminal.')
            except Exception:
                log_exc('settings_lock._on_change_password: win._show_status')

    def _say(self, text: str) -> None:
        ui.say(self._status, text)
