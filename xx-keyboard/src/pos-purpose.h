/*
 * Copyright (C) 2026 The XX-Phone Developers
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * xx-keyboard: what the keyboard shows and does for a text-input
 * purpose and hint (zwp_input_method_v2 content_type). Pure functions,
 * no widgets, so the mapping can be tested headless.
 */

#pragma once

#include "pos-enums.h"

#include <glib.h>

G_BEGIN_DECLS

/**
 * PosPurposeKeys:
 * @POS_PURPOSE_KEYS_TEXT: the layout's own bottom row
 * @POS_PURPOSE_KEYS_EMAIL: `@` and `.` beside the space bar
 * @POS_PURPOSE_KEYS_URL: `/`, `.` and a `.com` key beside the space bar
 *
 * Which keys a language layout's bottom row carries.
 */
typedef enum {
  POS_PURPOSE_KEYS_TEXT = 0,
  POS_PURPOSE_KEYS_EMAIL,
  POS_PURPOSE_KEYS_URL,
} PosPurposeKeys;

/**
 * PosPurposeSurface:
 * @POS_PURPOSE_SURFACE_LAYOUT: a language layout
 * @POS_PURPOSE_SURFACE_KEYPAD: the digits pad
 * @POS_PURPOSE_SURFACE_TERMINAL: the terminal layout and its shortcuts bar
 */
typedef enum {
  POS_PURPOSE_SURFACE_LAYOUT = 0,
  POS_PURPOSE_SURFACE_KEYPAD,
  POS_PURPOSE_SURFACE_TERMINAL,
} PosPurposeSurface;

/**
 * PosPurposeInfo:
 * @surface: which kind of layout to show
 * @layer: the layer to start on (language layouts only)
 * @keys: the bottom-row keys (language layouts only)
 * @keypad_decimal: show the keypad's decimal separator
 * @keypad_symbols: show the keypad's symbols (+, *, #)
 * @keypad_letters: show the letters under the keypad's digits
 * @sensitive: the text must not be completed, learnt or remembered
 * @complete: word completion may run
 * @glide: glide (swipe) typing may run
 */
typedef struct {
  PosPurposeSurface surface;
  PosOskWidgetLayer layer;
  PosPurposeKeys    keys;
  gboolean          keypad_decimal;
  gboolean          keypad_symbols;
  gboolean          keypad_letters;
  gboolean          sensitive;
  gboolean          complete;
  gboolean          glide;
} PosPurposeInfo;

#define POS_PURPOSE_SYMBOL_DOT_COM ".com"
/* Narrowest a space bar may get when purpose keys are added, in key units */
#define POS_PURPOSE_MIN_SPACE_WIDTH 2.0

gboolean pos_purpose_is_sensitive (PosInputMethodPurpose purpose, PosInputMethodHint hint);
void     pos_purpose_get_info     (PosInputMethodPurpose purpose,
                                   PosInputMethodHint    hint,
                                   PosPurposeInfo       *info);

/**
 * PosPurposeSlot:
 * @keep: index of the original key to keep here, or -1 for a new key
 * @symbol: the new key's symbol (when @keep is -1)
 * @width: the slot's width in key units
 *
 * One key of a planned bottom row.
 */
typedef struct {
  int         keep;
  const char *symbol;
  double      width;
} PosPurposeSlot;

guint    pos_purpose_plan_row     (PosPurposeKeys       keys,
                                   const char * const  *symbols,
                                   const double        *widths,
                                   guint                n,
                                   PosPurposeSlot      *slots);

G_END_DECLS
