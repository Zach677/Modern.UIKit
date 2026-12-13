#!/usr/bin/env python3
"""Validate Localizable, InfoPlist, and AppShortcuts xcstrings files for release readiness.

Checks per catalog:
  1. Entry hygiene: no stale entries, no empty values, state == 'translated',
     source values mirror keys (Localizable.xcstrings only).
  2. Locale coverage: every key covers the locales already used by the catalog
     plus any locale passed via --require-locale.
  3. Placeholder and printf format consistency across locales:
     - Localizable.xcstrings: C99 / Apple Foundation printf specifiers on
       interpolated and explicit format keys, plus ${param} placeholder matching.
     - AppShortcuts.xcstrings: stringSet entries with matching ${param}
       placeholders on every phrase.
  4. Source cross-reference (Localizable.xcstrings only): every catalog key is
     referenced from the owning target's Swift sources, and every localized
     reference in those sources exists in the catalog.

The owning target of `<Target>/Resources/Localizable.xcstrings` is `<Target>/`.
`InfoPlist.xcstrings` skips source mirror, placeholder checks, and Swift source
cross-reference. `AppShortcuts.xcstrings` skips source mirror and Swift source
cross-reference. Keys built from variables at runtime are invisible to the
cross-reference; if one ever appears, register it with an explicit literal
alongside the dynamic call site.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

EXCLUDE_DIR_NAMES = {
    "Vendor",
    "build",
    ".build",
    "DerivedData",
    ".DerivedData",
    "Pods",
    "Carthage",
    ".git",
}

DEFAULT_SOURCE_LANGUAGE = "en"
CATALOG_NAMES = ("Localizable.xcstrings", "InfoPlist.xcstrings", "AppShortcuts.xcstrings")
PLACEHOLDER = "\ufffc"

SWIFT_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "0": "\0",
    '"': '"',
    "'": "'",
    "\\": "\\",
}

APP_INTENT_PLACEHOLDER_RE = re.compile(r"\$\{[^}]+\}")

# Valid C99 / Apple Foundation printf conversion specifier (excluding `%%`).
_PRINTF_PREFIX = (
    r"%(?:(?P<pos>[1-9]\d*)\$)?"
    r"(?P<flags>[-+ #0']*)"
    r"(?P<width>\d+|\*(?:[1-9]\d*\$)?)?"
    r"(?:\.(?P<prec>\d+|\*(?:[1-9]\d*\$)?)?)?"
)
_PRINTF_LENGTH_CONV = (
    r"(?P<length_conv>"
    r"[@pSCDUO]"
    r"|l?[sc]"
    r"|(?:hh|h|ll|l|q|z|t|j)?[diuoxX]"
    r"|[lL]?[fFeEgGaA]"
    r")"
)
PRINTF_SPEC_RE = re.compile(_PRINTF_PREFIX + _PRINTF_LENGTH_CONV, re.ASCII)

_VALID_PRINTF_UNGROUPED = (
    r"%(?:[1-9]\d*\$)?"
    r"[-+ #0']*"
    r"(?:\d+|\*(?:[1-9]\d*\$)?)?"
    r"(?:\.(?:\d+|\*(?:[1-9]\d*\$)?)?)?"
    r"(?:[@pSCDUO]|l?[sc]|(?:hh|h|ll|l|q|z|t|j)?[diuoxX]|[lL]?[fFeEgGaA])"
)
VALID_PRINTF_SPECIFIER_RE = re.compile(_VALID_PRINTF_UNGROUPED, re.ASCII)
SKELETON_TOKEN_RE = re.compile(r"%%|" + _VALID_PRINTF_UNGROUPED + r"|\$\{[^}]+\}", re.ASCII)

_DASH_ONLY_FLAGS = frozenset("-")
_SIGNED_INT_FLAGS = frozenset("-+ 0'")
_UNSIGNED_DEC_FLAGS = frozenset("-0'")
_UNSIGNED_BASE_FLAGS = frozenset("-#0")
_FLOAT_FLAGS = frozenset("-+ #0'")


def _valid_flags_for_conv(flags: str, conv: str) -> bool:
    flag_set = set(flags)
    if conv in ("@", "p", "S", "C", "s", "c"):
        return flag_set.issubset(_DASH_ONLY_FLAGS)
    if conv in ("d", "i", "D"):
        return flag_set.issubset(_SIGNED_INT_FLAGS)
    if conv in ("u", "U"):
        return flag_set.issubset(_UNSIGNED_DEC_FLAGS)
    if conv in ("o", "O", "x", "X"):
        return flag_set.issubset(_UNSIGNED_BASE_FLAGS)
    if conv in ("f", "F", "e", "E", "g", "G", "a", "A"):
        return flag_set.issubset(_FLOAT_FLAGS)
    return False

FORMAT_WRAPPER_BEFORE_RE = re.compile(
    r"(?:\b(?:NS)?String\(\s*format\s*:|\blocalizedStringWithFormat\()\s*$"
)

LOCALIZED_CALL_RE = re.compile(
    r"""
    (?P<string_localized>\bString\(\s*localized\s*:\s*)(?="(?!""))
    |(?P<ns_localized_string>\bNSLocalizedString\(\s*)(?="(?!""))
    |(?P<localized_string_resource>\bLocalizedStringResource\(\s*)(?="(?!""))
    |(?P<localized_string_resource_binding>:\s*LocalizedStringResource\??\s*=\s*)(?="(?!""))
    |(?P<app_intent>
        \bIntentDialog\(\s*
        |\bIntentDescription\(\s*
        |\bSummary\(\s*
        |\b(?:resultValueName|shortTitle)\s*:\s*
    )(?="(?!""))
    """,
    re.VERBOSE,
)
PARAMETER_ATTR_RE = re.compile(r"@Parameter\s*\(")
PARAMETER_TITLE_RE = re.compile(r'\btitle\s*:\s*(?="(?!""))')


def iter_xcstrings(root: Path):
    for name in CATALOG_NAMES:
        for path in sorted(root.rglob(name)):
            if any(part in EXCLUDE_DIR_NAMES for part in path.parts):
                continue
            yield path


def is_info_plist(path: Path) -> bool:
    return path.name == "InfoPlist.xcstrings"


def is_app_shortcuts(path: Path) -> bool:
    return path.name == "AppShortcuts.xcstrings"


def _scan_swift_string_end(text: str, start: int) -> int:
    """Return index immediately after a single-line Swift string literal starting at `start`."""
    i = start + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            if i + 1 < n and text[i + 1] == "(":
                i = _scan_balanced_parens_end(text, i + 1)
                continue
            i += 2
            continue
        if ch == '"':
            return i + 1
        i += 1
    return n


def _scan_multiline_string_end(text: str, start: int) -> int:
    """Return index immediately after a Swift triple-quoted string starting at `start`."""
    i = start + 3
    n = len(text)
    while i < n:
        if text[i] == "\\":
            if i + 1 < n and text[i + 1] == "(":
                i = _scan_balanced_parens_end(text, i + 1)
                continue
            i += 2
            continue
        if text.startswith('"""', i):
            return i + 3
        i += 1
    return n


def _scan_balanced_parens_end(text: str, open_paren: int) -> int:
    """Return index immediately after the ')' matching '(' at `open_paren`."""
    depth = 1
    i = open_paren + 1
    n = len(text)
    while i < n and depth > 0:
        if text.startswith('"""', i):
            i = _scan_multiline_string_end(text, i)
            continue
        ch = text[i]
        if ch == '"':
            i = _scan_swift_string_end(text, i)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        i += 1
    return i


def strip_swift_comments(text: str) -> str:
    """Replace Swift // and nested /* ... */ comments with spaces while keeping strings intact."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text.startswith('"""', i):
            end = _scan_multiline_string_end(text, i)
            out.append(text[i:end])
            i = end
            continue
        if text[i] == '"':
            end = _scan_swift_string_end(text, i)
            out.append(text[i:end])
            i = end
            continue
        if text.startswith("//", i):
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if text.startswith("/*", i):
            depth = 1
            out.append("  ")
            i += 2
            while i < n and depth > 0:
                if text.startswith("/*", i):
                    depth += 1
                    out.append("  ")
                    i += 2
                elif text.startswith("*/", i):
                    depth -= 1
                    out.append("  ")
                    i += 2
                else:
                    out.append("\n" if text[i] == "\n" else " ")
                    i += 1
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def parse_swift_string_literal(text: str, quote_index: int) -> tuple[str, bool, int]:
    """Parse a single-line Swift string literal at `quote_index`.

    Returns `(unescaped_text, has_interpolation, end_index)`.
    Each `\\(...)` interpolation becomes `PLACEHOLDER`.
    """
    result: list[str] = []
    has_interpolation = False
    i = quote_index + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            return "".join(result), has_interpolation, i + 1
        if ch == "\\" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "(":
                has_interpolation = True
                i = _scan_balanced_parens_end(text, i + 1)
                result.append(PLACEHOLDER)
                continue
            if nxt == "u" and i + 2 < n and text[i + 2] == "{":
                close = text.find("}", i + 3)
                if close != -1:
                    try:
                        result.append(chr(int(text[i + 3 : close], 16)))
                        i = close + 1
                        continue
                    except ValueError:
                        pass
            replacement = SWIFT_ESCAPES.get(nxt)
            if replacement is not None:
                result.append(replacement)
                i += 2
                continue
        result.append(ch)
        i += 1
    return "".join(result), has_interpolation, n


def unescape_swift_literal(literal: str) -> str:
    value, _, _ = parse_swift_string_literal(f'"{literal}"', 0)
    return value


def _is_valid_printf_match(text: str, match: re.Match[str]) -> bool:
    flags = match.group("flags")
    length_conv = match.group("length_conv")
    if not _valid_flags_for_conv(flags, length_conv[-1]):
        return False
    # Reject English prose like "100% free" (`% f`) or "50% discount" (`% d`),
    # where a bare space flag precedes an ASCII word rather than a specifier.
    if (
        " " in flags
        and match.group("pos") is None
        and match.group("width") is None
        and match.group("prec") is None
        and len(length_conv) == 1
        and match.end() < len(text)
        and text[match.end()].isascii()
        and text[match.end()].isalpha()
    ):
        return False
    return True


def key_skeleton(key: str) -> str:
    def replace(match: re.Match[str]) -> str:
        token = match.group(0)
        if token == "%%":
            return "%"
        if token.startswith("${"):
            return PLACEHOLDER
        spec = PRINTF_SPEC_RE.match(key, match.start())
        if spec and spec.end() == match.end() and _is_valid_printf_match(key, spec):
            return PLACEHOLDER
        return token

    return SKELETON_TOKEN_RE.sub(replace, key)


def _canonical_specifier_type(length_conv: str) -> tuple[str, str]:
    conv = length_conv[-1]
    length = length_conv[:-1]
    if conv == "@":
        return ("object", "")
    if conv == "p":
        return ("pointer", "")
    if conv == "S":
        return ("unichar_string", "")
    if conv == "C":
        return ("unichar", "")
    if conv == "s":
        return ("wide_string" if length == "l" else "c_string", "")
    if conv == "c":
        return ("wide_char" if length == "l" else "char", "")
    if conv == "D":
        return ("signed_int", "l")
    if conv in ("U", "O"):
        return ("unsigned_int", "l")
    if conv in ("d", "i"):
        norm = "ll" if length == "q" else length
        return ("signed_int", norm)
    if conv in ("u", "o", "x", "X"):
        norm = "ll" if length == "q" else length
        return ("unsigned_int", norm)
    if conv in ("f", "F", "e", "E", "g", "G", "a", "A"):
        return ("float", "L" if length == "L" else "")
    return ("unknown", length_conv)


def _format_type_label(slot_type: tuple[str, str]) -> str:
    kind, length = slot_type
    return f"{kind}({length})" if length else kind


def parse_format_specifiers(text: str) -> tuple[dict[int, tuple[str, str]], list[str]]:
    """Parse C99 / Apple Foundation printf specifiers in `text`.

    Returns `(slots, errors)` where `slots` maps 1-based argument index to
    canonical `(kind, length)` type. Same-type positional reuse is allowed.
    """
    slots: dict[int, tuple[str, str]] = {}
    errors: list[str] = []
    has_positional = False
    has_non_positional = False
    next_index = 1

    def record_slot(pos_str: str | None, slot_type: tuple[str, str]) -> None:
        nonlocal has_positional, has_non_positional, next_index
        if pos_str is not None:
            has_positional = True
            index = int(pos_str)
        else:
            has_non_positional = True
            index = next_index
            next_index += 1

        existing = slots.get(index)
        if existing is not None and existing != slot_type:
            errors.append(
                f"conflicting types for argument %{index}$: "
                f"{_format_type_label(existing)} vs {_format_type_label(slot_type)}"
            )
        else:
            slots[index] = slot_type

    i = 0
    n = len(text)
    while i < n:
        if text[i] != "%":
            i += 1
            continue
        if text.startswith("%%", i):
            i += 2
            continue
        match = PRINTF_SPEC_RE.match(text, i)
        if not match or not _is_valid_printf_match(text, match):
            snippet = text[i : min(n, i + 12)]
            errors.append(f"malformed or unescaped '%' near {snippet!r} (use '%%' for literal '%')")
            i += 1
            continue

        width = match.group("width")
        if width and width.startswith("*"):
            width_pos = width[1:-1] if width.endswith("$") else None
            record_slot(width_pos, ("signed_int", ""))

        prec = match.group("prec")
        if prec and prec.startswith("*"):
            prec_pos = prec[1:-1] if prec.endswith("$") else None
            record_slot(prec_pos, ("signed_int", ""))

        conv_type = _canonical_specifier_type(match.group("length_conv"))
        record_slot(match.group("pos"), conv_type)
        i = match.end()

    if has_positional and has_non_positional:
        errors.append("cannot mix positional (%N$) and non-positional format specifiers")

    return slots, errors


def check_contiguous_slots(slots: dict[int, tuple[str, str]]) -> list[str]:
    if not slots:
        return []
    max_pos = max(slots)
    if len(slots) == max_pos:
        return []
    first_missing = 1
    while first_missing in slots:
        first_missing += 1
    return [
        f"non-contiguous positional format specifiers "
        f"(first missing %{first_missing}$, max %{max_pos}$, count {len(slots)})"
    ]


def validate_format_value(
    value: str,
    key_slots: dict[int, tuple[str, str]],
    *,
    allow_omit_int_slot: bool = False,
) -> list[str]:
    slots, errors = parse_format_specifiers(value)
    if errors:
        return errors

    for pos in sorted(slots):
        if pos not in key_slots:
            errors.append(f"out-of-range format specifier %{pos}$ (key defines {len(key_slots)} slot(s))")
        elif slots[pos] != key_slots[pos]:
            errors.append(
                f"format specifier %{pos}$ type mismatch: "
                f"got {_format_type_label(slots[pos])}, expected {_format_type_label(key_slots[pos])}"
            )

    for pos in sorted(set(key_slots) - set(slots)):
        if allow_omit_int_slot and key_slots[pos][0] in ("signed_int", "unsigned_int"):
            continue
        errors.append(
            f"missing format specifier %{pos}$ (expected {_format_type_label(key_slots[pos])})"
        )

    return errors


def iter_string_units(
    localization: dict,
    path: tuple[tuple[str, str], ...] = (),
    in_substitution: bool = False,
) -> list[tuple[dict, tuple[tuple[str, str], ...], bool]]:
    """Return `(stringUnit, variation_path, in_substitution)` tuples for all nested entries."""
    units: list[tuple[dict, tuple[tuple[str, str], ...], bool]] = []
    node_has_sub = isinstance(localization.get("substitutions"), dict) and bool(localization["substitutions"])
    if isinstance(localization.get("stringUnit"), dict):
        units.append((localization["stringUnit"], path, in_substitution or node_has_sub))
    for var_kind, cases in (localization.get("variations") or {}).items():
        if not isinstance(cases, dict):
            continue
        for case_name, case in cases.items():
            if isinstance(case, dict):
                units.extend(iter_string_units(case, path + ((var_kind, case_name),), in_substitution))
    for sub in (localization.get("substitutions") or {}).values():
        if isinstance(sub, dict):
            units.extend(iter_string_units(sub, path, True))
    return units


def string_units(localization: dict) -> list[dict]:
    """Return the stringUnit of a localization, plus each variation and substitution unit."""
    return [unit for unit, _, _ in iter_string_units(localization)]


def target_scope(catalog_path: Path, root: Path) -> Path:
    if catalog_path.parent.name == "Resources" and catalog_path.parent.parent != root:
        return catalog_path.parent.parent
    return root


def _extract_parameter_titles(text: str) -> list[tuple[str, bool]]:
    results: list[tuple[str, bool]] = []
    for match in PARAMETER_ATTR_RE.finditer(text):
        open_paren = match.end() - 1
        end = _scan_balanced_parens_end(text, open_paren)
        inner_start = open_paren + 1
        inner_end = max(inner_start, end - 1)
        depth = 0
        i = inner_start
        while i < inner_end:
            if text.startswith('"""', i):
                i = _scan_multiline_string_end(text, i)
                continue
            ch = text[i]
            if ch == '"':
                i = _scan_swift_string_end(text, i)
                continue
            if ch in "([{":
                depth += 1
                i += 1
                continue
            if ch in ")]}":
                depth = max(0, depth - 1)
                i += 1
                continue
            if depth == 0:
                title_match = PARAMETER_TITLE_RE.match(text, i)
                if title_match and title_match.end() < inner_end:
                    value, has_interp, lit_end = parse_swift_string_literal(text, title_match.end())
                    results.append((value, has_interp))
                    i = lit_end
                    continue
            i += 1
    return results


def scan_swift_references(scope: Path) -> tuple[set[str], set[str], dict[str, str]]:
    """Scan Swift files under `scope` for localized string references.

    Returns `(exact_keys, format_exact_keys, interpolated_skeletons)` where
    `interpolated_skeletons` maps skeleton -> display representation.
    """
    exact_keys: set[str] = set()
    format_exact_keys: set[str] = set()
    interpolated_skeletons: dict[str, str] = {}

    for swift_file in sorted(scope.rglob("*.swift")):
        if any(part in EXCLUDE_DIR_NAMES for part in swift_file.parts):
            continue
        cleaned = _mask_multiline_strings(strip_swift_comments(swift_file.read_text(encoding="utf-8")))

        for match in LOCALIZED_CALL_RE.finditer(cleaned):
            value, has_interp, _ = parse_swift_string_literal(cleaned, match.end())
            if has_interp:
                interpolated_skeletons.setdefault(value, value)
                continue

            exact_keys.add(value)
            kind = match.lastgroup
            if kind in ("string_localized", "ns_localized_string", "localized_string_resource"):
                if FORMAT_WRAPPER_BEFORE_RE.search(cleaned[: match.start()]):
                    format_exact_keys.add(value)
                elif kind == "ns_localized_string" and _has_valid_printf_specifier(value):
                    format_exact_keys.add(value)

        for value, has_interp in _extract_parameter_titles(cleaned):
            if has_interp:
                interpolated_skeletons.setdefault(value, value)
            else:
                exact_keys.add(value)

    return exact_keys, format_exact_keys, interpolated_skeletons


def _mask_multiline_strings(text: str) -> str:
    """Replace triple-quoted Swift string bodies with spaces so embedded examples are not scanned."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text.startswith('"""', i):
            end = _scan_multiline_string_end(text, i)
            out.append("".join("\n" if ch == "\n" else " " for ch in text[i:end]))
            i = end
            continue
        if text[i] == '"':
            end = _scan_swift_string_end(text, i)
            out.append(text[i:end])
            i = end
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _has_valid_printf_specifier(text: str) -> bool:
    stripped = text.replace("%%", "")
    for match in PRINTF_SPEC_RE.finditer(stripped):
        if _is_valid_printf_match(stripped, match):
            return True
    return False


def referenced_keys(scope: Path) -> set[str]:
    exact_keys, _, interpolated_skeletons = scan_swift_references(scope)
    return exact_keys | set(interpolated_skeletons)


def discover_locales(strings: dict) -> set[str]:
    locales: set[str] = set()
    for entry in strings.values():
        if not isinstance(entry, dict):
            continue
        localizations = entry.get("localizations")
        if isinstance(localizations, dict):
            locales.update(localizations.keys())
    return locales


def _validate_intent_placeholders(key: str, locale: str, value: str, key_placeholders: set[str]) -> list[str]:
    value_placeholders = set(APP_INTENT_PLACEHOLDER_RE.findall(value))
    if value_placeholders != key_placeholders:
        return [
            f"{key!r}: {locale} placeholder mismatch "
            f"(got {sorted(value_placeholders)}, expected {sorted(key_placeholders)})"
        ]
    return []


def validate_entry(
    key: str,
    entry: dict,
    source_lang: str,
    required_locales: set[str],
    *,
    mirror_source_key: bool = True,
    check_printf: bool = False,
    check_intent_placeholders: bool = True,
    allow_string_set: bool = False,
) -> list[str]:
    errors: list[str] = []

    if not isinstance(entry, dict):
        errors.append(f"{key!r}: entry is not an object")
        return errors

    if entry.get("extractionState") == "stale":
        errors.append(f"{key!r}: stale entry present (run `mise strip-xcstrings`)")

    localizations = entry.get("localizations")
    if not isinstance(localizations, dict) or not localizations:
        errors.append(f"{key!r}: missing localizations block")
        return errors

    key_slots: dict[int, tuple[str, str]] | None = None
    if check_printf:
        parsed_key_slots, key_fmt_errors = parse_format_specifiers(key)
        key_fmt_errors.extend(check_contiguous_slots(parsed_key_slots))
        if key_fmt_errors:
            for err in key_fmt_errors:
                errors.append(f"{key!r}: invalid format key: {err}")
        else:
            key_slots = parsed_key_slots

    key_intent_placeholders = (
        set(APP_INTENT_PLACEHOLDER_RE.findall(key)) if check_intent_placeholders else set()
    )

    for locale in sorted(required_locales):
        loc = localizations.get(locale)
        if not isinstance(loc, dict):
            errors.append(f"{key!r}: missing {locale} localization")
            continue

        if allow_string_set and "stringSet" in loc:
            string_set = loc.get("stringSet")
            if not isinstance(string_set, dict):
                errors.append(f"{key!r}: {locale} stringSet is not an object")
                continue
            state = string_set.get("state")
            if state != "translated":
                errors.append(
                    f"{key!r}: {locale} state is {state!r}, expected 'translated'"
                )
            values = string_set.get("values")
            if not isinstance(values, list) or not values:
                errors.append(f"{key!r}: {locale} stringSet values must be a non-empty list")
                continue
            for idx, phrase in enumerate(values):
                if not isinstance(phrase, str) or not phrase:
                    errors.append(f"{key!r}: {locale} stringSet value[{idx}] is empty")
                    continue
                if check_intent_placeholders:
                    phrase_placeholders = set(APP_INTENT_PLACEHOLDER_RE.findall(phrase))
                    if phrase_placeholders != key_intent_placeholders:
                        errors.append(
                            f"{key!r}: {locale} stringSet value[{idx}] placeholder mismatch "
                            f"(got {sorted(phrase_placeholders)}, expected {sorted(key_intent_placeholders)})"
                        )
            continue

        unit_entries = iter_string_units(loc)
        if not unit_entries:
            missing_kind = "stringSet or stringUnit" if allow_string_set else "stringUnit"
            errors.append(f"{key!r}: {locale} has no {missing_kind}")
            continue

        top_unit = loc.get("stringUnit")
        check_mirror = (
            mirror_source_key
            and locale == source_lang
            and isinstance(top_unit, dict)
            and "variations" not in loc
            and "substitutions" not in loc
        )

        for string_unit, var_path, unit_in_sub in unit_entries:
            value = string_unit.get("value")
            state = string_unit.get("state")

            if not isinstance(value, str) or not value:
                errors.append(f"{key!r}: {locale} value is empty")
            else:
                if check_mirror and string_unit is top_unit and value != key:
                    errors.append(
                        f"{key!r}: {locale} value does not mirror the key "
                        f"(got {value!r}; run `mise strip-xcstrings`)"
                    )

                if not unit_in_sub:
                    if check_printf:
                        allow_omit_int = any(
                            kind == "plural" and case in ("zero", "one")
                            for kind, case in var_path
                        )
                        if key_slots is not None:
                            for err in validate_format_value(
                                value, key_slots, allow_omit_int_slot=allow_omit_int
                            ):
                                errors.append(f"{key!r}: {locale}: {err}")
                        else:
                            _, loc_fmt_errors = parse_format_specifiers(value)
                            for err in loc_fmt_errors:
                                errors.append(f"{key!r}: {locale}: {err}")

                    if check_intent_placeholders:
                        errors.extend(
                            _validate_intent_placeholders(key, locale, value, key_intent_placeholders)
                        )

            if state != "translated":
                errors.append(
                    f"{key!r}: {locale} state is {state!r}, expected 'translated'"
                )

    return errors


def validate_file(path: Path, root: Path, extra_locales: set[str]) -> list[str]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"{path}: invalid JSON ({exc})"]

    strings = doc.get("strings")
    if not isinstance(strings, dict):
        return [f"{path}: missing or malformed `strings` object"]

    source_lang = doc.get("sourceLanguage") or DEFAULT_SOURCE_LANGUAGE
    required_locales = discover_locales(strings)
    required_locales.add(source_lang)
    required_locales.update(extra_locales)

    info_plist = is_info_plist(path)
    app_shortcuts = is_app_shortcuts(path)

    exact_keys: set[str] = set()
    format_exact_keys: set[str] = set()
    interpolated_skeletons: dict[str, str] = {}
    scope: Path | None = None

    if not info_plist and not app_shortcuts:
        scope = target_scope(path, root)
        exact_keys, format_exact_keys, interpolated_skeletons = scan_swift_references(scope)

    errors: list[str] = []
    for key, entry in strings.items():
        if info_plist:
            check_printf = False
            check_intent_placeholders = False
            mirror_source_key = False
            allow_string_set = False
        elif app_shortcuts:
            check_printf = False
            check_intent_placeholders = True
            mirror_source_key = False
            allow_string_set = True
        else:
            mirror_source_key = True
            allow_string_set = False
            check_intent_placeholders = True
            is_interpolated = key_skeleton(key) in interpolated_skeletons
            has_intent_placeholders = bool(APP_INTENT_PLACEHOLDER_RE.search(key))
            has_printf_spec = _has_valid_printf_specifier(key)
            check_printf = (key in format_exact_keys) or (
                is_interpolated and not (has_intent_placeholders and not has_printf_spec)
            )

        for err in validate_entry(
            key,
            entry,
            source_lang,
            required_locales,
            mirror_source_key=mirror_source_key,
            check_printf=check_printf,
            check_intent_placeholders=check_intent_placeholders,
            allow_string_set=allow_string_set,
        ):
            errors.append(f"{path}: {err}")

    if info_plist or app_shortcuts:
        return errors

    catalog_keys = set(strings.keys())
    catalog_skeletons = {key_skeleton(key) for key in catalog_keys}

    for key in sorted(
        k
        for k in catalog_keys
        if k not in exact_keys and key_skeleton(k) not in interpolated_skeletons
    ):
        errors.append(
            f"{path}: {key!r}: orphaned key (no localized string reference under {scope})"
        )
    for key in sorted(k for k in exact_keys if k not in catalog_keys):
        errors.append(
            f"{path}: {key!r}: referenced under {scope} but missing from the catalog"
        )
    for skeleton in sorted(s for s in interpolated_skeletons if s not in catalog_skeletons):
        errors.append(
            f"{path}: {interpolated_skeletons[skeleton]!r}: referenced under {scope} "
            "but missing from the catalog"
        )

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=".", help="repository root")
    parser.add_argument(
        "--require-locale",
        action="append",
        default=[],
        metavar="LOCALE",
        help="locale every key must cover, in addition to locales already "
        "used by the catalog (repeatable)",
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()
    if not root.exists():
        print(f"[!] path does not exist: {root}", file=sys.stderr)
        return 1

    files = list(iter_xcstrings(root))
    if not files:
        print(
            "[!] no Localizable.xcstrings, InfoPlist.xcstrings, or "
            f"AppShortcuts.xcstrings found under {root}"
        )
        return 0

    extra_locales = set(args.require_locale)
    all_errors: list[str] = []
    for path in files:
        file_errors = validate_file(path, root, extra_locales)
        if file_errors:
            all_errors.extend(file_errors)
            print(f"[fail] {path} ({len(file_errors)} issue(s))")
        else:
            print(f"[ok]   {path}")

    if all_errors:
        print(f"\n[!] {len(all_errors)} validation issue(s):", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print("[*] all xcstrings validated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
