#!/usr/bin/env python3
"""Strip stale keys from Localizable, InfoPlist, and AppShortcuts xcstrings files and normalize source values."""

from __future__ import annotations

import json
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


def iter_xcstrings(root: Path):
    for name in CATALOG_NAMES:
        for path in sorted(root.rglob(name)):
            if any(part in EXCLUDE_DIR_NAMES for part in path.parts):
                continue
            yield path


def source_language(doc: dict) -> str:
    value = doc.get("sourceLanguage")
    if isinstance(value, str) and value:
        return value
    return DEFAULT_SOURCE_LANGUAGE


def normalize(doc: dict, *, mirror_source_from_key: bool = True) -> tuple[dict, int, int, str]:
    strings = doc.get("strings", {})
    source_lang = source_language(doc)
    stale_removed = 0
    source_fixed = 0
    new_strings: dict = {}

    for key, entry in strings.items():
        if isinstance(entry, dict) and entry.get("extractionState") == "stale":
            stale_removed += 1
            continue

        entry = dict(entry) if isinstance(entry, dict) else {}
        localizations = dict(entry.get("localizations") or {})

        source_loc = dict(localizations.get(source_lang) or {})
        if "variations" in source_loc or "substitutions" in source_loc:
            # Plural, substitution, and device variations have their own values; keep them.
            entry["localizations"] = localizations
            new_strings[key] = entry
            continue

        if "stringSet" in source_loc:
            raw_set = source_loc.get("stringSet")
            if isinstance(raw_set, dict):
                string_set = dict(raw_set)
                values = string_set.get("values")
                if (
                    isinstance(values, list)
                    and values
                    and all(isinstance(v, str) and v for v in values)
                    and string_set.get("state") != "translated"
                ):
                    string_set["state"] = "translated"
                    source_loc["stringSet"] = string_set
                    localizations[source_lang] = source_loc
                    source_fixed += 1
            entry["localizations"] = localizations
            new_strings[key] = entry
            continue

        string_unit = dict(source_loc.get("stringUnit") or {})
        current_value = string_unit.get("value")
        current_state = string_unit.get("state")

        if mirror_source_from_key:
            if current_value != key or current_state != "translated":
                string_unit["value"] = key
                string_unit["state"] = "translated"
                source_loc["stringUnit"] = string_unit
                localizations[source_lang] = source_loc
                entry["localizations"] = localizations
                source_fixed += 1
            else:
                entry["localizations"] = localizations
        elif isinstance(current_value, str) and current_value and current_state != "translated":
            string_unit["state"] = "translated"
            source_loc["stringUnit"] = string_unit
            localizations[source_lang] = source_loc
            entry["localizations"] = localizations
            source_fixed += 1
        else:
            entry["localizations"] = localizations

        new_strings[key] = entry

    new_doc = dict(doc)
    new_doc["strings"] = dict(sorted(new_strings.items(), key=lambda kv: kv[0]))
    return new_doc, stale_removed, source_fixed, source_lang


def process(path: Path) -> bool:
    original_text = path.read_text(encoding="utf-8")
    trailing_newline = original_text.endswith("\n")
    doc = json.loads(original_text)
    new_doc, stale_removed, source_fixed, source_lang = normalize(
        doc, mirror_source_from_key=(path.name == "Localizable.xcstrings")
    )

    new_text = json.dumps(
        new_doc, ensure_ascii=False, indent=2, separators=(",", " : ")
    )
    if trailing_newline:
        new_text += "\n"

    changed = new_text != original_text
    if changed:
        path.write_text(new_text, encoding="utf-8")

    status = "updated" if changed else "clean"
    print(
        f"[{status}] {path} "
        f"(source={source_lang}, stale removed: {stale_removed}, "
        f"source values fixed: {source_fixed})"
    )
    return changed


def main() -> int:
    root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path.cwd()
    if not root.exists():
        print(f"[!] path does not exist: {root}", file=sys.stderr)
        return 1

    any_changed = False
    files = list(iter_xcstrings(root))
    if not files:
        print(
            "[!] no Localizable.xcstrings, InfoPlist.xcstrings, or "
            f"AppShortcuts.xcstrings found under {root}"
        )
        return 0

    for path in files:
        if process(path):
            any_changed = True

    if any_changed:
        print("[*] done (changes written)")
    else:
        print("[*] done (no changes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
