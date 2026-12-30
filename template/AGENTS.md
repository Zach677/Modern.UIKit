# Project Rules

## App Shape

- Programmatic UIKit app for iOS 26 and later. Swift 6 language mode with `MainActor` default isolation.
- Entry path: `@main AppDelegate` -> `SceneDelegate` (set in `App/Resources/Info.plist`) -> `Interface/Root/RootViewController`.
- Do not add SwiftUI, `.xib` files, or storyboards unless the user asks. The launch screen comes from the `UILaunchScreen` Info.plist key.
- Set the app tint with the `AccentColor` asset, not `window.tintColor`.
- The project, target, and scheme use the fixed name `App`. Do not rename them. The workspace is the only `.xcworkspace` at the repository root, and scripts find it by that rule.
- `Configuration/Base.xcconfig` owns the app identity (display name, bundle identifier, team), the platforms: `TARGETED_DEVICE_FAMILY` (`1` iPhone, `1,2` iPhone and iPad), `SUPPORTS_MACCATALYST`, and `APP_CATEGORY` (when Mac Catalyst is enabled), and the Swift and deployment settings that both targets share. Change these there, not in the Xcode project. A value in the Xcode project overrides the xcconfig.

## Layout

- `App/Application/`: lifecycle and app-wide composition only. No feature logic.
- `App/Interface/<Feature>/`: view controllers, views, and cells for one feature. Move a type to `Interface/Common/` only when two or more features use it.
- `App/Services/`: side effects such as notifications, camera, and network clients.
- `App/Resources/`: assets, `Info.plist`, `PrivacyInfo.xcprivacy`, `Localizable.xcstrings`, and other files that ship in the app. Keep `PrivacyInfo.xcprivacy` minimal and declare Required Reason APIs only when the app uses them. Replace the placeholder `AppIcon.appiconset` (or switch to an Icon Composer `AppIcon.icon` and delete `AppIcon.appiconset`; do not keep both) when branding the app. Mac Catalyst settings (`CODE_SIGN_ENTITLEMENTS[sdk=macosx*]`, `ENABLE_HARDENED_RUNTIME[sdk=macosx*]`, and `INFOPLIST_KEY_LSApplicationCategoryType = "$(APP_CATEGORY)"`) belong on the `App` target in the Xcode project, not in `Base.xcconfig`, because `AppTests` also inherits `Base.xcconfig`.
- `Packages/Core/`: UI-free models and business logic. Do not import UIKit here. Put logic here when it can be tested without UIKit. `Core` intentionally stays `nonisolated` by default (no `MainActor` default isolation) while matching `App`'s Swift 6.2 upcoming features and treating warnings as errors. If you add more local packages, keep dependency versions aligned across each package's `Package.resolved` and the workspace.
- `AppTests/`: hosted tests, one folder per feature, mirroring `App/`.
- `Configuration/`: xcconfig files. Local overrides go in the untracked `Developer.xcconfig`, `DevelopmentDeveloper.xcconfig`, and `DeveloperRelease.xcconfig`.
- `Scripts/`: build, simulator, license, localization, and harness check scripts. Expose new routine scripts through `mise.toml`.
- `docs/`: architecture decisions index ([docs/decisions.md](docs/decisions.md), splitting into `docs/decisions/<domain>.md` as topics grow) and optional subsystem specs under `docs/specs/`.
- `Licenses/<Package>/LICENSE`: manual license texts. They override the licenses found in package checkouts.

Xcode uses file-system synchronized groups. Adding a file to a folder does not need a project file edit.

## Code

- 4-space indentation. Use `guard` and early returns.
- Prefer value types. Use a class when identity or the UIKit lifecycle requires it.
- Inject dependencies through initializers. Do not add singletons unless a platform API requires one.
- Add a type only together with its first production consumer.
- Do not store state that can be derived. Use computed properties.
- Prefer concrete defaults over optionals: `var onTap: () -> Void = {}`, `Date = .distantPast`, an `.idle` enum case.
- Add comments only when the reason is not obvious from the code.
- Check Apple documentation for new or changed APIs. Do not rely on memory for availability or signatures.

## UIKit

- Build views with Auto Layout in code. Install the view hierarchy in `viewDidLoad`.
- Keep lifecycle methods and action handlers small. Use explicit `apply`/`render` methods for state changes.
- Use diffable data sources for lists.
- Declare the section and item identifier enums of a diffable data source `nonisolated`. With `MainActor` default isolation, their `Hashable` conformance is otherwise main-actor isolated and cannot satisfy the `Sendable` requirement of the data source.
- Push for drill-in navigation. Present temporary flows modally, inside a `UINavigationController` when the flow can go deeper.
- Use semantic colors and Dynamic Type text styles.
- Split a large controller by responsibility with extensions such as `+Layout`, `+Actions`, or `+DataSource`.

## Localization

- `STRING_CATALOG_GENERATE_SYMBOLS` is `NO`. Keep using `String(localized:)` (or `LocalizedStringResource` / App Intents APIs) with natural English keys rather than generated string symbols, and keep the `en` value mirroring the key.
- Keep `en` and `zh-Hans` complete in `App/Resources/Localizable.xcstrings`. Update the catalog in the same change as the code.
- Run `mise strip-xcstrings`, then `mise validate-xcstrings`. The scripts cover `Localizable.xcstrings`, `InfoPlist.xcstrings`, and `AppShortcuts.xcstrings` (including App Intents strings, `stringSet` phrases, and cross-locale printf and `${param}` placeholder validation). A key built at runtime is invisible to the validator, so also register it as a literal.

## Build and Test

Always use `mise`. Do not call `xcodebuild` or `swift test` directly. Run `mise install` once to get the pinned SwiftFormat and xcbeautify.

| Task | Purpose |
| --- | --- |
| `mise check` | Run before each commit: `format-lint`, `validate-xcstrings`, `check-harness`, `test`, and `build-catalyst` when Mac Catalyst is on |
| `mise check-harness` | Check `AGENTS.md` byte budget, relative doc links, `docs/decisions.md`, UI-free `Packages/Core` import boundary, and monotonic source file-size ratchet (`.harness-ratchet.json`) |
| `mise build` | Build for iOS Simulator, and Mac Catalyst when enabled |
| `mise build-catalyst` | Build for Mac Catalyst only |
| `mise build-device` | Build for a generic iOS device |
| `mise run-ios` | Build for iOS Simulator, then install and launch on the newest iPhone simulator |
| `mise test` | `test-core` (`swift test` on macOS) and then `test-app` (hosted tests on a simulator) |
| `mise test-core` | Core package tests only (`TZ=UTC`); use for fast TDD |
| `mise format` / `mise format-lint` | Format or check Swift sources with SwiftFormat (`.swiftformat`) |
| `mise package-resolve` | Resolve packages and refresh `OpenSourceLicenses.md` (alias: `scan-license`) |
| `mise chore` | Strip strings, refresh licenses, format |
| `mise clean` | Remove `.DerivedData` and SwiftPM build output |

- Run one `mise` task at a time. Parallel agents share `.DerivedData` and `.build`.
- `run_xcodebuild.sh` fails on the exit code, compiler errors, compiler and build warnings, and xcodebuild failure summaries.
- `run_xcodebuild.sh` disables CLI index generation, pins unsigned Debug simulator and Catalyst builds to the host architecture, and enables Xcode's shared compilation cache (CAS) with `.DerivedData` prefix mapping (leaving `PROJECT_DIR` unmapped for `#filePath` tests). Override with `COMPILATION_CACHE_ENABLE_CACHING=NO`, `COMPILATION_CACHE_CAS_PATH=<dir>` (default: `~/Library/Developer/Xcode/DerivedData/CompilationCache.noindex`), or `COMPILATION_CACHE_LIMIT_SIZE=<size>` (default: `10G`).
- `run_xcodebuild.sh` passes `-skipMacroValidation`, so packages with Swift macros build on the command line. In Xcode, select **Trust & Enable** the first time you build such a package.
- Override defaults with environment variables: `CONFIGURATION=Release mise build`, `SIMULATOR_ID=<udid> mise test`, `ALLOW_DIRTY=1 mise package-resolve`.
- Builds do not sign by default. `SIGN=1 mise build-device` signs with the team in `Base.xcconfig` and lets xcodebuild update provisioning profiles.
- Scripts: bash only for thin wrappers, Python 3 with the standard library for anything that parses files. Do not add other script languages.
- Python scripts must run on Python 3.9, the `/usr/bin/python3` from the Xcode Command Line Tools on a fresh Mac.

## Tests

- Use Swift Testing.
- Test behavior and state changes, not titles, labels, or layout.
- Put most tests in `Packages/Core/Tests`. Hosted `AppTests` are for wiring that needs UIKit.
- `App.xctestplan` runs hosted tests in `en`/`US` with `TZ=UTC`, random execution order, and `-testing` (which short-circuits `SceneDelegate` so hosted tests skip building the root UI). Keep `AppDelegate.init()` free of heavy I/O, because hosted tests still instantiate `AppDelegate`. `mise test-core` also pins `TZ=UTC`.
- Put shared helpers in `AppTests/TestSupport/` when two or more test files need them.

## Keep Docs Current

- Treat `AGENTS.md` as a concise routing map (`<= 12 KB` soft / `<= 16 KB` hard, enforced by `mise check-harness`). Never list per-module type inventories or feature histories here.
- Record durable architectural choices and open items in [docs/decisions.md](docs/decisions.md) (splitting into `docs/decisions/<domain>.md` once a topic grows), and put subsystem invariants in `docs/specs/`. Update current truth in place rather than appending historical patches.
- Keep new source files cohesive and under the `.harness-ratchet.json` line budget (700 soft / 1000 hard). Never add inline bypass comments; register any legacy ceiling explicitly in `.harness-ratchet.json` with a reason.
