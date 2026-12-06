/*
 * Copyright (C) 2026 The XX-Phone Developers
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * xx-keyboard: what the keyboard shows and does for a text-input
 * purpose and hint. See pos-purpose.h.
 */

#define G_LOG_DOMAIN "pos-purpose"

#include "pos-purpose.h"

#include <string.h>

/* Width of the `.com` key, in key units */
#define DOT_COM_WIDTH 1.5


/**
 * pos_purpose_is_sensitive:
 * @purpose: The input purpose
 * @hint: The input hints
 *
 * Whether text typed for this purpose and hint must not be completed,
 * learnt or remembered: passwords, PINs, and any field that sets the
 * sensitive-data or hidden-text hint.
 *
 * Returns: %TRUE if the text is sensitive
 */
gboolean
pos_purpose_is_sensitive (PosInputMethodPurpose purpose, PosInputMethodHint hint)
{
  if (purpose == POS_INPUT_METHOD_PURPOSE_PASSWORD || purpose == POS_INPUT_METHOD_PURPOSE_PIN)
    return TRUE;

  return !!(hint & (POS_INPUT_METHOD_HINT_SENSITIVE_DATA | POS_INPUT_METHOD_HINT_HIDDEN_TEXT));
}


/**
 * pos_purpose_get_info:
 * @purpose: The input purpose
 * @hint: The input hints
 * @info: (out): Where to store the result
 *
 * Maps a text-input purpose and hint to what the keyboard should show.
 * Unknown purposes get the normal text layout.
 */
void
pos_purpose_get_info (PosInputMethodPurpose purpose,
                      PosInputMethodHint    hint,
                      PosPurposeInfo       *info)
{
  g_return_if_fail (info != NULL);

  *info = (PosPurposeInfo) {
    .surface = POS_PURPOSE_SURFACE_LAYOUT,
    .layer = POS_OSK_WIDGET_LAYER_NORMAL,
    .keys = POS_PURPOSE_KEYS_TEXT,
  };

  switch (purpose) {
  case POS_INPUT_METHOD_PURPOSE_EMAIL:
    info->keys = POS_PURPOSE_KEYS_EMAIL;
    break;
  case POS_INPUT_METHOD_PURPOSE_URL:
    info->keys = POS_PURPOSE_KEYS_URL;
    break;
  case POS_INPUT_METHOD_PURPOSE_DATE:
  case POS_INPUT_METHOD_PURPOSE_DATETIME:
  case POS_INPUT_METHOD_PURPOSE_TIME:
    info->layer = POS_OSK_WIDGET_LAYER_SYMBOLS;
    break;
  case POS_INPUT_METHOD_PURPOSE_NUMBER:
    info->surface = POS_PURPOSE_SURFACE_KEYPAD;
    info->keypad_decimal = TRUE;
    break;
  case POS_INPUT_METHOD_PURPOSE_DIGITS:
    info->surface = POS_PURPOSE_SURFACE_KEYPAD;
    break;
  case POS_INPUT_METHOD_PURPOSE_PIN:
    info->surface = POS_PURPOSE_SURFACE_KEYPAD;
    info->keypad_letters = TRUE;
    break;
  case POS_INPUT_METHOD_PURPOSE_PHONE:
    info->surface = POS_PURPOSE_SURFACE_KEYPAD;
    info->keypad_symbols = TRUE;
    info->keypad_letters = TRUE;
    break;
  case POS_INPUT_METHOD_PURPOSE_TERMINAL:
    info->surface = POS_PURPOSE_SURFACE_TERMINAL;
    break;
  case POS_INPUT_METHOD_PURPOSE_NORMAL:
  case POS_INPUT_METHOD_PURPOSE_ALPHA:
  case POS_INPUT_METHOD_PURPOSE_NAME:
  case POS_INPUT_METHOD_PURPOSE_PASSWORD:
  default:
    break;
  }

  info->sensitive = pos_purpose_is_sensitive (purpose, hint);
  /* Only free text is completed (as upstream), never sensitive text */
  info->complete = purpose == POS_INPUT_METHOD_PURPOSE_NORMAL && !info->sensitive;
  /* No glide on the keypad or for sensitive text, as on Android */
  info->glide = info->surface != POS_PURPOSE_SURFACE_KEYPAD && !info->sensitive;
}


static gboolean
is_space (const char *symbol)
{
  return g_strcmp0 (symbol, " ") == 0;
}


/* A key that types one plain character: not space, not a toggle or menu
 * key (no symbol), not a `KEY_*` key such as Enter or Backspace */
static gboolean
is_char_key (const char *symbol)
{
  if (symbol == NULL || *symbol == '\0' || is_space (symbol))
    return FALSE;

  if (g_str_has_prefix (symbol, "KEY_"))
    return FALSE;

  return g_utf8_strlen (symbol, -1) == 1;
}


static int
find_symbol (const char * const *symbols, guint n, const char *symbol)
{
  for (guint i = 0; i < n; i++) {
    if (g_strcmp0 (symbols[i], symbol) == 0)
      return i;
  }
  return -1;
}


/* The slot that types @symbol, kept or new */
static int
find_slot (const PosPurposeSlot *slots, guint n_slots, const char * const *symbols,
           const char *symbol)
{
  for (guint i = 0; i < n_slots; i++) {
    const char *s = slots[i].keep >= 0 ? symbols[slots[i].keep] : slots[i].symbol;

    if (g_strcmp0 (s, symbol) == 0)
      return i;
  }
  return -1;
}


static void
insert_slot (PosPurposeSlot *slots, guint *n_slots, guint pos, const char *symbol, double width)
{
  g_assert (pos <= *n_slots);

  memmove (&slots[pos + 1], &slots[pos], (*n_slots - pos) * sizeof (PosPurposeSlot));
  slots[pos] = (PosPurposeSlot) { .keep = -1, .symbol = symbol, .width = width };
  (*n_slots)++;
}


static void
replace_slot (PosPurposeSlot *slot, const char *symbol)
{
  slot->keep = -1;
  slot->symbol = symbol;
}


/* Make room for a new key by narrowing the space bar */
static gboolean
take_from_space (PosPurposeSlot *space, double width)
{
  if (space->width - width < POS_PURPOSE_MIN_SPACE_WIDTH)
    return FALSE;

  space->width -= width;
  return TRUE;
}


/**
 * pos_purpose_plan_row:
 * @keys: The purpose keys wanted
 * @symbols: The symbols of the row's keys (%NULL for keys without one)
 * @widths: The widths of the row's keys in key units
 * @n: The number of keys in the row
 * @slots: (out caller-allocates): Room for at least @n + 3 slots
 *
 * Plans a layout's bottom row for @keys. Only the row with the space
 * bar is changed; the row's total width stays the same, new keys take
 * their room from the space bar and the space bar never gets narrower
 * than %POS_PURPOSE_MIN_SPACE_WIDTH. Email puts `@` left of the space
 * bar and makes sure there is a `.`; URL puts `/` left of the space
 * bar, makes sure there is a `.` and adds a `.com` key after it.
 *
 * Returns: The number of slots used
 */
guint
pos_purpose_plan_row (PosPurposeKeys       keys,
                      const char * const  *symbols,
                      const double        *widths,
                      guint                n,
                      PosPurposeSlot      *slots)
{
  const char *left_symbol;
  guint n_slots = n;
  int space, dot;

  g_return_val_if_fail (n == 0 || (symbols != NULL && widths != NULL), 0);
  g_return_val_if_fail (slots != NULL, 0);

  for (guint i = 0; i < n; i++)
    slots[i] = (PosPurposeSlot) { .keep = i, .symbol = NULL, .width = widths[i] };

  space = find_symbol (symbols, n, " ");
  if (keys == POS_PURPOSE_KEYS_TEXT || space < 0)
    return n_slots;

  left_symbol = keys == POS_PURPOSE_KEYS_EMAIL ? "@" : "/";

  /* `@` or `/` left of the space bar */
  if (find_symbol (symbols, n, left_symbol) < 0) {
    if (space > 0 && is_char_key (symbols[space - 1])) {
      replace_slot (&slots[space - 1], left_symbol);
    } else if (take_from_space (&slots[space], 1.0)) {
      insert_slot (slots, &n_slots, space, left_symbol, 1.0);
      space++;
    }
  }

  /* A `.` right of the space bar unless the row has one */
  dot = find_slot (slots, n_slots, symbols, ".");
  if (dot >= 0) {
    /* already there */
  } else if (space + 1 < n_slots && slots[space + 1].keep >= 0 &&
             is_char_key (symbols[slots[space + 1].keep])) {
    replace_slot (&slots[space + 1], ".");
    dot = space + 1;
  } else if (take_from_space (&slots[space], 1.0)) {
    insert_slot (slots, &n_slots, space + 1, ".", 1.0);
    dot = space + 1;
  }

  if (keys == POS_PURPOSE_KEYS_URL && dot >= 0 &&
      take_from_space (&slots[space], DOT_COM_WIDTH)) {
    insert_slot (slots, &n_slots, dot + 1, POS_PURPOSE_SYMBOL_DOT_COM, DOT_COM_WIDTH);
  }

  return n_slots;
}
