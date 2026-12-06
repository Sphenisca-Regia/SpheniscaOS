# SPDX-License-Identifier: MPL-2.0
"""First boot's optional fingerprint step, without the widgets.

The wizard asks fprintd early (prefetch, while the keyboard and PIN steps
are on screen) whether there is a sensor with nothing enrolled. Only then,
and only after a PIN was set, does the step appear: the lock falls back to
the PIN after misses and restarts, so a fingerprint without one is no lock.
A phone without a sensor, a busy or missing fprintd, or an answer that has
not come back yet all skip straight to the next step.

The step enrols one finger (the first in fprint_client.FINGERS); more are
added in Settings › Fingerprint. Skip cancels a running enrolment.
"""
from __future__ import annotations

import fprint_client
from shell_log import log_exc

TITLE = 'Add a fingerprint'
INTRO = 'Unlock with your finger as well as your PIN.'
ADDED = 'Fingerprint added. Add more in Settings.'


class FingerprintStep:
    """The step's state. The wizard binds three callbacks:
    ``show(text)`` for the status line, ``set_action(label, sensitive)``
    for the main button and ``leave()`` to go on to the next step."""

    def __init__(self) -> None:
        self.offered = False
        self._conn = None
        self._op = None
        self._added = False
        self._show = lambda _text: None
        self._set_action = lambda _label, _sensitive: None
        self._leave = lambda: None

    def bind(self, show, set_action, leave) -> None:
        self._show, self._set_action, self._leave = show, set_action, leave

    # ------------------------------------------------------------- probe

    def prefetch(self) -> None:
        try:
            fprint_client.system_bus(self._have_bus)
        except Exception:
            log_exc('first_boot_fingerprint.prefetch: system_bus')

    def _have_bus(self, conn) -> None:
        if conn is None:
            return
        self._conn = conn
        fprint_client.probe(conn, self._probed)

    def _probed(self, state: str) -> None:
        # 'enrolled' (prints left from an earlier setup) is Settings' job.
        self.offered = state == 'none'

    # -------------------------------------------------------------- step

    def enter(self) -> None:
        self._show(fprint_client.enroll_prompt(0, 0) if self._op else INTRO)
        self._set_action(*self._action())

    def _action(self) -> tuple[str, bool]:
        if self._added:
            return 'Next', True
        if self._op is not None:
            return 'Adding…', False
        return 'Add fingerprint', True

    def on_action(self) -> None:
        if self._added:
            self._leave()
            return
        if self._op is not None or self._conn is None:
            return
        finger = fprint_client.FINGERS[0]
        self._op = fprint_client.Enroll(self._conn, finger, self._event)
        self._show(fprint_client.enroll_prompt(0, 0))
        self._set_action(*self._action())
        self._op.start()

    def on_skip(self) -> None:
        op, self._op = self._op, None
        if op is not None:
            try:
                op.cancel()
            except Exception:
                log_exc('first_boot_fingerprint.on_skip: cancel')
        self._leave()

    def _event(self, event: str, value) -> None:
        if self._op is None:
            return  # skipped: a late event from the cancelled operation
        if event == 'ready':
            self._show(_stage(0, int(value or 0)))
            return
        if event == 'stage':
            self._show(_stage(*value))
            return
        if event == 'retry':
            self._show(value)
            return
        self._op = None
        if event == 'done' and value and value[0]:
            self._added = True
            self._show(ADDED)
            self._set_action(*self._action())
            return
        if event == 'done':
            self._show(fprint_client.failure_text(value[1] if value else ''))
        else:
            self._show(fprint_client.failure_text(value))
        self._set_action('Try again', True)


_stage = fprint_client.enroll_progress
