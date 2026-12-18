# Copyright 2026 PartialLaugh - https://github.com/NoPaycheque/SC-MineLink
# SPDX-License-Identifier: Apache-2.0   (see LICENSE and NOTICE)
"""Corrections and number parsing for OCR'd screen text (the game's fonts are stylised, so Windows OCR
misreads digits in consistent ways).

Both screen readers - mining.py (the mining HUD) and wallet.py (the mobiGlas) - correct misreads with the
tables and helpers here, so a misread fixed once is fixed for both (review finding R2):

* the HUD's slashed zero comes back as ø, e, O or o, and a thin 1 / 8 as I, L, | or B  -> fix_digits, SCU_DIGITS;
* thousands separators are read as ',' or '.' - or, in the mobiGlas, as spaces  -> GROUPED, num, scu_amount;
* fee amounts turn '4.8' into '4.BH' (8 as B, K as H)  -> fee_digits; prices turn 0 into O/o  -> zeros_for_letters.

No game-state or protocol knowledge lives here: pure text in, corrected text or numbers out.
"""
from __future__ import annotations

import re

# A thousands group: 1-3 digits, then one or more ',' / '.' followed by exactly 3 digits, not inside a
# longer number. Shared by the mining HUD's masses and the mobiGlas balance.
GROUPED = re.compile(r"(?<![\d.,])(\d{1,3}(?:[,.]\d{3})+)(?![\d]|[.,]\d)")

# The HUD's slashed zero and thin 1 / 8, as the OCR reads them inside cargo amounts.
SCU_DIGITS = str.maketrans("ØOEIL|B", "0001118")


def fix_digits(s: str) -> str:
    """The HUD font's zero is slashed: the OCR reads it as ø, e, O or o. Inside numbers only."""
    s = re.sub(r"(?<![A-Za-z])([\døØeEOo])\.\s+(\d)", r"\1.\2", s)       # "e. 13" -> "e.13"
    return re.sub(r"(?<=[\d.,])[øØeEOo]|(?<![A-Za-z])[øØeEOo](?=[\d.,]*\d)", "0", s)


def num(s: str) -> float | None:
    """The first number on a scanned line. A thousands separator (read as ',' or '.') is stripped,
    so '9,850' and '9.850' both give 9850; plain decimals like '9.85' pass through unchanged."""
    s = fix_digits(s or "")
    m = GROUPED.search(s)
    if m:
        return float(re.sub(r"[,.]", "", m.group(1)))
    m = re.search(r"\d+(?:[.,]\d+)?", s)
    return float(m.group().replace(",", ".")) if m else None


def scu_amount(s: str) -> float:
    """An SCU amount with the HUD's misread letters translated back: a thousands separator (',' or '.') is
    stripped, so '1,234' and '1.234' both give 1234; plain decimals like '12,5' / '12.5' give 12.5. The same
    grouping normalisation num() does - translating first would otherwise turn '1,234' into 1.234."""
    t = s.translate(SCU_DIGITS)
    m = GROUPED.search(t)
    if m:
        return float(re.sub(r"[,.]", "", m.group(1)))
    return float(t.replace(",", "."))


def fee_digits(s: str) -> str:
    """Correct letters the OCR read inside a fee / price amount: an 8 comes back as B, and a dash between
    digits is a misread dot ('4-BH' becomes '4.8H', which is 4.8 thousand)."""
    s = re.sub(r"(?<=[\d.\-])B", "8", s)
    return re.sub(r"(?<=\d)-(?=\d)", ".", s)


def zeros_for_letters(s: str) -> str:
    """O/o the OCR read for a zero (mobiGlas prices: 'AUTO O' is 'AUTO 0')."""
    return s.replace("O", "0").replace("o", "0")