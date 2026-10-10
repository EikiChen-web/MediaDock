# RC9 Stage C: independent BT import and explicit queued consent

The compact main BT input opens an owned, resizable QQuickWindow. The native-index tree owns its scroll area and the directory/actions footer stays fixed. Settings geometry policy is reused for per-kind window bounds and persisted size; unavailable-monitor coordinates are clamped. Escape/close invalidate preview generations and return activation to the visible owner. Closing an import window never stops a registered task.

The submission UUID is captured by the window. A success signal is emitted once, only after database/queue registration and the same task's model visibility ACK. A failed registration retains the selection and edited directory. A task whose creation succeeded but whose initial Start request failed remains the same visible task and is retried there. Closing before registration prevents late results from creating a task.

Only Queue is now an explicit persisted `user_start_required` intent at the UI creation boundaries for BT, HTTP, video and playlist entries. Existing core enqueue callers retain their original contract. Automatic pumping, network changes, policy changes and application restore cannot admit held rows. Start, Resume, Retry and scoped Start All are explicit user admission through the existing queue/profile/slot/writer gates. Failed admission persistence keeps the previous hold. Normal-exit recovery does not confer consent on a held row.

`cwindows1010b.xml`: 44 passing directed tests including Light/Dark owned windows, footer bounds, failure preservation, matching UUID/visible ACK, cancellation, late-result cleanup, persisted three-engine holds, explicit scoped start, disk-write failure and Stage A regressions. Original `cwindows1010a.xml` records two fixture failures because programmatic text assignment did not emit the user-edit signal; actual keyboard paste now exercises that boundary. Neither the original assertions nor failure receipt were discarded.

Related regression `ctarget1010c.xml`: **303 passed**, exit 0, 299.02 seconds. Independent read-only Stage C review is PASS, with no blocking findings. Its three additional recommended tests (playlist Only Queue persistence, held Pause/Resume and failed Retry) pass in `cextra1010d.xml`. AST and `git diff --check` pass; no PowerShell source changed. Stage C source gate: PASS.

Complete packaged window acceptance remains pending for the final RC9 candidate. The existing-task file manager and its native lifecycle are Stage E work, not covered by this stage's PASS.
