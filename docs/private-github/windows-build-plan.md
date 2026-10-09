# Windows build documentation audit and source-only plan

This is a prerequisite/entry-point audit, not a rebuild receipt or ready-to-run
build script. The current candidate and installer remain frozen and local.

## Existing inputs and entries

- `tools/manifest.json`: exact project-local runtime/media-tool versions,
  upstream asset URLs, SHA256 and licensing metadata. The binaries are ignored.
- `requirements.txt` / `pyproject.toml`: PySide6 6.11.1; product version 0.3.0b2.
- `requirements-bt-host.txt`: separate libtorrent 2.1.1 wheel SHA. Native modules
  stay outside the GUI interpreter. Do not silently substitute another wheel.
- `scripts/install.ps1`: developer environment bootstrap, not a product installer;
  requires the manifest-bound `.runtime/python` to have been provisioned first.
- `scripts/build.ps1`: GUI Nuitka entry, uses project-local dev environment and
  may fetch compiler inputs. Audit exact compiler/MSVC/MinGW/Nuitka versions and
  licenses before a new build; it is not run in this stage.
- `scripts/build_bt_host.py`, `build_bt_candidate.py`, `build_http_candidate.py`:
  native Host and candidate construction. Candidate identity/evidence lanes
  remain separately controlled; these are not default PR actions.
- `packaging/rc8-bottest/`: Inno configuration, launcher/Job source, notices,
  compiler provisioning and frozen-input packaging scripts. Original scripts
  bind a particular RC8 candidate, manifest and local evidence roots. They can
  reproduce that packaging lane only with those exact inputs available; a clean
  GitHub checkout does **not** contain the candidate or license collection.

## Submit and exclude

Include necessary source: `installer.iss`, `Launch-MediaDock.ps1`, `LauncherJob.cs`,
`build_installer.py`, `collect_licenses.py`, `provision_inno.py`, `README-BOT-TEST.md`,
`LICENSE-AUDIT.md`. Keep them byte-identical to the RC8 packaging receipt now.
Session-specific `validate_installer.py`, `read_components.ps1`, `program_acl.ps1`,
`diagnose_uninstall.py`, `finalize_delivery.py` are local qualification tools;
do not automatically stage the whole packaging directory. A later review can
parameterize test roots/receipts before including those drivers in shared CI.

Exclude all `tools/installer-build/`, `.runtime/`, `.venv*` environments, `.cache/`,
`dist/`, old `dist.pre-reinstall-*` builds, real metainfo, DB/settings/resume,
downloaded media, compiler binaries, vendor samples and tool caches. Preserve
all local files; exclusion is not deletion. Ignore additions and the installer
source allowlist are now applied in the local cleanup stage. The previous
INITIAL-PUBLISH-REVIEW.md remains the unchanged first-stage receipt.

## Documentation gaps to resolve before shared builds

Root README and tools/README.md now describe three Queues, BT Host/profiles,
HTTP stop uncertain, isolated data roots and actual bundled resolver behavior.
See ../windows-source-build.md for the reviewed source/build entry audit.
Public network/full real-task acceptance remains partial. The root MIT LICENSE
covers project source; bundled third
party software has separate terms. The existing `LICENSE-AUDIT.md` discloses
unverified corresponding-source/relinking and embedded-notice obligations.

For genuinely repeatable contributor builds, still needed: a clean-machine
bootstrap recipe, full build dependency/compiler lock, architecture/native ABI
checks, generic staging/receipt parameters, independently obtained notices,
and a fresh clean-checkout build/GUI test. Current dependency ranges and upstream
notice fetching do not promise byte-for-byte reproducibility. None of these
missing validations is replaced by the RC8 candidate's previous local PASS.
