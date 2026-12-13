from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "template" / "Scripts" / "validate_xcstrings.py"
spec = importlib.util.spec_from_file_location("validate_xcstrings", SCRIPT)
validate_xcstrings = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validate_xcstrings)


def unit(value: str, state: str = "translated") -> dict:
    return {"stringUnit": {"state": state, "value": value}}


def string_set(values: list[str], state: str = "translated") -> dict:
    return {"stringSet": {"state": state, "values": values}}


class ValidateFileTests(unittest.TestCase):
    def validate(self, swift: str, strings: dict, filename: str = "Localizable.xcstrings") -> list[str]:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        resources = root / "App" / "Resources"
        resources.mkdir(parents=True)
        (root / "App" / "View.swift").write_text(swift, encoding="utf-8")
        catalog = resources / filename
        catalog.write_text(
            json.dumps({"sourceLanguage": "en", "strings": strings, "version": "1.0"}),
            encoding="utf-8",
        )
        return validate_xcstrings.validate_file(catalog, root, {"zh-Hans"})

    def test_interpolated_string_matches_format_specifier_key(self) -> None:
        errors = self.validate(
            'let text = String(localized: "Good for \\(days) days")',
            {"Good for %lld days": {"localizations": {"en": unit("Good for %lld days"), "zh-Hans": unit("还能放 %lld 天")}}},
        )
        self.assertEqual(errors, [])

    def test_interpolated_string_with_nested_quotes_matches(self) -> None:
        errors = self.validate(
            'let text = String(localized: "Hello \\(name ?? "guest")")',
            {"Hello %@": {"localizations": {"en": unit("Hello %@"), "zh-Hans": unit("你好 %@")}}},
        )
        self.assertEqual(errors, [])

    def test_plural_variations_are_valid(self) -> None:
        plural = lambda one, other: {"variations": {"plural": {"one": unit(one), "other": unit(other)}}}
        errors = self.validate(
            'let text = String(localized: "\\(count) items")',
            {"%lld items": {"localizations": {"en": plural("%lld item", "%lld items"), "zh-Hans": plural("%lld 件", "%lld 件")}}},
        )
        self.assertEqual(errors, [])

    def test_plural_zero_and_one_may_omit_integer_count_slot_including_nested(self) -> None:
        nested = {
            "variations": {
                "device": {
                    "iphone": {
                        "variations": {
                            "plural": {
                                "zero": unit("No items by %2$@"),
                                "one": unit("One item by %2$@"),
                                "other": unit("%1$lld items by %2$@"),
                            }
                        }
                    }
                }
            }
        }
        errors = self.validate(
            'let text = String(localized: "\\(count) items by \\(name)")',
            {"%1$lld items by %2$@": {"localizations": {"en": nested, "zh-Hans": nested}}},
        )
        self.assertEqual(errors, [])

    def test_plural_other_cannot_omit_integer_slot_and_one_cannot_omit_object_slot(self) -> None:
        bad_other = {
            "variations": {
                "plural": {
                    "one": unit("One item"),
                    "other": unit("Many items"),
                }
            }
        }
        errors = self.validate(
            'let text = String(localized: "\\(count) items")',
            {"%lld items": {"localizations": {"en": bad_other, "zh-Hans": unit("%lld 件")}}},
        )
        self.assertTrue(any("missing format specifier %1$" in e for e in errors), errors)

        bad_object = {
            "variations": {
                "plural": {
                    "one": unit("One item"),
                    "other": unit("%1$lld items by %2$@"),
                }
            }
        }
        errors = self.validate(
            'let text = String(localized: "\\(count) items by \\(name)")',
            {"%1$lld items by %2$@": {"localizations": {"en": bad_object, "zh-Hans": unit("%2$@ 的 %1$lld 件")}}},
        )
        self.assertTrue(any("missing format specifier %2$" in e for e in errors), errors)

    def test_substitutions_are_valid_and_nested_units_are_checked(self) -> None:
        sub = lambda one, other: {
            "stringUnit": {"state": "translated", "value": "%#@items@"},
            "substitutions": {"items": {"variations": {"plural": {"one": unit(one), "other": unit(other)}}}},
        }
        errors = self.validate(
            'let text = String(localized: "\\(count) items")',
            {"%lld items": {"localizations": {"en": sub("%arg item", "%arg items"), "zh-Hans": sub("%arg 件", "%arg 件")}}},
        )
        self.assertEqual(errors, [])

        bad_errors = self.validate(
            'let text = String(localized: "\\(count) items")',
            {"%lld items": {"localizations": {"en": sub("%arg item", "%arg items"), "zh-Hans": sub("", "%arg 件")}}},
        )
        self.assertTrue(any("zh-Hans value is empty" in error for error in bad_errors), bad_errors)

    def test_nested_device_variation_with_substitutions_is_valid(self) -> None:
        nested = {
            "variations": {
                "device": {
                    "iphone": {
                        "stringUnit": {"state": "translated", "value": "%#@items@"},
                        "substitutions": {
                            "items": {
                                "variations": {
                                    "plural": {
                                        "one": unit("%arg item"),
                                        "other": unit("%arg items"),
                                    }
                                }
                            }
                        },
                    },
                    "ipad": unit("%lld items on iPad"),
                }
            }
        }
        errors = self.validate(
            'let text = String(localized: "\\(count) items")',
            {"%lld items": {"localizations": {"en": nested, "zh-Hans": nested}}},
        )
        self.assertEqual(errors, [])

        # Sibling non-substitution variation must still enforce printf validation.
        bad_sibling = {
            "variations": {
                "device": {
                    "iphone": nested["variations"]["device"]["iphone"],
                    "ipad": unit("%@ items on iPad"),
                }
            }
        }
        bad_errors = self.validate(
            'let text = String(localized: "\\(count) items")',
            {"%lld items": {"localizations": {"en": nested, "zh-Hans": bad_sibling}}},
        )
        self.assertTrue(any("type mismatch" in e for e in bad_errors), bad_errors)

    def test_info_plist_skips_source_mirror_and_swift_refs(self) -> None:
        errors = self.validate(
            "",
            {"CFBundleDisplayName": {"localizations": {"en": unit("SampleApp"), "zh-Hans": unit("示例应用")}}},
            filename="InfoPlist.xcstrings",
        )
        self.assertEqual(errors, [])

        missing = self.validate(
            "",
            {"CFBundleDisplayName": {"localizations": {"en": unit("SampleApp")}}},
            filename="InfoPlist.xcstrings",
        )
        self.assertTrue(any("missing zh-Hans" in error for error in missing), missing)

    def test_app_shortcuts_string_set_validation(self) -> None:
        errors = self.validate(
            "",
            {
                "Open ${applicationName}": {
                    "localizations": {
                        "en": string_set(["Open ${applicationName}", "Launch ${applicationName}"]),
                        "zh-Hans": string_set(["打开 ${applicationName}"]),
                    }
                }
            },
            filename="AppShortcuts.xcstrings",
        )
        self.assertEqual(errors, [])

        bad_placeholder = self.validate(
            "",
            {
                "Open ${applicationName}": {
                    "localizations": {
                        "en": string_set(["Open ${applicationName}"]),
                        "zh-Hans": string_set(["打开应用"]),
                    }
                }
            },
            filename="AppShortcuts.xcstrings",
        )
        self.assertTrue(any("placeholder mismatch" in e for e in bad_placeholder), bad_placeholder)

        bad_empty = self.validate(
            "",
            {
                "Open ${applicationName}": {
                    "localizations": {
                        "en": string_set(["Open ${applicationName}"]),
                        "zh-Hans": string_set([]),
                    }
                }
            },
            filename="AppShortcuts.xcstrings",
        )
        self.assertTrue(any("non-empty list" in e for e in bad_empty), bad_empty)

        bad_state = self.validate(
            "",
            {
                "Open ${applicationName}": {
                    "extractionState": "stale",
                    "localizations": {
                        "en": string_set(["Open ${applicationName}"], state="new"),
                        "zh-Hans": string_set(["打开 ${applicationName}"]),
                    },
                }
            },
            filename="AppShortcuts.xcstrings",
        )
        self.assertTrue(any("stale entry" in e for e in bad_state), bad_state)
        self.assertTrue(any("expected 'translated'" in e for e in bad_state), bad_state)

    def test_extended_swift_patterns_and_comment_stripping(self) -> None:
        swift = """
        // String(localized: "Ignored comment")
        /* /* nested comment */ String(localized: "Also ignored") */
        let url = "https://example.com"
        let r1 = LocalizedStringResource("Resource Title")
        let r2: LocalizedStringResource = "Assigned Title"
        let r3: LocalizedStringResource? = "Optional Title"
        let d1 = IntentDialog("Done")
        let d2 = IntentDescription("Runs an action")
        @Parameter(default: 1, title: "Item Count")
        var count: Int
        let s1 = Summary("Add \\(\\.$item)")
        let rep = TypeDisplayRepresentation(name: "Ignored", resultValueName: "Saved Item")
        let sh = DisplayRepresentation(title: "Ignored", shortTitle: "Quick")
        """
        strings = {
            "Resource Title": {"localizations": {"en": unit("Resource Title"), "zh-Hans": unit("资源标题")}},
            "Assigned Title": {"localizations": {"en": unit("Assigned Title"), "zh-Hans": unit("赋值标题")}},
            "Optional Title": {"localizations": {"en": unit("Optional Title"), "zh-Hans": unit("可选标题")}},
            "Done": {"localizations": {"en": unit("Done"), "zh-Hans": unit("完成")}},
            "Runs an action": {"localizations": {"en": unit("Runs an action"), "zh-Hans": unit("执行操作")}},
            "Item Count": {"localizations": {"en": unit("Item Count"), "zh-Hans": unit("项目数")}},
            "Add ${item}": {"localizations": {"en": unit("Add ${item}"), "zh-Hans": unit("添加 ${item}")}},
            "Saved Item": {"localizations": {"en": unit("Saved Item"), "zh-Hans": unit("已保存项")}},
            "Quick": {"localizations": {"en": unit("Quick"), "zh-Hans": unit("快捷")}},
        }
        self.assertEqual(self.validate(swift, strings), [])

    def test_plain_literal_percent_not_flagged_but_explicit_format_is(self) -> None:
        # Natural copy with bare `%` in plain String(localized:) must not fail.
        errors = self.validate(
            'let text = String(localized: "50% off")',
            {"50% off": {"localizations": {"en": unit("50% off"), "zh-Hans": unit("五折 50%")}}},
        )
        self.assertEqual(errors, [])

        # Wrapped in String(format:) -> stray `%` is caught.
        fmt_errors = self.validate(
            'let text = String(format: String(localized: "50% off"), 1)',
            {"50% off": {"localizations": {"en": unit("50% off"), "zh-Hans": unit("五折 50%")}}},
        )
        self.assertTrue(any("malformed or unescaped '%'" in e for e in fmt_errors), fmt_errors)

        # NSLocalizedString containing a printf specifier is format-checked even without wrapper.
        ns_errors = self.validate(
            'let fmt = NSLocalizedString("Total: %d", comment: "")',
            {"Total: %d": {"localizations": {"en": unit("Total: %d"), "zh-Hans": unit("总计：%@")}}},
        )
        self.assertTrue(any("type mismatch" in e for e in ns_errors), ns_errors)

        # localizedStringWithFormat wrapper enforces printf check.
        lwf_errors = self.validate(
            'let text = String.localizedStringWithFormat(NSLocalizedString("Rate %d%%", comment: ""), 5)',
            {"Rate %d%%": {"localizations": {"en": unit("Rate %d%%"), "zh-Hans": unit("比率 %d%")}}},
        )
        self.assertTrue(any("malformed or unescaped '%'" in e for e in lwf_errors), lwf_errors)

    def test_plain_literal_with_app_intent_placeholder_checks_placeholder_set(self) -> None:
        errors = self.validate(
            'let d = IntentDialog("Deleted ${item}")',
            {"Deleted ${item}": {"localizations": {"en": unit("Deleted ${item}"), "zh-Hans": unit("已删除")}}},
        )
        self.assertTrue(any("placeholder mismatch" in e for e in errors), errors)

    def test_printf_reordering_reuse_and_c99_specifiers(self) -> None:
        # Reordered positional args and same-type positional reuse are valid.
        errors = self.validate(
            'let t = String(localized: "\\(a) and \\(b)")',
            {
                "%@ and %lld": {
                    "localizations": {
                        "en": unit("%@ and %lld"),
                        "zh-Hans": unit("%1$@、%2$lld 以及再次 %1$@"),
                    }
                }
            },
        )
        self.assertEqual(errors, [])

        # Dynamic width/precision and C99/Foundation specifiers.
        errors = self.validate(
            'let t = String(format: NSLocalizedString("%*.*f %p %S %C %ls %lc %x %Lf", comment: ""), 1)',
            {
                "%*.*f %p %S %C %ls %lc %x %Lf": {
                    "localizations": {
                        "en": unit("%*.*f %p %S %C %ls %lc %x %Lf"),
                        "zh-Hans": unit("%3$*1$.*2$f %4$p %5$S %6$C %7$ls %8$lc %9$X %10$Lf"),
                    }
                }
            },
        )
        self.assertEqual(errors, [])

    def test_printf_rejects_malformed_mixing_noncontiguous_and_conflicts(self) -> None:
        # Mixing positional and non-positional.
        mixed = self.validate(
            'let t = String(localized: "\\(a) \\(b)")',
            {"%@ %@": {"localizations": {"en": unit("%@ %@"), "zh-Hans": unit("%1$@ %@")}}},
        )
        self.assertTrue(any("cannot mix positional" in e for e in mixed), mixed)

        # Conflicting types for same positional argument.
        conflict = self.validate(
            'let t = String(localized: "\\(a)")',
            {"%@": {"localizations": {"en": unit("%@"), "zh-Hans": unit("%1$@ %1$lld")}}},
        )
        self.assertTrue(any("conflicting types" in e for e in conflict), conflict)

        # Non-contiguous positional key (%2$@ without %1$@).
        non_contig = self.validate(
            'let t = String(format: NSLocalizedString("%2$@", comment: ""), "a", "b")',
            {"%2$@": {"localizations": {"en": unit("%2$@"), "zh-Hans": unit("%2$@")}}},
        )
        self.assertTrue(any("non-contiguous" in e for e in non_contig), non_contig)

        # Out-of-range positional arg in translation.
        oob = self.validate(
            'let t = String(localized: "\\(a)")',
            {"%@": {"localizations": {"en": unit("%@"), "zh-Hans": unit("%1$@ %2$@")}}},
        )
        self.assertTrue(any("out-of-range" in e for e in oob), oob)

        # Malformed length + conversion (%ll@) and stray %.
        malformed = self.validate(
            'let t = String(localized: "Save \\(n)%")',
            {"Save %lld%%": {"localizations": {"en": unit("Save %lld%%"), "zh-Hans": unit("省 %lld%")}}},
        )
        self.assertTrue(any("malformed or unescaped '%'" in e for e in malformed), malformed)

        bad_len = self.validate(
            'let t = String(localized: "\\(a)")',
            {"%@": {"localizations": {"en": unit("%@"), "zh-Hans": unit("%ll@")}}},
        )
        self.assertTrue(any("malformed or unescaped '%'" in e for e in bad_len), bad_len)

        # Space-separated prose `% o` must not be misparsed as octal `%o`.
        prose_pct = self.validate(
            'let t = String(localized: "Save 50% on \\(item)")',
            {"Save 50%% on %@": {"localizations": {"en": unit("Save 50%% on %@"), "zh-Hans": unit("在 %@ 上省 50% on")}}},
        )
        self.assertTrue(any("malformed or unescaped '%'" in e for e in prose_pct), prose_pct)

        # Invalid flag for conversion (`%+@`) and non-ASCII digits (`%٢$@`) must be rejected.
        bad_flag = self.validate(
            'let t = String(localized: "\\(a)")',
            {"%@": {"localizations": {"en": unit("%@"), "zh-Hans": unit("%+@")}}},
        )
        self.assertTrue(any("malformed or unescaped '%'" in e for e in bad_flag), bad_flag)

        non_ascii_digit = self.validate(
            'let t = String(localized: "\\(a)")',
            {"%@": {"localizations": {"en": unit("%@"), "zh-Hans": unit("%\u0662$@")}}},
        )
        self.assertTrue(any("malformed or unescaped '%'" in e for e in non_ascii_digit), non_ascii_digit)

        # Stray ${param} in translation when key has none must fail.
        stray_intent_placeholder = self.validate(
            'let t = String(localized: "Start timer")',
            {"Start timer": {"localizations": {"en": unit("Start timer"), "zh-Hans": unit("开始 ${timer}")}}},
        )
        self.assertTrue(any("placeholder mismatch" in e for e in stray_intent_placeholder), stray_intent_placeholder)

        # Escaped `%%d` inside plain NSLocalizedString must not trigger printf mode.
        escaped_ns = self.validate(
            'let t = NSLocalizedString("100%% done", comment: "")',
            {"100%% done": {"localizations": {"en": unit("100%% done"), "zh-Hans": unit("100% 完成")}}},
        )
        self.assertEqual(escaped_ns, [])

        # Space-separated English prose (`% free`, `% discount`) must not trigger printf mode
        # in NSLocalizedString or Summary, and must not mask a missing `%d` in translations.
        prose_free = self.validate(
            'let s = NSLocalizedString("100% free", comment: "")',
            {"100% free": {"localizations": {"en": unit("100% free"), "zh-Hans": unit("100% 免费")}}},
        )
        self.assertEqual(prose_free, [])

        prose_discount = self.validate(
            'let s = NSLocalizedString("50% discount", comment: "")',
            {"50% discount": {"localizations": {"en": unit("50% discount"), "zh-Hans": unit("五折")}}},
        )
        self.assertEqual(prose_discount, [])

        prose_summary = self.validate(
            'let s = Summary("Save 50% discount on \\(\\.$item)")',
            {
                "Save 50% discount on ${item}": {
                    "localizations": {
                        "en": unit("Save 50% discount on ${item}"),
                        "zh-Hans": unit("在 ${item} 上享五折"),
                    }
                }
            },
        )
        self.assertEqual(prose_summary, [])

        masked_missing = self.validate(
            'let s = String(format: NSLocalizedString("%d items", comment: ""), n)',
            {"%d items": {"localizations": {"en": unit("%d items"), "zh-Hans": unit("50% discount")}}},
        )
        self.assertTrue(any("malformed or unescaped '%'" in e for e in masked_missing), masked_missing)

        # Huge positional index fails in O(len(slots)) without allocating a giant range.
        huge_pos = validate_xcstrings.check_contiguous_slots({99999999: ("object", "")})
        self.assertEqual(len(huge_pos), 1)
        self.assertIn("non-contiguous", huge_pos[0])
        self.assertIn("%99999999$", huge_pos[0])

        # Triple-quoted multiline string bodies must not be scanned for embedded examples.
        multiline = self.validate(
            'let doc = """\nString(localized: "NotReal")\n"""\nlet ok = String(localized: "Real")\n',
            {"Real": {"localizations": {"en": unit("Real"), "zh-Hans": unit("真实")}}},
        )
        self.assertEqual(multiline, [])

    def test_missing_translation_still_fails(self) -> None:
        errors = self.validate(
            'let text = String(localized: "Hello")',
            {"Hello": {"localizations": {"en": unit("Hello")}}},
        )
        self.assertTrue(any("missing zh-Hans" in error for error in errors), errors)

    def test_unregistered_key_still_fails(self) -> None:
        errors = self.validate('let text = String(localized: "Hello")', {})
        self.assertTrue(any("missing from the catalog" in error for error in errors), errors)


class IterXcstringsTests(unittest.TestCase):
    def test_skips_derived_data_checkouts_and_includes_app_shortcuts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for folder in ("App/Resources", ".DerivedData/SourcePackages/checkouts/Some/Resources"):
                (root / folder).mkdir(parents=True)
                (root / folder / "Localizable.xcstrings").write_text("{}", encoding="utf-8")
            (root / "App/Resources/InfoPlist.xcstrings").write_text("{}", encoding="utf-8")
            (root / "App/Resources/AppShortcuts.xcstrings").write_text("{}", encoding="utf-8")

            found = [path.relative_to(root) for path in validate_xcstrings.iter_xcstrings(root)]

        self.assertEqual(
            found,
            [
                Path("App/Resources/Localizable.xcstrings"),
                Path("App/Resources/InfoPlist.xcstrings"),
                Path("App/Resources/AppShortcuts.xcstrings"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
