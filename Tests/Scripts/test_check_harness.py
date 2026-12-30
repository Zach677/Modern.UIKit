from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_DIR = REPO_ROOT / "template"
SCRIPT_PATH = TEMPLATE_DIR / "Scripts" / "check_harness.py"

SPEC = importlib.util.spec_from_file_location("template_check_harness", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
check_harness = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check_harness)


class TemplateCheckHarnessTests(unittest.TestCase):
    def test_template_directory_passes_harness(self) -> None:
        result = check_harness.run_checks(TEMPLATE_DIR, use_git=False)
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["warnings"], [])

    def test_rejects_oversized_agents_md_and_ratchet_growth(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="modern-uikit-harness-"))
        self.addCleanup(shutil.rmtree, root)

        (root / "docs").mkdir(parents=True)
        (root / "docs" / "decisions.md").write_text("# Decisions\n", encoding="utf-8")
        (root / "AGENTS.md").write_text("a" * 17000 + "\n", encoding="utf-8")
        (root / "App").mkdir()
        (root / "App" / "Huge.swift").write_text("// line\n" * 1050, encoding="utf-8")
        (root / ".harness-ratchet.json").write_text(
            json.dumps(
                {
                    "docs": {"require_decisions": True},
                    "ratchet": {
                        "App/Huge.swift": {
                            "max_lines": 1000,
                            "reason": "Legacy baseline",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        subprocess.run(["git", "init", "-q"], cwd=str(root), check=True)
        subprocess.run(["git", "add", "."], cwd=str(root), check=True)

        result = check_harness.run_checks(root)
        self.assertFalse(result["ok"])
        self.assertTrue(any("exceeds hard budget" in e for e in result["errors"]))
        self.assertTrue(any("exceeds ratchet ceiling 1000" in e for e in result["errors"]))

    def test_template_boundary_forbids_uikit_in_core_package(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="modern-uikit-boundary-"))
        self.addCleanup(shutil.rmtree, root)

        shutil.copy(TEMPLATE_DIR / ".harness-ratchet.json", root / ".harness-ratchet.json")
        (root / "docs").mkdir(parents=True)
        (root / "docs" / "decisions.md").write_text("# Decisions\n", encoding="utf-8")
        (root / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
        core_dir = root / "Packages" / "Core" / "Sources" / "Core"
        core_dir.mkdir(parents=True)
        (core_dir / "Bad.swift").write_text(
            "// @generated\n@preconcurrency internal import UIKit\nlet x = 1; import class SwiftUI.Text\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "init", "-q"], cwd=str(root), check=True)
        subprocess.run(["git", "add", "."], cwd=str(root), check=True)

        result = check_harness.run_checks(root)
        self.assertFalse(result["ok"])
        self.assertTrue(
            any("core-no-ui-frameworks" in e and "Bad.swift:2" in e for e in result["errors"]),
            result["errors"],
        )
        self.assertTrue(
            any("core-no-ui-frameworks" in e and "Bad.swift:3" in e for e in result["errors"]),
            result["errors"],
        )


if __name__ == "__main__":
    unittest.main()
