from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[3]
TEMPLATE_DIR = REPO_ROOT / "template"
SCRIPT = REPO_ROOT / "skills" / "uikit-starter" / "scripts" / "create_project.py"

spec = importlib.util.spec_from_file_location("create_project", SCRIPT)
create_project = importlib.util.module_from_spec(spec)
spec.loader.exec_module(create_project)


def build_settings_by_owner(pbxproj: str, owner_kind: str, owner_name: str) -> dict[str, str]:
    list_match = re.search(
        rf"/\* Build configuration list for {re.escape(owner_kind)} \"{re.escape(owner_name)}\" \*/ = \{{(.*?)\n\t\t\}};",
        pbxproj,
        re.DOTALL,
    )
    if not list_match:
        raise AssertionError(f"Configuration list for {owner_kind} {owner_name!r} not found")
    configs: dict[str, str] = {}
    for cfg_id, cfg_name in re.findall(r"([0-9A-F]{24}) /\* (Debug|Release) \*/", list_match.group(1)):
        cfg_match = re.search(
            rf"{cfg_id} /\* {cfg_name} \*/ = \{{.*?buildSettings = \{{(.*?)\n\t\t\t\}};",
            pbxproj,
            re.DOTALL,
        )
        if not cfg_match:
            raise AssertionError(f"Build configuration {cfg_id} ({cfg_name}) not found")
        configs[cfg_name] = cfg_match.group(1)
    return configs


class ConfigureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()) / "Mottai"
        self.addCleanup(shutil.rmtree, self.root.parent)
        create_project.copy_template(TEMPLATE_DIR, self.root)

    def test_sets_app_identity_in_base_xcconfig(self) -> None:
        create_project.configure(self.root, "Mottai", "趁鲜", "org.zaxh.Mottai", "ABCDE12345")

        base = (self.root / "Configuration" / "Base.xcconfig").read_text(encoding="utf-8")
        self.assertIn("APP_DISPLAY_NAME = 趁鲜\n", base)
        self.assertIn("APP_BUNDLE_IDENTIFIER = org.zaxh.Mottai\n", base)
        self.assertIn("Configuration/Developer.xcconfig", base)
        self.assertIn("DEVELOPMENT_TEAM = ABCDE12345\n", base)
        self.assertIn("TARGETED_DEVICE_FAMILY = 1\n", base)
        self.assertIn("SUPPORTS_MACCATALYST = NO\n", base)
        self.assertNotIn("APP_CATEGORY", base)

    def test_platform_flags_set_device_family_and_catalyst(self) -> None:
        create_project.configure(
            self.root,
            "Mottai",
            "Mottai",
            "org.zaxh.Mottai",
            "",
            ipad=True,
            mac_catalyst=True,
            app_category="public.app-category.productivity",
        )

        base = (self.root / "Configuration" / "Base.xcconfig").read_text(encoding="utf-8")
        self.assertIn("TARGETED_DEVICE_FAMILY = 1,2\n", base)
        self.assertIn(
            "SUPPORTS_MACCATALYST = YES\n"
            "// Mac Catalyst Release builds require an App Store category.\n"
            "APP_CATEGORY = public.app-category.productivity\n",
            base,
        )

    def test_mac_catalyst_implies_ipad_and_sets_app_category_only_on_app_target(self) -> None:
        create_project.configure(self.root, "Mottai", "Mottai", "org.zaxh.Mottai", "", mac_catalyst=True)

        base = (self.root / "Configuration" / "Base.xcconfig").read_text(encoding="utf-8")
        self.assertIn("TARGETED_DEVICE_FAMILY = 1,2\n", base)
        self.assertIn("SUPPORTS_MACCATALYST = YES\n", base)
        self.assertIn("APP_CATEGORY = public.app-category.utilities\n", base)
        self.assertNotIn("CODE_SIGN_ENTITLEMENTS", base)
        self.assertNotIn("INFOPLIST_KEY_LSApplicationCategoryType", base)

        entitlements = self.root / "App" / "Resources" / "MacCatalyst.entitlements"
        self.assertTrue(entitlements.is_file())
        self.assertIn("<key>com.apple.security.app-sandbox</key>", entitlements.read_text(encoding="utf-8"))

        pbxproj = (self.root / "App.xcodeproj" / "project.pbxproj").read_text(encoding="utf-8")
        app_configs = build_settings_by_owner(pbxproj, "PBXNativeTarget", "App")
        self.assertEqual(set(app_configs), {"Debug", "Release"})
        for name, settings in app_configs.items():
            with self.subTest(target="App", config=name):
                self.assertIn(
                    '"CODE_SIGN_ENTITLEMENTS[sdk=macosx*]" = App/Resources/MacCatalyst.entitlements;',
                    settings,
                )
                self.assertIn('"ENABLE_HARDENED_RUNTIME[sdk=macosx*]" = YES;', settings)
                self.assertIn('INFOPLIST_KEY_LSApplicationCategoryType = "$(APP_CATEGORY)";', settings)

        for owner_kind, owner_name in (("PBXNativeTarget", "AppTests"), ("PBXProject", "App")):
            for name, settings in build_settings_by_owner(pbxproj, owner_kind, owner_name).items():
                with self.subTest(owner=f"{owner_kind}:{owner_name}", config=name):
                    self.assertNotIn("CODE_SIGN_ENTITLEMENTS", settings)
                    self.assertNotIn("ENABLE_HARDENED_RUNTIME", settings)
                    self.assertNotIn("INFOPLIST_KEY_LSApplicationCategoryType", settings)

    def test_default_omits_catalyst_entitlements_and_file_headers(self) -> None:
        create_project.configure(self.root, "Mottai", "Mottai", "org.zaxh.Mottai", "")

        self.assertFalse((self.root / "App" / "Resources" / "MacCatalyst.entitlements").exists())
        pbxproj = (self.root / "App.xcodeproj" / "project.pbxproj").read_text(encoding="utf-8")
        self.assertNotIn("CODE_SIGN_ENTITLEMENTS", pbxproj)
        self.assertNotIn("INFOPLIST_KEY_LSApplicationCategoryType", pbxproj)
        self.assertFalse((self.root / ".githooks").exists())
        self.assertNotIn("--header", (self.root / ".swiftformat").read_text(encoding="utf-8"))
        self.assertNotIn("[tasks.hooks]", (self.root / "mise.toml").read_text(encoding="utf-8"))

    def test_author_configures_hook_without_mutating_swiftformat(self) -> None:
        create_project.configure(
            self.root,
            "SampleApp",
            "SampleApp",
            "org.example.SampleApp",
            "",
            author="Ren #1",
            timezone="Asia/Tokyo",
        )

        swiftformat = (self.root / ".swiftformat").read_text(encoding="utf-8")
        self.assertNotIn("--header", swiftformat)
        self.assertNotIn("--date-format", swiftformat)
        self.assertNotIn("--timezone", swiftformat)

        hook = self.root / ".githooks" / "pre-commit"
        self.assertTrue(hook.is_file())
        self.assertTrue(hook.stat().st_mode & 0o111)
        hook_text = hook.read_text(encoding="utf-8")
        self.assertIn("project='SampleApp'", hook_text)
        self.assertIn("default_author='Ren #1'", hook_text)
        self.assertIn("header_timezone='Asia/Tokyo'", hook_text)
        self.assertIn("[tasks.hooks]", (self.root / "mise.toml").read_text(encoding="utf-8"))
        self.assertIn("mise hooks\n", (self.root / "README.md").read_text(encoding="utf-8"))
        agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("`mise hooks`", agents)
        self.assertIn("newly added staged Swift files", agents)

    def test_renames_workspace_to_repo_name(self) -> None:
        create_project.configure(self.root, "Mottai", "趁鲜", "org.zaxh.Mottai", "")

        self.assertEqual([p.name for p in self.root.glob("*.xcworkspace")], ["Mottai.xcworkspace"])
        self.assertIn("`Mottai.xcworkspace`", (self.root / "README.md").read_text(encoding="utf-8"))

    def test_empty_team_leaves_no_trailing_space(self) -> None:
        create_project.configure(self.root, "Mottai", "Mottai", "org.zaxh.Mottai", "")

        base = (self.root / "Configuration" / "Base.xcconfig").read_text(encoding="utf-8")
        self.assertIn("DEVELOPMENT_TEAM =\n", base)

    def test_generated_files_equal_template_files(self) -> None:
        create_project.configure(self.root, "Mottai", "Mottai", "org.zaxh.Mottai", "")

        listed = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            cwd=TEMPLATE_DIR,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        expected = {
            name.replace("ModernUIKit.xcworkspace/", "Mottai.xcworkspace/")
            for name in listed
            if (TEMPLATE_DIR / name).is_symlink() or (TEMPLATE_DIR / name).exists()
        } | {"README.md"}
        actual = {
            path.relative_to(self.root).as_posix()
            for path in self.root.rglob("*")
            if path.is_symlink() or path.is_file()
        }
        self.assertEqual(actual, expected)
        self.assertTrue((self.root / "CLAUDE.md").is_symlink())
        self.assertTrue((self.root / "App" / "Resources" / "PrivacyInfo.xcprivacy").is_file())

    def test_copy_template_falls_back_when_template_dir_is_outside_git(self) -> None:
        source_root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, source_root)
        plain_template = source_root / "template"
        create_project.copy_template(TEMPLATE_DIR, plain_template)
        # Drop ignored build output and local signing overrides into the plain directory.
        for ignored in (
            ".DerivedData/Build/App.o",
            ".build/debug/Core.o",
            "Packages/Core/.build/debug/Core.o",
            "Run.xcresult/Info.plist",
            "Configuration/Developer.xcconfig",
            "Scripts/__pycache__/validate.pyc",
            ".DS_Store",
        ):
            path = plain_template / ignored
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("ignored\n", encoding="utf-8")

        dest = source_root / "Generated"
        create_project.copy_template(plain_template, dest)

        expected = set(create_project.template_files(TEMPLATE_DIR))
        actual = {
            path.relative_to(dest).as_posix()
            for path in dest.rglob("*")
            if path.is_symlink() or path.is_file()
        }
        self.assertEqual(actual, expected)
        self.assertTrue((dest / "CLAUDE.md").is_symlink())

    def test_generated_mise_runs_standalone_checks(self) -> None:
        create_project.configure(self.root, "Mottai", "Mottai", "org.zaxh.Mottai", "")

        mise = (self.root / "mise.toml").read_text(encoding="utf-8")
        self.assertNotIn("test-tooling", mise)
        self.assertIn('{ task = "test" }', mise.split("[tasks.check]", 1)[1].split("\n[", 1)[0])


class PrerequisiteTests(unittest.TestCase):
    def run_main(self, *flags: str, which=lambda name: "/usr/bin/git" if name == "git" else None) -> str:
        parent = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, parent)
        argv = [
            "create_project.py",
            "--repo",
            "Mottai",
            "--bundle-id",
            "org.zaxh.Mottai",
            "--template-dir",
            str(TEMPLATE_DIR),
            "--parent-dir",
            str(parent),
            *flags,
        ]
        # Every command fails, so no real gh or git runs and gh auth status reports signed out.
        self.commands = []

        def run(command, **_):
            self.commands.append(command)
            return subprocess.CompletedProcess(command, 1, "", "")

        with mock.patch.object(sys, "argv", argv), mock.patch.object(create_project.shutil, "which", which), mock.patch.object(
            create_project.subprocess, "run", run
        ):
            with self.assertRaises(SystemExit) as raised:
                create_project.main()
        self.assertFalse((parent / "Mottai").exists())
        return str(raised.exception.code)

    def test_missing_commands_stop_before_any_change(self) -> None:
        message = self.run_main()
        self.assertIn("gh not found. Install it from https://cli.github.com, then rerun.", message)
        self.assertIn("mise not found. Install it from https://mise.jdx.dev, then rerun.", message)

    def test_no_remote_does_not_need_gh(self) -> None:
        message = self.run_main("--no-remote")
        self.assertNotIn("gh not found", message)
        self.assertIn("mise not found", message)
        self.assertEqual(self.commands, [])

    def test_signed_out_gh_stops_before_any_change(self) -> None:
        message = self.run_main(which=lambda name: f"/usr/bin/{name}")
        self.assertEqual(message, "gh is not signed in. Run gh auth login, or rerun with --no-remote.")
        self.assertEqual(self.commands, [["gh", "auth", "status"]])

    def test_invalid_empty_repo_stops_before_any_change(self) -> None:
        parent = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, parent)
        argv = [
            "create_project.py",
            "--repo",
            "///",
            "--bundle-id",
            "org.zaxh.Mottai",
            "--template-dir",
            str(TEMPLATE_DIR),
            "--parent-dir",
            str(parent),
            "--no-remote",
            "--verify",
            "none",
        ]
        with mock.patch.object(sys, "argv", argv):
            with self.assertRaises(SystemExit) as raised:
                create_project.main()
        self.assertIn("Invalid repository name", str(raised.exception.code))

    def test_app_category_requires_mac_catalyst(self) -> None:
        message = self.run_main("--app-category", "public.app-category.utilities", "--no-remote", "--verify", "none")
        self.assertIn("--app-category requires --mac-catalyst", message)

    def test_invalid_app_category_stops_before_creating_destination(self) -> None:
        for bad_category in ("", "   ", "public.app-category.utilities\nfoo", "a\rb"):
            with self.subTest(app_category=bad_category):
                message = self.run_main(
                    "--mac-catalyst",
                    "--app-category",
                    bad_category,
                    "--no-remote",
                    "--verify",
                    "none",
                )
                self.assertIn("Invalid --app-category value", message)

    def test_timezone_requires_author(self) -> None:
        message = self.run_main("--timezone", "UTC", "--no-remote", "--verify", "none")
        self.assertIn("--timezone requires --author", message)

    def test_invalid_timezone_stops_before_creating_destination(self) -> None:
        for bad_tz in ("", "   ", "UTC\n", "UTC\r", "UTC\\x", 'UTC"x', "UTC{x}", "UTC}x"):
            with self.subTest(timezone=bad_tz):
                message = self.run_main(
                    "--author",
                    "@TestUser",
                    "--timezone",
                    bad_tz,
                    "--no-remote",
                    "--verify",
                    "none",
                )
                self.assertIn("Invalid --timezone value", message)

    def test_invalid_author_stops_before_creating_destination(self) -> None:
        for bad_author in ("", "   ", "One\nTwo", "Ren\n", "Ren\\Li", "Bad{Name}"):
            with self.subTest(author=bad_author):
                message = self.run_main("--author", bad_author, "--no-remote", "--verify", "none")
                self.assertIn("Invalid --author value", message)

    def test_invalid_identity_values_stop_before_creating_destination(self) -> None:
        for bad_display_name in ("", "   ", "My\nApp", "My\rApp"):
            with self.subTest(display_name=bad_display_name):
                message = self.run_main("--display-name", bad_display_name, "--no-remote", "--verify", "none")
                self.assertIn("Invalid --display-name value", message)

        for bad_team in ("TEAM\nINJECT=1", "TEAM\rX"):
            with self.subTest(team=bad_team):
                message = self.run_main("--development-team", bad_team, "--no-remote", "--verify", "none")
                self.assertIn("Invalid --development-team value", message)

        for bad_bundle in ("", "   ", "com.example.My App", "com.example.MyApp\nFOO=1"):
            with self.subTest(bundle_id=bad_bundle):
                parent = Path(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, parent)
                argv = [
                    "create_project.py",
                    "--repo",
                    "MyApp",
                    "--bundle-id",
                    bad_bundle,
                    "--template-dir",
                    str(TEMPLATE_DIR),
                    "--parent-dir",
                    str(parent),
                    "--no-remote",
                    "--verify",
                    "none",
                ]
                with mock.patch.object(sys, "argv", argv):
                    with self.assertRaises(SystemExit) as raised:
                        create_project.main()
                self.assertIn("Invalid --bundle-id value", str(raised.exception.code))
                self.assertFalse((parent / "MyApp").exists())

        for bad_repo in ("..", "org/..", "My\nApp"):
            with self.subTest(repo=bad_repo):
                parent = Path(tempfile.mkdtemp())
                self.addCleanup(shutil.rmtree, parent)
                argv = [
                    "create_project.py",
                    "--repo",
                    bad_repo,
                    "--bundle-id",
                    "com.example.MyApp",
                    "--template-dir",
                    str(TEMPLATE_DIR),
                    "--parent-dir",
                    str(parent),
                    "--no-remote",
                    "--verify",
                    "none",
                ]
                with mock.patch.object(sys, "argv", argv):
                    with self.assertRaises(SystemExit) as raised:
                        create_project.main()
                self.assertIn("Invalid repository name", str(raised.exception.code))


class PreCommitHookTests(unittest.TestCase):
    def make_repo_with_fake_tools(
        self,
        *,
        author: str = "Ren #1",
        timezone: str = "UTC",
    ) -> tuple[Path, Path, Path]:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        repo = root / "Repo"
        create_project.copy_template(TEMPLATE_DIR, repo)
        create_project.configure(
            repo,
            "Repo",
            "Repo",
            "org.example.Repo",
            "",
            author=author,
            timezone=timezone,
        )
        subprocess.run(["git", "init", "--quiet"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)

        ambient_bin = root / "ambient"
        pinned_bin = root / "pinned"
        ambient_bin.mkdir()
        pinned_bin.mkdir()
        log_file = root / "tool.log"

        fake_sf_body = (
            '#!/bin/sh\n'
            'if [ "$1" = "--version" ]; then echo "0.64.8"; exit 0; fi\n'
            f'printf "%s" "$TAG" >> "{log_file}"\n'
            'prev=""\n'
            'for arg in "$@"; do\n'
            f'  printf " [%s]" "$arg" >> "{log_file}"\n'
            '  case "$prev" in\n'
            '    --rules|--header|--date-format|--timezone) prev=""; continue ;;\n'
            '  esac\n'
            '  case "$arg" in\n'
            '    --rules|--header|--date-format|--timezone) prev="$arg" ;;\n'
            '    --quiet) ;;\n'
            '    -*) echo "Unknown flag $arg" >&2; exit 70 ;;\n'
            '  esac\n'
            'done\n'
            f'printf "\\n" >> "{log_file}"\n'
        )

        ambient_sf = ambient_bin / "swiftformat"
        ambient_sf.write_text(fake_sf_body.replace("$TAG", "AMBIENT"), encoding="utf-8")
        ambient_sf.chmod(0o755)

        pinned_sf = pinned_bin / "swiftformat"
        pinned_sf.write_text(fake_sf_body.replace("$TAG", "PINNED"), encoding="utf-8")
        pinned_sf.chmod(0o755)

        fake_mise = ambient_bin / "mise"
        fake_mise.write_text(
            f'#!/bin/sh\n'
            f'if [ "${{FAIL_MISE:-0}}" != "1" ] && [ "$1" = "which" ] && [ "$2" = "swiftformat" ]; then\n'
            f'  printf "%s\\n" "{pinned_sf}"\n'
            f'  exit 0\n'
            f'fi\n'
            f'exit 1\n',
            encoding="utf-8",
        )
        fake_mise.chmod(0o755)
        return repo, ambient_bin, log_file

    def run_hook(self, repo: Path, ambient_bin: Path, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        env = {
            **os.environ,
            "HOME": str(repo.parent / "empty-home"),
            "PATH": f"{ambient_bin}:/usr/bin:/bin",
            **(extra_env or {}),
        }
        return subprocess.run(
            [str(repo / ".githooks" / "pre-commit")],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
        )

    def test_prefers_mise_handles_leading_dash_literal_pathspecs_and_skips_modified_files(self) -> None:
        repo, ambient_bin, log_file = self.make_repo_with_fake_tools(author="@DefaultDev", timezone="Asia/Tokyo")
        # Track Part1.swift and Existing.swift, then modify both so only newly added files are formatted.
        (repo / "Part1.swift").write_text("let b = 1\n", encoding="utf-8")
        (repo / "Existing.swift").write_text("//\n//  Existing.swift\n//  Original\nlet e = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "--", "Part1.swift", "Existing.swift"], cwd=repo, check=True)
        subprocess.run(["git", "commit", "--no-verify", "--quiet", "-m", "init"], cwd=repo, check=True)
        (repo / "Part1.swift").write_text("let b = 2\n", encoding="utf-8")
        (repo / "Existing.swift").write_text("//\n//  Existing.swift\n//  Original\nlet e = 2\n", encoding="utf-8")
        subprocess.run(["git", "add", "--", "Existing.swift"], cwd=repo, check=True)

        # Add new files: glob-like name, leading-dash name, already-headed partial file, and excluded paths.
        (repo / "Part[1].swift").write_text("let a = 1\n", encoding="utf-8")
        (repo / "-Note.swift").write_text("let c = 1\n", encoding="utf-8")
        (repo / "Headed.swift").write_text("//\n//  Headed.swift\n//  Repo\nlet h = 1\n", encoding="utf-8")
        for excluded in ("Vendor/Lib.swift", ".build/Gen.swift", "Packages/Core/.build/Gen.swift", ".DerivedData/Gen.swift"):
            path = repo / excluded
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("let x = 1\n", encoding="utf-8")

        subprocess.run(
            [
                "git",
                "--literal-pathspecs",
                "add",
                "-f",
                "--",
                "Part[1].swift",
                "-Note.swift",
                "Headed.swift",
                "Vendor/Lib.swift",
                ".build/Gen.swift",
                "Packages/Core/.build/Gen.swift",
                ".DerivedData/Gen.swift",
            ],
            cwd=repo,
            check=True,
        )
        # Partially stage Headed.swift: already has header, so hook must allow it.
        (repo / "Headed.swift").write_text("//\n//  Headed.swift\n//  Repo\nlet h = 2\n", encoding="utf-8")

        result = self.run_hook(repo, ambient_bin)
        self.assertEqual(result.returncode, 0, result.stderr)

        invocations = log_file.read_text(encoding="utf-8")
        self.assertIn("PINNED", invocations)
        self.assertIn("[--rules] [fileHeader]", invocations)
        self.assertIn("[--header] [\\n {file}\\n Repo\\n\\n Created by @DefaultDev on {created}.\\n]", invocations)
        self.assertIn("[--date-format] [yyyy/MM/dd]", invocations)
        self.assertIn("[--timezone] [Asia/Tokyo]", invocations)
        self.assertIn("[./Part[1].swift]", invocations)
        self.assertIn("[./-Note.swift]", invocations)
        self.assertNotIn("Existing.swift", invocations)
        self.assertNotIn("Headed.swift", invocations)
        self.assertNotIn("Vendor/Lib.swift", invocations)
        self.assertNotIn(".build/Gen.swift", invocations)
        self.assertNotIn(".DerivedData/Gen.swift", invocations)
        self.assertNotIn("AMBIENT", invocations)

    def test_rejects_partially_staged_new_file_without_header(self) -> None:
        repo, ambient_bin, log_file = self.make_repo_with_fake_tools()
        (repo / "-Partial.swift").write_text("let c = 1\n", encoding="utf-8")
        subprocess.run(["git", "--literal-pathspecs", "add", "--", "-Partial.swift"], cwd=repo, check=True)
        (repo / "-Partial.swift").write_text("let c = 2\n", encoding="utf-8")

        result = self.run_hook(repo, ambient_bin)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("-Partial.swift", result.stderr)
        self.assertFalse(log_file.exists())

    def test_author_resolution_prefers_github_then_default_then_git_name_then_errors(self) -> None:
        # 1. user.github without leading @ gets prefixed with @
        repo, ambient_bin, log_file = self.make_repo_with_fake_tools(author="@Fallback")
        subprocess.run(["git", "config", "user.github", "octocat"], cwd=repo, check=True)
        (repo / "A.swift").write_text("let a = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "--", "A.swift"], cwd=repo, check=True)
        result = self.run_hook(repo, ambient_bin)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Created by @octocat on {created}.", log_file.read_text(encoding="utf-8"))

        # 2. user.github with leading @ does not double-prefix
        log_file.unlink()
        subprocess.run(["git", "config", "user.github", "@hubot"], cwd=repo, check=True)
        result = self.run_hook(repo, ambient_bin)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Created by @hubot on {created}.", log_file.read_text(encoding="utf-8"))

        # 3. Empty default_author falls back to git user.name when user.github is unset
        repo2, ambient_bin2, log_file2 = self.make_repo_with_fake_tools(author="@Temp")
        hook2 = repo2 / ".githooks" / "pre-commit"
        hook2.write_text(hook2.read_text(encoding="utf-8").replace("default_author='@Temp'", "default_author=''"), encoding="utf-8")
        (repo2 / "B.swift").write_text("let b = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "--", "B.swift"], cwd=repo2, check=True)
        result = self.run_hook(repo2, ambient_bin2, {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Created by Test User on {created}.", log_file2.read_text(encoding="utf-8"))

        # 4. All three empty fails with clear message mentioning git config user.github
        subprocess.run(["git", "config", "--unset", "user.name"], cwd=repo2, check=True)
        result = self.run_hook(repo2, ambient_bin2, {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("git config user.github", result.stderr)

    def test_broken_shim_falls_back_to_ambient_path_before_homebrew(self) -> None:
        repo, ambient_bin, log_file = self.make_repo_with_fake_tools()
        fake_home = repo.parent / "fake-home"
        broken_shim = fake_home / ".local" / "share" / "mise" / "shims" / "swiftformat"
        broken_shim.parent.mkdir(parents=True)
        broken_shim.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        broken_shim.chmod(0o755)

        (repo / "Sample.swift").write_text("let x = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "--", "Sample.swift"], cwd=repo, check=True)

        result = self.run_hook(repo, ambient_bin, {"HOME": str(fake_home), "FAIL_MISE": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)

        invocations = log_file.read_text(encoding="utf-8")
        self.assertIn("AMBIENT", invocations)
        self.assertIn("[./Sample.swift]", invocations)
        self.assertNotIn("PINNED", invocations)


if __name__ == "__main__":
    unittest.main()
