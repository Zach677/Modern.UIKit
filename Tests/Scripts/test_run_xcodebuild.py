import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "template" / "Scripts" / "run_xcodebuild.sh"
PATTERN = re.search(r"^error_pattern='(.*)'$", SCRIPT.read_text(), re.MULTILINE).group(1)


def matches(line: str) -> bool:
    return subprocess.run(["grep", "-E", PATTERN], input=line, text=True, capture_output=True).returncode == 0


class ErrorPatternTests(unittest.TestCase):
    def test_matches_compiler_and_package_diagnostics(self) -> None:
        for line in (
            "/src/App/View.swift:12:5: error: cannot find 'x' in scope",
            "/src/App/View.swift:12: error: bad",
            "/checkouts/pkg/Package.swift:PACKAGE-TARGET:Macros: error: Macro \"Macros\" must be enabled",
            "xcodebuild: error: Unable to find a destination",
            "error: plain",
            "** BUILD FAILED **",
        ):
            with self.subTest(line=line):
                self.assertTrue(matches(line))

    def test_ignores_errors_inside_system_logs(self) -> None:
        for line in (
            "2026-10-10 12:00:00.000 App[1:2] [AXLoading] ScreenTimeUI error: noise",
            "/usr/lib/libfoo.dylib something error: noise",
        ):
            with self.subTest(line=line):
                self.assertFalse(matches(line))


class SigningTests(unittest.TestCase):
    def xcodebuild_args(
        self,
        sign: str = "",
        destination: str = "generic/platform=iOS",
        extra_env: dict[str, str] | None = None,
    ) -> tuple[list[str], Path]:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        (root / "App.xcworkspace").mkdir()
        # A fake xcodebuild on PATH records the arguments that the script passes.
        fake = root / "bin" / "xcodebuild"
        fake.parent.mkdir()
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGS_FILE"\n')
        fake.chmod(0o755)
        args_file = root / "args"
        env = {**os.environ, "PATH": f"{fake.parent}:{os.environ['PATH']}", "ARGS_FILE": str(args_file), "SIGN": sign}
        if extra_env:
            env.update(extra_env)
        subprocess.run([SCRIPT, "build", destination], cwd=root, env=env, check=True, capture_output=True)
        return args_file.read_text().splitlines(), root.resolve()

    def test_disables_signing_by_default(self) -> None:
        args, _ = self.xcodebuild_args()
        self.assertIn("CODE_SIGNING_ALLOWED=NO", args)
        self.assertNotIn("-allowProvisioningUpdates", args)

    def test_sign_allows_signing_and_provisioning_updates(self) -> None:
        args, _ = self.xcodebuild_args(sign="1")
        self.assertIn("-allowProvisioningUpdates", args)
        self.assertNotIn("CODE_SIGNING_ALLOWED=NO", args)

    def test_enables_cas_and_derived_data_prefix_mapping_by_default(self) -> None:
        cas_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, cas_dir)
        args, real_root = self.xcodebuild_args(
            destination="generic/platform=iOS Simulator",
            extra_env={"COMPILATION_CACHE_CAS_PATH": str(cas_dir)},
        )
        self.assertIn("COMPILER_INDEX_STORE_ENABLE=NO", args)
        self.assertIn("INDEX_ENABLE_DATA_STORE=NO", args)
        self.assertIn("COMPILATION_CACHE_ENABLE_CACHING=YES", args)
        self.assertIn(f"COMPILATION_CACHE_CAS_PATH={cas_dir}", args)
        self.assertIn("COMPILATION_CACHE_LIMIT_SIZE=10G", args)
        self.assertIn("SWIFT_ENABLE_PREFIX_MAPPING=YES", args)
        self.assertIn("SWIFT_ENABLE_PROJECT_PREFIX_MAPPING=NO", args)
        self.assertIn(f"SWIFT_OTHER_PREFIX_MAPPINGS={real_root}/.DerivedData=/^dd", args)
        self.assertIn(f"CLANG_OTHER_PREFIX_MAPPINGS={real_root}/.DerivedData=/^dd", args)
        self.assertIn(f"ARCHS={os.uname().machine}", args)

    def test_disabling_cas_skips_prefix_mapping(self) -> None:
        args, _ = self.xcodebuild_args(extra_env={"COMPILATION_CACHE_ENABLE_CACHING": "NO"})
        self.assertIn("COMPILATION_CACHE_ENABLE_CACHING=NO", args)
        self.assertNotIn("SWIFT_ENABLE_PREFIX_MAPPING=YES", args)
        self.assertNotIn(f"ARCHS={os.uname().machine}", args)

    def test_release_and_signed_builds_do_not_override_archs(self) -> None:
        release_args, _ = self.xcodebuild_args(
            destination="generic/platform=iOS Simulator",
            extra_env={"CONFIGURATION": "Release"},
        )
        signed_args, _ = self.xcodebuild_args(sign="1", destination="generic/platform=iOS Simulator")
        self.assertNotIn(f"ARCHS={os.uname().machine}", release_args)
        self.assertNotIn(f"ARCHS={os.uname().machine}", signed_args)


class WarningTests(unittest.TestCase):
    def run_script(self, output: str) -> subprocess.CompletedProcess:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        (root / "App.xcworkspace").mkdir()
        # A fake xcodebuild on PATH prints the log and exits 0.
        (root / "output").write_text(output)
        fake = root / "bin" / "xcodebuild"
        fake.parent.mkdir()
        fake.write_text(f'#!/bin/sh\ncat "{root / "output"}"\n')
        fake.chmod(0o755)
        env = {**os.environ, "PATH": f"{fake.parent}:{os.environ['PATH']}"}
        return subprocess.run([SCRIPT, "build", "generic/platform=iOS"], cwd=root, env=env, capture_output=True, text=True)

    def test_warnings_fail_the_run(self) -> None:
        for line in (
            "/src/App/View.swift:12:5: warning: variable 'x' was never used",
            "/src/App.xcodeproj: warning: The iOS Simulator deployment target is set to 12.0",
            "/src/App.xcodeproj: App: ld: warning: ignoring duplicate libraries: '-lc++'",
            "ld: warning: ignoring duplicate libraries: '-lc++'",
        ):
            with self.subTest(line=line):
                result = self.run_script(f"** BUILD START **\n{line}\n** BUILD SUCCEEDED **\n")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(line, result.stderr)

    def test_clean_log_and_known_noise_pass(self) -> None:
        result = self.run_script(
            "2026-11-19 16:15:05.470 appintentsmetadataprocessor[80865:6657897] warning: Metadata extraction skipped,"
            " no AppIntents.framework dependency found\n"
            "/src/App.xcodeproj: App: ld: warning: search path '/var/run/com.apple.security.cryptexd/mnt/"
            "com.apple.MobileAsset.MetalToolchain-v27.2.47.0.KtC3oC/Metal.xctoolchain/usr/lib/swift/maccatalyst' not found\n"
            "** BUILD SUCCEEDED **\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
