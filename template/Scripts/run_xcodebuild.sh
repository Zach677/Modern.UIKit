#!/usr/bin/env bash
# Run xcodebuild for the App scheme. Show the output live, and fail when the
# exit code or the log reports an error or a warning.
#
# Usage: run_xcodebuild.sh <action> <destination> [extra xcodebuild arguments]
# Env:   CONFIGURATION                     Build configuration (default: Debug)
#        SIGN=1                            Sign the build and let xcodebuild update provisioning
#        COMPILATION_CACHE_ENABLE_CACHING  YES/NO to toggle Xcode CAS compilation cache (default: YES)
#        COMPILATION_CACHE_CAS_PATH        Shared CAS directory (default: ~/Developer/.cache/CompilationCache.noindex when ~/Developer/.cache exists)
#        COMPILATION_CACHE_LIMIT_SIZE      CAS disk size cap, e.g. 10G (default: 10G)

set -euo pipefail

action=$1
destination=$2
shift 2

workspaces=(*.xcworkspace)
if [[ ${#workspaces[@]} -ne 1 || ! -d ${workspaces[0]} ]]; then
    echo "error: expected exactly one .xcworkspace in $PWD" >&2
    exit 1
fi

signing=(CODE_SIGNING_ALLOWED=NO)
if [[ ${SIGN:-} == 1 ]]; then
    signing=(-allowProvisioningUpdates)
fi

repo_root=$(pwd -P)
configuration=${CONFIGURATION:-Debug}
cache_args=(
    COMPILER_INDEX_STORE_ENABLE=NO
    INDEX_ENABLE_DATA_STORE=NO
)
if [[ $configuration == Debug && ${SIGN:-0} != 1 && $destination != "generic/platform=iOS" ]]; then
    # Generic simulator/Catalyst destinations and SwiftPM host macro targets build both arm64 and
    # x86_64 even with ONLY_ACTIVE_ARCH=YES. Pin Debug unsigned local builds to the host architecture
    # so `build` and `test` share the exact same single-arch build graph and CAS entries.
    cache_args+=("ARCHS=$(uname -m)")
fi
if [[ ${COMPILATION_CACHE_ENABLE_CACHING:-YES} == YES ]]; then
    if [[ -n ${COMPILATION_CACHE_CAS_PATH:-} ]]; then
        cas_path=$COMPILATION_CACHE_CAS_PATH
    elif [[ -d "$HOME/Developer/.cache" ]]; then
        cas_path="$HOME/Developer/.cache/CompilationCache.noindex"
    else
        cas_path="$HOME/Library/Developer/Xcode/DerivedData/CompilationCache.noindex"
    fi
    mkdir -p "$cas_path"
    # Map SDK/toolchain and .DerivedData (SwiftPM checkouts + build dirs) for cross-worktree CAS hits.
    # Leave PROJECT_DIR unmapped so #filePath-based tests resolve real checkout paths on disk.
    cache_args+=(
        COMPILATION_CACHE_ENABLE_CACHING=YES
        "COMPILATION_CACHE_CAS_PATH=$cas_path"
        "COMPILATION_CACHE_LIMIT_SIZE=${COMPILATION_CACHE_LIMIT_SIZE:-10G}"
        SWIFT_ENABLE_PREFIX_MAPPING=YES
        SWIFT_ENABLE_PROJECT_PREFIX_MAPPING=NO
        CLANG_ENABLE_PREFIX_MAPPING=YES
        CLANG_ENABLE_PROJECT_PREFIX_MAPPING=NO
        "SWIFT_OTHER_PREFIX_MAPPINGS=$repo_root/.DerivedData=/^dd"
        "CLANG_OTHER_PREFIX_MAPPINGS=$repo_root/.DerivedData=/^dd"
    )
else
    cache_args+=(COMPILATION_CACHE_ENABLE_CACHING=NO)
fi

log=$(mktemp "${TMPDIR:-/tmp}/xcodebuild.XXXXXX")
trap 'rm -f "$log"' EXIT

beautify() {
    if ! command -v xcbeautify >/dev/null; then
        cat
    elif [[ -t 1 ]]; then
        xcbeautify --disable-logging
    else
        xcbeautify --disable-logging --disable-colored-output
    fi
}

set +e
xcodebuild \
    -workspace "${workspaces[0]}" \
    -scheme App \
    -configuration "$configuration" \
    -destination "$destination" \
    -derivedDataPath .DerivedData \
    "${signing[@]}" \
    "${cache_args[@]}" \
    -skipMacroValidation \
    "$@" \
    "$action" 2>&1 | tee "$log" | beautify
status=${PIPESTATUS[0]}
set -e

# Match only lines that xcodebuild or the compiler emit: diagnostics start with a
# source path (`file:line:col:` or `Package.swift:PACKAGE-TARGET:name:`) or
# "error:", and summaries start with "**". The test host process also writes to
# this log, and its system logs can contain "error:" mid-line.
error_pattern='^(/[^:]+(:[^: ]+)*: |xcodebuild: )?error:|^\*\* (BUILD|TEST|ARCHIVE|CLEAN|ANALYZE) FAILED \*\*|^Testing failed:|^Failing tests:'
errors=$(grep -E "$error_pattern" "$log" || true)

# Warnings use the same anchors, plus linker warnings, which the build system
# prefixes with "<project>: <target>: ". The anchors skip system log lines such
# as "<date> appintentsmetadataprocessor[pid] warning: Metadata extraction skipped".
warning_pattern='^(/[^:]+(:[^: ]+)*: |xcodebuild: )?warning:|^(/[^:]+: [^:]+: )?ld: warning:'
# Xcode adds this search path when the Metal toolchain component is installed,
# but the component has no Mac Catalyst Swift libraries. The project cannot fix it.
ignored_warning_pattern="ld: warning: search path '[^']*/Metal\.xctoolchain/usr/lib/swift/maccatalyst' not found$"
warnings=$(grep -E "$warning_pattern" "$log" | grep -vE "$ignored_warning_pattern" || true)

if [[ $status -ne 0 || -n $errors || -n $warnings ]]; then
    echo "" >&2
    echo "error: xcodebuild $action failed (exit $status)" >&2
    [[ -n $errors ]] && head -40 <<<"$errors" >&2
    [[ -n $warnings ]] && head -40 <<<"$warnings" >&2
    exit $((status == 0 ? 1 : status))
fi
