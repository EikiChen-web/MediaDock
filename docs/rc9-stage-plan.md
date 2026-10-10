# RC9 execution boundaries

Worktree branch: feature/bt-file-management, from main 8b8eb7a3c485190a0fe3fff032237acd5f77942e.

Stage A: prove and independently fix normal-exit recovery, including a complete packaged GUI gate.
Dependent stages B through F begin only after the C1 recovery gate passes.

Main, all old tags, RC1-RC8 candidates, BOT TEST packages, sealed assets and existing user data remain protected.
No push, main merge, tag, archive or Release. The primary untracked credential report remains local.

Each stage keeps its original failure evidence, scoped commit and test results.
Source GUI, packaged Host and full packaged MediaDock.exe evidence are reported separately.
