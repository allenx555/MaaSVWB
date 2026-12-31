# MaaSVWB AI development guide

## Project scope

MaaSVWB supports the Simplified Chinese clients of Shadowverse: Worlds Beyond on
Android emulators (CN), Windows HD (CN), Steam and Epic (global). It runs puzzles, battle
tutorials, daily queues and dungeon battles, and offers a read-only deck tracker.
MaaFramework provides recognition and input. Python handles navigation, semantic
actions and battle decisions. The Avalonia application under `gui/` is the official
desktop frontend.

## Find the relevant code

- For puzzle or tutorial content, match the ID in `assets/catalog/` to
  `assets/resource/solutions/<id>.json`. Check `docs/zh_cn/solution-format.md`,
  `assets/schemas/solution.schema.json` and `agent/solution_engine/` for action semantics.
- For daily queues, start with `assets/catalog/automation_tasks.json`, `agent/routine/`
  and `agent/daily/tasks.py`. Check `agent/runtime/navigation.py` for input guards
  and `agent/runtime/solo.py` for daily dungeon battles.
- For standalone dungeon decisions, see `assets/battle/profiles/` and
  `agent/battle_engine/`. Trace execution through `agent/runtime/dungeon_runner.py`,
  `dungeon_session.py` and `battle_runner.py`.
- For independent tracking, check `agent/runtime/tracker_runner.py`, `agent/tracker/`
  and `agent/card_data/`. Dungeon combat uses `assets/battle/card_catalog.json`.
- Trace desktop requests, stop handling and events through the GUI's
  `Services/AutomationRequest.cs` and `Services/AutomationService.cs`,
  `tools/run_android.py` and `agent/runtime/runner_cli.py`. The runner serves all
  four clients. Windows HD, Steam and Epic share a foreground mouse lock per session.
- `README.md` is the repository overview. `docs/release/README.md` ships as the
  standalone user manual. Keep setup and behavior consistent across both.
  Record solution coverage and platform-specific verification separately in
  `docs/zh_cn/solution-status.md`.
- `assets/interface.json` is generated. Change the relevant catalog, solution or
  `assets/interface.base.json`, then run `.venv/Scripts/python.exe tools/generate_interface.py`.

## MaaFramework skill

When changing `assets/interface.json`, `assets/resource/pipeline/`, MaaFramework
recognition/action configuration, Controller/Tasker integration, callbacks, or custom
Agent actions, use the project MaaFramework skill at
`.agents/skills/maaframework/SKILL.md`. Read that file completely before following its
references.

If the skill is absent, run `tools/setup_ai_dev.ps1`. Its exact upstream source and commit
are pinned in `tools/ai-tools.lock.json`. The downloaded reference is guidance only: the
current schemas under `deps/tools/`, `npx @nekosu/maa-tools check`, and project tests remain
the source of truth.

## Optional MCP tools

See `docs/zh_cn/develop/maasvwb-mcp.md` for the local MaaSVWB server. Check
`capabilities` first. Use offline validation for content checks. Only bind
authorized game targets, keep GUI and Runner control separate, and stop any
debug session you start. Verify the final state before retrying an action.

## Live emulator debugging

MaaMCP is an optional development tool, not a product dependency. Use it only when a task
benefits from inspecting a user-authorized emulator through screenshots, OCR, clicks, or
swipes. Do not control unrelated Windows applications. Prefer OCR before full screenshots,
stop background pipelines when finished, and never treat exploratory coordinate actions as
the final puzzle abstraction.

Record stable puzzle behavior as semantic solution actions such as `play_card`, `attack`,
and `select_target`. Keep raw coordinates in layouts or low-level fallback steps rather
than exposing them to solution authors.

## Required verification

For bug fixes and small changes, run only the smallest local regression test that
covers the change and any checks required by the affected components. For docs-only
changes, check the diff and affected links. Keep this scope for ordinary commits
and branch pushes. Run the full local suite for large version updates.

Before the first full Windows test run, including `-TagCI`, check the numbered
`GIT_CONFIG_VALUE_<n>` entries counted by `GIT_CONFIG_COUNT`. If any are empty or
missing, [run the tests in a child shell](docs/zh_cn/develop/testing.md#发标签前的本地-ci)
with `GIT_CONFIG_COUNT=0` there only. This prevents `git init` failures after
Python tests restore the environment. Leave the parent shell and Git config intact.

Before creating or pushing **any tag**, including a patch or prerelease, run
`./tools/test.ps1 -TagCI` locally for that tag. Use the full release checks in
[`check.yml`](.github/workflows/check.yml) regardless of the changed files.
Test the exact commit to be tagged in a clean checkout. For `cards-*` and
`decks-*`, run CI on the publisher's source checkout and validate the resource
snapshot with its publishing script before using `-Publish`.
If any required check fails or is incomplete, stop before tagging. Rerun the
full checks after fixes or a change of target. One passing run covers creation
and push of the same unchanged tag.

For changes under `gui/`, build with
`.dotnet/dotnet.exe build gui/MaaSVWB.Desktop/MaaSVWB.Desktop.csproj`.
See `docs/zh_cn/develop/testing.md` for targeted checks and release verification.
Report checks run, failures and untested behavior. Claim emulator success only for
steps observed on an authorized live device.

## Commit messages

Follow `docs/zh_cn/develop/pull_request_guidelines.md` for commit and squash titles.
Default to `type: imperative English summary` without a scope or trailing period.
Use `doc:` for documentation and AI guidance, `feat:` for new playable content or
capabilities, and `fix:` for corrections. Use the same type for branch prefixes
(e.g. `doc/video-authoring`). Keep each commit focused on one outcome.

## Release tags

When asked to tag a main application release or prerelease, keep the version as
the tag name and use `git tag -a --cleanup=whitespace`. Write the annotation in
Simplified Chinese from the changes since the previous published release, using
the same range as `tools/release_notes.py`. Start with a short title without the
version, then a blank line and user-facing bullets. Add `### 注意事项` only for
relevant upgrade steps, limitations or verification gaps. Follow the example in
[the release guide](docs/zh_cn/develop/how_to_develop.md#主程序标签说明).
Keep commit titles in English and leave published tags in place.

## Video-based puzzle authoring

For a puzzle video task, start with `docs/zh_cn/develop/video-solution-start.md`.
Start with the target case evidence, draft, relevant schema/actions and one nearby
solution. Expand as needed to resolve uncertainties. Keep the current stage, evidence
paths and next unresolved step at the top of the case's `evidence.md`.
For draft-only requests, keep outputs under `artifacts/puzzle-video/` and do not connect
to the emulator. A video clear or a valid JSON file cannot establish a live clear.
