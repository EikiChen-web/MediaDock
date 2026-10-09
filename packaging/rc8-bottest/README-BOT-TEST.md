# MediaDock 0.3.0-beta2 RC8 BOT TEST BUILD

Pre-release / Testing. Unsigned installer; this is not a SEALED release.
Product commit: `36bbfbca8ab2b5fd4fa1099f0453e5740adb2c2b`. IPC 3.
`NETWORK_FIELD_VALIDATION = PARTIAL`.

Double-click `MediaDock-0.3.0-beta2-RC8-Setup.exe`, install for the current user, then use the **MediaDock RC8 BOT TEST BUILD** Start menu shortcut. Desktop shortcut is optional. No administrator, global Python, global PATH changes, associations, firewall changes or startup registration are required. Installation is offline. Configure the network explicitly in Settings before adding authorized tasks.

Default program directory: `%LOCALAPPDATA%\Programs\MediaDock-RC8-BOTTEST`.
The shortcut / `START-MediaDock.cmd` uses the supported `MEDIADOCK_DATA_DIR` child-process setting, with a fixed independent directory: `%LOCALAPPDATA%\MediaDock-BOTTEST\RC8`.
Portable `START-MediaDock.cmd` uses `%LOCALAPPDATA%\MediaDock-BOTTEST\RC8-Portable`.
Close normally and use **the same shortcut or START entry** to reopen the same database, settings, resume and downloads. Existing unrelated unmarked data is refused. No historical tasks are imported.

`MediaDock.exe` and all 37 sidecars are also present in the ZIP and run without Python. Direct EXE launch uses the product's ordinary `%LOCALAPPDATA%\MediaDock` default and bypasses the isolated launcher and its single-instance guard. Bots and isolated tests must use START / the shortcut. Do not launch the EXE against an existing user data root. A single BOT TEST launcher can run at a time; installation/uninstallation is refused while its processes are active.

Ordinary uninstall: Windows Installed apps → **MediaDock RC8 BOT TEST BUILD**, or `unins000.exe` in the installed program directory. Uninstall preserves all user data and downloads; there is no automatic data deletion option. Reinstall into the same program directory and use the same START entry. Do not delete data to test reinstall.

For standard silent installation, from PowerShell in the delivery directory:

```powershell
$setup = Join-Path $PWD 'MediaDock-0.3.0-beta2-RC8-Setup.exe'
$program = Join-Path $env:LOCALAPPDATA 'Programs\MediaDock-RC8-BOTTEST'
$log = Join-Path $env:TEMP 'MediaDock-RC8-BOTTEST-install.log'
$p = Start-Process -FilePath $setup -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/SP-',('/DIR="' + $program + '"'),('/LOG="' + $log + '"')) -PassThru -Wait
if ($p.ExitCode -ne 0) { throw "Installation failed: $($p.ExitCode). See $log" }
```

Silent uninstall (after closing the GUI normally):

```powershell
$program = Join-Path $env:LOCALAPPDATA 'Programs\MediaDock-RC8-BOTTEST'
$uninstall = Join-Path $program 'unins000.exe'
$p = Start-Process -FilePath $uninstall -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART') -PassThru -Wait
if ($p.ExitCode -ne 0) { throw "Uninstall failed: $($p.ExitCode)" }
```

The launcher invokes Windows PowerShell with a **process-only** execution-policy argument. It does not change permanent execution policy or environment variables. For a new owned bot directory you may invoke `Launch-MediaDock.ps1 -DataDirectory <absolute-new-local-directory>`; later invocations must reuse it. Do not point this option at user data. `-CheckOnly` validates payload without launching or creating data. These packaging controls require Windows x64, Windows PowerShell 5.1 / .NET and ordinary desktop access; hardened AppLocker policy can prevent their execution. No security policy is disabled.

Data layout: `mediadock.db`, `settings.json`, `cache`, `archives`, `downloads`; BT resume and partial files remain under the selected data root / BT download directory. Product logs appear in the GUI's log view and persisted task diagnostics; there is no claimed standalone product log file. Installer logs use `/LOG` (or Inno's default temporary setup log). Store bot reports and captured diagnostic exports in a separately owned test directory. Manual component updates may write bundled tool files in the program directory; do not run updates during frozen-identity tests. Ordinary startup, task downloads and persistence must not write database/cache/resume/downloads into the program directory.

The frozen product may check component update metadata on first startup according to its existing Settings; automatic installation is off. Installation itself does not fetch dependencies. Bots can disable startup update checks through **Settings → Components and diagnostics** and save the preference in their own test data root.

Verify delivery hashes:

```powershell
Get-FileHash -LiteralPath '.\MediaDock-0.3.0-beta2-RC8-Setup.exe' -Algorithm SHA256
Get-FileHash -LiteralPath '.\MediaDock-0.3.0-beta2-RC8-Portable.zip' -Algorithm SHA256
```

Compare to `MediaDock-0.3.0-beta2-RC8-SHA256.txt`; verify the installed / extracted 38 paths, lengths and hashes against `rc8-input-inventory.json`. GUI SHA: `8bed1c7f6e91cf7bc9064acc45c02788d19c4c67e3826cbc44b7e082e70de80f`. Host SHA: `72a1b6e945725050938ab6881e7901783a2f0e0c80afa0e779c9ca4a9f669461`.

Allowed bot operations: ordinary-user silent install/uninstall, component diagnostics, Settings save/reopen, workspace navigation, owned Loopback BT / HTTP / video fixtures, real output hash verification, normal close and same-data-root reopen/reinstall. Use fresh owned fixtures and record their identities. The provided validation distinguishes external fixture preparation from actual installed packaged GUI control and payload transfer.

Prohibited: import/start user history, use real user media or credentials, search/download copyrighted content without authority, record full signed URLs/Cookies/passkeys, change system networking or security, invoke updater, modify frozen candidates, run a second writer, force-kill shared daemons, claim public-network coverage from Loopback tests.

Still unvalidated/unsupported: public SOCKS comprehensive validation, SOCKS UDP, IPv6/uTP, web seeds and RC8 user real-task acceptance. Successful Tracker-list retrieval does not prove every Tracker works. See `LICENSE-AUDIT.md` and `licenses/license-provenance.json`: notices are supplemented, but exact corresponding-source/relinking obligations and every executable's embedded third-party inventory are **not fully certified**. This package must not be represented as ready for a public release.
