# Modern.UIKit

[![CI](https://github.com/Zach677/Modern.UIKit/actions/workflows/ci.yml/badge.svg)](https://github.com/Zach677/Modern.UIKit/actions/workflows/ci.yml)

> Agent-native, programmatic UIKit starter for iOS 26 apps.

Modern.UIKit pairs a clean Xcode workspace template with a `uikit-starter` agent skill that scaffolds a new repository from `template/`. Each generated app ships with `AGENTS.md`, `mise` tasks, and CLI-friendly build, localization, and test scripts so coding agents can work without clicking through Xcode.

## Start with an AI Agent

Give this prompt to Codex, Claude Code, or another coding agent. Replace the app name and bundle ID:

```text
Create a new iOS app from https://github.com/Zach677/Modern.UIKit.
Clone it to a temporary directory and follow skills/uikit-starter/SKILL.md.
App name: <AppName>
Bundle ID: <com.example.AppName>
```

To use the skill again without the prompt, install it with `npx skills add Zach677/Modern.UIKit --skill uikit-starter -g -y`, or copy or symlink `skills/uikit-starter` into the skills folder of your agent. Then ask: `Use $uikit-starter to create a new UIKit app named MyApp with bundle ID com.example.MyApp.`

## Create a Project

The skill copies `template/` into a new local repository, creates the GitHub repository, and sets the app identity in `Configuration/Base.xcconfig`. The project, target, and scheme keep the fixed name `App`. Only the workspace file takes the repository name.

Without an agent, run the script from a local checkout:

```bash
python3 skills/uikit-starter/scripts/create_project.py \
    --repo MyApp --bundle-id com.example.MyApp --template-dir template --parent-dir ~/Developer
```

## What's included

- UIKit scene lifecycle through `@main AppDelegate` and `SceneDelegate`. No storyboards; the launch screen uses the `UILaunchScreen` key.
- iOS 26, Swift 6 with `MainActor` default isolation.
- iPhone only by default. Pass `--ipad` or `--mac-catalyst` (with optional `--app-category`, default `public.app-category.utilities`) when you create the app. `--mac-catalyst` enables iPad, sets `SUPPORTS_MACCATALYST` and `APP_CATEGORY` in `Base.xcconfig`, and adds App Sandbox entitlements, Hardened Runtime, and `INFOPLIST_KEY_LSApplicationCategoryType` to the `App` target (see [template/AGENTS.md](template/AGENTS.md) to enable it manually later).
- `Packages/Core` local package for UI-free logic, tested with `swift test` on macOS (`TZ=UTC`).
- Hosted Swift Testing target, shared test plan (`en`/`US`, `TZ=UTC`, random order, `-testing`), and an Xcode workspace.
- Shared xcconfig files for identity, signing, and version, plus a minimal `PrivacyInfo.xcprivacy` manifest.
- Fast CLI builds (`Scripts/run_xcodebuild.sh`) with Xcode's shared compilation cache (CAS), `.DerivedData` prefix mapping for cross-worktree hits, CLI index generation disabled, single-architecture unsigned Debug simulator/Catalyst builds, and warning-as-failure log checks.
- Repository harness (`mise check-harness`) that enforces `AGENTS.md` byte budgets, relative doc links, `docs/decisions.md`, a UI-free `Packages/Core` import boundary, and a monotonic source file-size ratchet (`.harness-ratchet.json`).
- Optional `--author` (with optional `--timezone`, default `UTC`) installs a multi-contributor `.githooks/pre-commit` hook that adds headers only to newly added Swift files without editing `.swiftformat`.
- String catalog with `en` and `zh-Hans`, `STRING_CATALOG_GENERATE_SYMBOLS = NO`, and validators for `Localizable`, `InfoPlist`, and `AppShortcuts` catalogs.

## Requirements

- Xcode with the iOS 26 SDK or later
- `mise`
- `gh` to create the GitHub repository; run `mise install` in `template/` or in the app for the pinned SwiftFormat (`0.64.8`) and xcbeautify (`3.2.1`)

## Development

Open `template/ModernUIKit.xcworkspace`, or use:

```bash
cd template
mise install    # pinned SwiftFormat and xcbeautify
mise tasks
mise run-ios
cd ..
mise check      # run before each commit: tooling tests, then a generated app's mise check
```

```text
template/                     the app; each generated app is a copy of it
  AGENTS.md                   app rules (CLAUDE.md is a symlink to it)
  mise.toml                   pinned tools and app build/test/check tasks
  .harness-ratchet.json       doc budgets, Core import boundary, and file-size ratchet
  App/                        UIKit app: Application/, Interface/, Resources/
  AppTests/                   hosted Swift Testing tests
  Packages/Core/              UI-free logic, tested with swift test
  Configuration/              xcconfig: identity, platforms, signing, version
  Scripts/                    build, simulator, license, localization, and harness scripts
  docs/                       architecture decisions index (decisions.md)
  Licenses/                   manual license overrides
skills/uikit-starter/         the agent skill that creates new projects
Tests/Scripts/                tests for template/Scripts
```

See [template/AGENTS.md](template/AGENTS.md) for the app rules and [HACKING.md](HACKING.md) for template maintenance.

## Contributing

Bug reports and small, focused pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for details.

## Acknowledgements

Modern.UIKit draws from [MuseAmp](https://github.com/Lakr233/MuseAmp), including its workspace-first Xcode workflow, maintenance scripts, test-plan setup, and log-aware build automation.

## License

Modern.UIKit is licensed under the MIT License. See [LICENSE](LICENSE).
