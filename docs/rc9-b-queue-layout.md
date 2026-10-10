# RC9 Stage B: task queue first

Stage A is qualified separately in `rc9-c1-recovery.md`. Stage B changes only source UI layout and the per-workspace view preference. Product version and IPC are unchanged.

The duplicate concurrency summary and its container are removed. Navigation uses actual running slots from the existing independent coordinator. The three compact input areas are 56 logical pixels high. Options and batch imports remain available; the task list owns its remaining-height viewport and virtualized scrolling.

Cards are 108 px with a 12 px progress bar. Lists use stable task identities and the same incremental models. View choice is saved independently for video, HTTP and BT, with failed-write rollback. Menus and deletion confirmation retain their original task identity when delegates change. The disk-space footer remains available.

The single route badge identifies the current workspace's default route. Direct does not display an unrelated proxy failure, and BT shows its actual profile in its workspace. Per-task routes remain authoritative for existing tasks.

Source QML matrix evidence: two themes, 1366x768 and 1920x1080 synthetic available areas, and scales 1 / 1.25 / 1.5, with 16 HTTP, 16 video and 12 BT fixture tasks. The existing lifecycle gate prevents this geometry fixture from granting transfer consent. At the 1366x768 / scale 1 case:

| Workspace | Input height | Task viewport | Fully visible cards | Fully visible list rows |
|---|---:|---:|---:|---:|
| Video | 56 | 533 | 4 | 8 |
| HTTP | 56 | 533 | 4 | 8 |
| BT | 56 | 543 | 4 | 6 |

The BT list currently reserves a line for its recovery/discovery description. Stage F will unify that description; it is not discarded for a density statistic.

`blfix100f.xml`: 21 passed / 2 test-navigation failures. `blfix100g.xml`: those two corrected modal-navigation tests passed. Preference persistence, rollback, no model reset, virtualized overflow scrolling, control bounds, route semantics and Settings footer checks pass. Original failure receipts remain in `.cache/rc9/B-SOURCE-FAILURES.md`.

Combined related regression `btarget1010m.xml`: **210 passed**, exit 0, 129.51 seconds. Python AST and `git diff --check` pass. No PowerShell source changed in this stage. Independent read-only review A found two P2 issues (batch single-URL naming and preference-selector rollback); focused fixes and actual QML keyboard/pointer regressions close both. Review B is PASS. Original test/tool failures remain intact in local receipts.

Full packaged RC9 layout/stress and RC8/RC9 screenshots are NOT_EXECUTED at this stage. These source tests are not physical DPI or packaged GUI acceptance. Stage B source gate: PASS; final packaged gate: pending.

Stage C will replace the intermediate BT overlay with an independent resizable window and implement persisted Only Queue consent. Stage E provides the separate existing-task file manager. Stage F supplies the remaining action and status unification.
