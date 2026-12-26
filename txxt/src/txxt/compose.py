# SPDX-License-Identifier: MPL-2.0
"""Compose send gate and outgoing validation.

Ports ``ui/SendGate.kt`` (one send at a time: the decision lives in
state, not in the button) plus the small pure slice of the send path
the thread page needs before it touches D-Bus: empty address/body is
rejected locally so a blank tap never reaches the daemon.

No GTK/D-Bus imports: headless-testable.
"""

from __future__ import annotations

from typing import NamedTuple

#: GSM 03.38 default alphabet: one septet each.
_GSM_BASIC = frozenset(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
#: GSM 03.38 extension table: an escape plus the character, two septets.
_GSM_EXTENDED = frozenset("\f^{}\\[~]|€")

#: (one text, each part of a longer one) in septets and UTF-16 units.
_GSM_LIMITS = (160, 153)
_UCS2_LIMITS = (70, 67)

#: The counter appears once this few characters are left in a single text.
COUNTER_REMAINING = 20


class SmsParts(NamedTuple):
    """How many texts a body takes and the room left in the last one."""

    parts: int
    remaining: int


def sms_parts(body: str) -> SmsParts:
    """Texts needed for ``body``.

    One character outside the GSM alphabet (an emoji, a curly quote)
    moves the whole message to 16-bit units and more than halves the
    room. Neither an escape pair nor a surrogate pair is split between
    parts, so a part can end one unit short.
    """
    if all(c in _GSM_BASIC or c in _GSM_EXTENDED for c in body):
        costs = [2 if c in _GSM_EXTENDED else 1 for c in body]
        single, multi = _GSM_LIMITS
    else:
        costs = [2 if ord(c) > 0xFFFF else 1 for c in body]
        single, multi = _UCS2_LIMITS
    total = sum(costs)
    if total <= single:
        return SmsParts(1, single - total)
    parts, used = 1, 0
    for cost in costs:
        if used + cost > multi:
            parts, used = parts + 1, 0
        used += cost
    return SmsParts(parts, multi - used)


def counter_text(body: str) -> str:
    """Line under the compose bar, empty while there is nothing to say."""
    count = sms_parts((body or "").strip())
    if count.parts == 1 and count.remaining > COUNTER_REMAINING:
        return ""
    noun = "text" if count.parts == 1 else "texts"
    return f"{count.parts} {noun} · {count.remaining} left"


class SendGate:
    """One send at a time.

    ``begin`` admits the first caller and turns every later one away
    until ``end``. ``end`` belongs in a ``finally`` so a failed send
    never wedges the compose bar shut.
    """

    def __init__(self) -> None:
        self._in_flight = False

    @property
    def is_sending(self) -> bool:
        return self._in_flight

    def begin(self) -> bool:
        if self._in_flight:
            return False
        self._in_flight = True
        return True

    def end(self) -> None:
        self._in_flight = False


def validate_outgoing(address: str, body: str) -> str | None:
    """Error text for an unsendable compose, None when it may be sent."""
    if not (address or "").strip():
        return "Enter a recipient first."
    if not (body or "").strip():
        return "Type a message first."
    return None


def validate_mms_outgoing(
    address: str, body: str, file_paths=None,
) -> str | None:
    """Error text for an unsendable MMS compose, None when it may send.

    A photo MMS may carry an empty caption (the thread shows ``[Photo]``);
    a text-only MMS still needs words. An unscrubbable photo is refused
    at the daemon, never here — this gate only checks presence.
    """
    if not (address or "").strip():
        return "Enter a recipient first."
    if (body or "").strip():
        return None
    paths = [p for p in (file_paths or []) if str(p).strip()]
    if paths:
        return None
    return "Attach a photo or type a message first."
