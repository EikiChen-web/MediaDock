# Private GitHub collaboration review draft

Baseline: `36bbfbca8ab2b5fd4fa1099f0453e5740adb2c2b`; version 0.3.0-beta2, IPC 3.
This local cleanup stage prepares reviewed source changes only. No repository, remote, commit,
push, history rewrite, tag, archive, Release, candidate rebuild or data deletion.

## Structure and working agreement

Keep `src/`, `tests/`, `scripts/`, `docs/`, `tools/manifest.json`, dependency
descriptors and `LICENSE` as the source collaboration boundary. Keep `.github/`
templates and reviewed CI, and necessary source in `packaging/rc8-bottest/`.
Compiler/runtime executables, candidate bundles, installer ZIP/EXE, local test
receipts, databases, downloads and credentials remain outside Git.

History retention is **OWNER_APPROVED**. Preserve every original commit and tag;
do not orphan, squash, rebase or rewrite. Propose the four existing source branches
and five existing tags listed in LOCAL-CLEANUP-REVIEW.md, with the active feature
branch as the initial default. A future main can share/advance the same history
after separate authorization; no new branch is created here. Re-freeze exact
publish OIDs after any approved cleanup commit. Exclude all refs/codex/* trees,
reflogs, unreachable objects and local data/evidence; never mirror all refs.

One Issue defines ownership, scope, baseline and acceptance criteria. Each
agent works on its own `codex/` or `grok/` branch; it does not alter another
agent's work. PRs name exact source/GUI/Host identities and distinguish source,
source GUI + packaged Host, external fixture drivers and complete packaged GUI.
Keep FAIL/SKIP/NOT_EXECUTED and public-network PARTIAL visible. The owner controls
merge, protected branches, tags, artifact distribution and real-task authority.

## Minimal Bot access

| Role | Repository permissions | Allowed operation |
|---|---|---|
| Test/reporter, initial default | Metadata read, Contents read, Issues write; PR read if needed | Read source, post bounded redacted Issue evidence |
| Independent reviewer | Contents read, PR read | Supply review text to human; no source writes or self-approval |
| Later scoped fixer | Separate approval; Contents write and PR write for this repository only | Own branch/PR through controlled tools, human review required |

Prefer a GitHub App installed on **only this private repository**, with separate
Grok Dot/Codex identities and short-lived installation credentials. A narrowly
scoped, expiring fine-grained PAT is a fallback if the actual integration
supports it; avoid classic broad `repo` tokens, shared personal credentials,
organization membership/admin, secrets, workflows, Actions write, deployments
and bypass permissions. Do not create or store credentials during this review.

Verify Grok Dot's actual connector capabilities and data processing policy
before granting access; this plan does not assert a connector exists or that
its scopes are sufficiently granular. A private repository still exposes code,
history and permitted Issue data to the authorized external agent/provider.

Contents write is broader than "push my branch": it can also authorize tag and
Release API operations. Permissions alone do not enforce the stated prohibition.
Use human-approved controlled publishing tools and repository rules, with no
Bot bypass role; otherwise keep Bots read/report-only. Configure protected refs,
tag restrictions and approval requirements only after confirming the owner's
private-repository plan supports those features. No Bot auto-merge or release.

## Windows CI proposal

`windows-source-ci.yml` is JSON-formatted YAML, manually triggered only, with
SHA-pinned official checkout/setup-python actions, read-only GITHUB_TOKEN,
no retained checkout credentials, no secrets and no artifact publishing.
It uses Windows 2022 + Python 3.12, the existing PySide6 6.11.1 pin and pytest
9.1.1 from the locally validated environment. Each run uses a new repository-local
pytest temporary directory; existing test evidence is never reused or removed.
It performs selected source
regressions and tracked PowerShell syntax checks, **not** native/package/full
GUI acceptance. Cloud execution and clean-runner dependency installation have
not been performed. Hosted Python is CI-only, not a change to product runtime.

After owner authorization and a successful hosted pilot, consider enabling
`pull_request` for source checks. Do not use `pull_request_target`, privileged
workflow_run chains or persistent self-hosted runners to execute PR code.
Full pytest needs additional qualified tools/native-host inputs and must report
skips honestly. Packaging and desktop stress remain separately approved lanes:
owned Loopback/HTTP/video fixtures, frozen binaries, output hashes, normal Job
cleanup and same-DB reopening. A source CI green result is never a release gate.

## Upload review decisions

History retention alone is approved. Owner must still approve repository/account/name/private visibility, exact default
branch and ref set, author-email/privacy exposure, historical sample credentials
and test-only key exceptions, screenshot/diagnostic disclosure, proposed ignore
rules and file allowlist, external agent access, CI permissions/cost and artifact
licensing obligations. This document is not authorization to perform those steps.

Primary references checked 2026-10-09:

- [GitHub large-file limits](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github)
- [GitHub App permissions](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/choosing-permissions-for-a-github-app)
- [Fine-grained token endpoint permissions](https://docs.github.com/en/rest/authentication/permissions-required-for-fine-grained-personal-access-tokens)
- [Safe PR workflows](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target)
- [Checkout v7.0.1 pinned commit](https://github.com/actions/checkout/commit/3d3c42e5aac5ba805825da76410c181273ba90b1)
- [Setup Python v7.0.0 pinned commit](https://github.com/actions/setup-python/commit/5fda3b95a4ea91299a34e894583c3862153e4b97)
