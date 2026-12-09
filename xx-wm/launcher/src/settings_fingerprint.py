# SPDX-License-Identifier: MPL-2.0
"""Fingerprint settings: list, add and remove fingers through fprintd.

Hardware-gated: on a phone with no fingerprint sensor (fprintd absent or
no device) the section hides itself. Every change asks for the current PIN
first (settings_lock.ask_pin), and adding a finger needs a PIN to exist:
the lock screen falls back to the PIN after misses and restarts
(fprint_client.FingerprintGate), so a fingerprint without one is no lock.

Everything is asynchronous D-Bus (fprint_client); the enrolment progress
shows on the Add row itself: the stage count and what to do next.
"""
from __future__ import annotations

import fprint_client
import settings_page
import settings_ui as ui
from shell_log import log_exc

# An enrolment nobody touches is stopped, so the sensor is not held.
ENROLL_IDLE_S = 120

ADD_TITLE = 'Add a fingerprint'

# A fingerprint never opens the login keyring (xx-wm/keyring/README.md):
# only the PIN, once after each restart, unseals it.
ADD_SUBTITLE = 'Unlocks the screen · saved passwords still need your PIN'


def plan_rows(state: str, fingers, has_pin: bool, enrolling: bool) -> list:
    """What the card shows, as (kind, value) pairs:
    ('finger', name), ('add', subtitle), ('remove-all', ''),
    ('enrolling', ''), ('note', text). Empty: the section hides."""
    if state == 'no-device':
        return []
    if state == 'loading':
        return [('note', 'Looking for the fingerprint sensor…')]
    if state != 'ready':
        return [('note', "Can't reach the fingerprint sensor right now.")]
    if enrolling:
        return [('enrolling', '')]
    fingers = list(fingers or ())
    rows = [('finger', name) for name in fingers]
    if not has_pin:
        rows.append(('add', 'Set a PIN first'))
    elif fprint_client.next_finger(fingers) is None:
        rows.append(('add', 'Every finger is added'))
    else:
        rows.append(('add', ADD_SUBTITLE))
    if len(fingers) > 1:
        rows.append(('remove-all', ''))
    return rows


stage_text = fprint_client.enroll_progress


class FingerprintSection(settings_page._Section):
    key = 'fingerprint'
    title = 'Fingerprint'

    def __init__(self) -> None:
        self._card = None
        self._note = None
        self._state = 'loading'
        self._fingers: list = []
        self._conn = None
        self._gen = 0
        self._enroll = None
        self._enroll_row = None
        self._idle_src = None
        self._busy = False

    # ------------------------------------------------------------- layout

    def build(self, win) -> list:
        built = ui.group(self.title, [], note='')
        self._card = built[1]
        self._note = built[2]
        self._render(win)
        self.refresh(win)
        return built

    def refresh(self, win) -> None:
        if self._card is None or self._enroll is not None:
            return
        self._gen += 1
        gen = self._gen
        fprint_client.system_bus(lambda conn: self._have_bus(win, gen, conn))

    def _have_bus(self, win, gen: int, conn) -> None:
        if gen != self._gen:
            return
        self._conn = conn
        fprint_client.list_fingers(
            conn, lambda fingers, kind: self._listed(win, gen, fingers, kind))

    def _listed(self, win, gen: int, fingers, kind) -> None:
        if gen != self._gen:
            return
        if fingers is None:
            self._state = 'no-device' if kind == 'no-device' else 'error'
            self._fingers = []
        else:
            self._state = 'ready'
            self._fingers = list(fingers)
        self._render(win)

    def _has_pin(self, win) -> bool:
        try:
            return bool(win.config.pin_hash)
        except Exception:
            return False

    def _render(self, win) -> None:
        if self._card is None:
            return
        plan = plan_rows(self._state, self._fingers, self._has_pin(win),
                         self._enroll is not None)
        rows = []
        for kind, value in plan:
            if kind == 'finger':
                rows.append(ui.action_row(
                    fprint_client.finger_label(value), 'Remove',
                    lambda r, f=value: self._ask_remove(win, r, f)))
            elif kind == 'add':
                rows.append(ui.nav_row(
                    ADD_TITLE, value, lambda r: self._on_add(win, r)))
            elif kind == 'remove-all':
                rows.append(ui.action_row(
                    'All fingerprints', 'Remove',
                    lambda r: self._ask_remove(win, r, None)))
            elif kind == 'enrolling':
                finger = getattr(self._enroll, 'finger', '')
                self._enroll_row = ui.action_row(
                    'Adding %s' % fprint_client.finger_label(finger).lower(),
                    'Cancel', lambda _r: self._cancel_enroll(win),
                    subtitle=fprint_client.enroll_prompt(0, 0))
                rows.append(self._enroll_row)
            else:
                rows.append(ui.note_row(value))
        ui.fill(self._card, rows, hide_empty=True)

    def _say(self, text: str) -> None:
        ui.say(self._note, text)

    # ------------------------------------------------------------- adding

    def _on_add(self, win, anchor) -> None:
        if self._busy or self._enroll is not None:
            return
        if not self._has_pin(win):
            self._say('Set a PIN in Screen lock first: the lock asks for '
                      'it after a restart and after missed fingers.')
            return
        finger = fprint_client.next_finger(self._fingers)
        if finger is None:
            self._say(fprint_client.failure_text('no-space'))
            return
        import settings_lock
        settings_lock.ask_pin(win, anchor, ADD_TITLE, 'Continue',
                              lambda: self._start_enroll(win, finger))

    def _start_enroll(self, win, finger: str) -> None:
        if self._enroll is not None or self._conn is None:
            return
        self._say('')
        self._enroll = fprint_client.Enroll(
            self._conn, finger, lambda event, value:
            self._enroll_event(win, event, value))
        self._render(win)
        self._arm_idle(win)
        self._enroll.start()

    def _arm_idle(self, win) -> None:
        self._disarm_idle()
        self._idle_src = _add_timer(ENROLL_IDLE_S,
                                    lambda: self._enroll_idle(win))

    def _disarm_idle(self) -> None:
        src, self._idle_src = self._idle_src, None
        if src is not None:
            _drop_timer(src)

    def _enroll_idle(self, win) -> bool:
        self._idle_src = None
        self._cancel_enroll(win, 'Fingerprint setup stopped: no finger '
                                 'for two minutes')
        return False

    def _enroll_event(self, win, event: str, value) -> None:
        if event == 'ready':
            ui.set_subtitle(self._enroll_row, stage_text(0, int(value or 0)))
            return
        if event == 'stage':
            done, total = value
            ui.set_subtitle(self._enroll_row, stage_text(done, total))
            self._arm_idle(win)
            return
        if event == 'retry':
            ui.set_subtitle(self._enroll_row, value)
            self._arm_idle(win)
            return
        # 'done' or 'error': the operation is over.
        self._enroll = None
        self._enroll_row = None
        self._disarm_idle()
        if event == 'done' and value and value[0]:
            self._say('Fingerprint added.')
            _status(win, 'Fingerprint added')
        elif event == 'done':
            self._say(fprint_client.failure_text(value[1] if value else ''))
        else:
            self._say(fprint_client.failure_text(value))
        self._render(win)
        self.refresh(win)

    def _cancel_enroll(self, win, text: str = '') -> None:
        op, self._enroll = self._enroll, None
        self._enroll_row = None
        self._disarm_idle()
        if op is not None:
            try:
                op.cancel()
            except Exception:
                log_exc('settings_fingerprint._cancel_enroll: cancel')
        self._say(text or fprint_client.failure_text('cancelled'))
        self._render(win)
        self.refresh(win)

    # ----------------------------------------------------------- removing

    def _ask_remove(self, win, anchor, finger) -> None:
        if self._busy or self._enroll is not None:
            return
        import settings_lock
        title = ('Remove %s' % fprint_client.finger_label(finger).lower()
                 if finger else 'Remove all fingerprints')
        settings_lock.ask_pin(win, anchor, title, 'Remove',
                              lambda: self._remove(win, finger))

    def _remove(self, win, finger) -> None:
        if self._conn is None:
            return
        self._busy = True
        fell_back: list = []

        def _done(ok: bool, kind) -> None:
            self._busy = False
            if ok:
                self._say('Fingerprint removed.' if finger
                          else 'Every fingerprint removed.')
            elif (kind == 'unsupported' and finger and not fell_back
                  and self._fingers == [finger]):
                # fprintd before 1.92 can only delete them all; with one
                # finger enrolled that is the same thing.
                fell_back.append(True)
                self._busy = True
                fprint_client.delete_all(self._conn, _done)
                return
            elif kind == 'unsupported':
                self._say('This system can only remove every fingerprint '
                          'at once.')
            else:
                self._say(fprint_client.failure_text(kind))
            self.refresh(win)

        if finger:
            fprint_client.delete_finger(self._conn, finger, _done)
        else:
            fprint_client.delete_all(self._conn, _done)


def _add_timer(seconds: int, fn):
    from gi.repository import GLib
    return GLib.timeout_add_seconds(seconds, fn)


def _drop_timer(src) -> None:
    from gi.repository import GLib
    try:
        GLib.source_remove(src)
    except Exception:
        log_exc('settings_fingerprint._drop_timer: source_remove')


def _status(win, message: str) -> None:
    try:
        win._show_status(message)
    except Exception:
        log_exc('settings_fingerprint._status: win._show_status')
