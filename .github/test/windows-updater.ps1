# The in-app updater of NeoDesk Desktop on Windows (test repo only). A dev
# build of a release run (version <x.y.z>-dev.<n>) is older than the
# published release of the same version, so the app's own updater must find
# the newest release on GitHub, check its signature and install it by itself
# after the service starts: a stable release on either channel (the MSI
# takes it on Stable, the exe on Beta), a release candidate on Beta only.
# With Install updates automatically turned off it must leave the app alone.
# Runs for the MSI and for the exe install, each with its two firewall rules
# and installed with FIREWALLRULES=0: the update keeps two rules or none
# (neodeskapp/neodesk#1173). The MSI without rules needs a target that knows
# the choice, so one after 1.6.1.
# Env: NEW_DESKTOP (the dev build's MSI and exe), TARGET (the newest
# release, which Beta takes), STABLE (the newest without a suffix), OUT.
# With NEXT, the packages of a newer build run, that build is the newest
# release instead: this machine stands in for GitHub (stand_in_desktop.py,
# fake_github.py) and all four installs update to it on Beta.
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force -Path $env:OUT | Out-Null
$results = Join-Path $env:OUT 'results.txt'
Set-Content -Path $results -Value '' -Encoding utf8
function Record($kind, $name, $detail = '') { $line = "$kind`t$name`t$detail"; Add-Content -Path $results -Value $line -Encoding utf8; Write-Host $line }
function Check($name, [scriptblock]$test, $detail = '') { $ok = $false; try { $ok = [bool](& $test) } catch { $detail = "$detail $($_.Exception.Message)" }; if ($ok) { Record PASS $name $detail } else { Record FAIL $name $detail } }
function Info($name, $detail) { Record INFO $name "$detail" }

$dir = Join-Path $env:ProgramFiles 'NeoDesk Desktop'
$app = Join-Path $dir 'neodesk.exe'
$service = 'NeoDesk Desktop'
function Opt($key) { (& $app --option $key 2>$null | Select-Object -Last 1) }
function Set-Opt($key, $value) { & $app --option $key $value 2>$null | Out-Null }
function Get-Id { (& $app --get-id 2>$null | Select-Object -Last 1) }
# The version the app reports; the exe's file version has no pre-release suffix.
function Installed-Version { (& $app --version 2>$null | Select-Object -Last 1) }
function Uninstall-Entries {
  foreach ($root in 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall') {
    Get-ChildItem $root -ErrorAction SilentlyContinue | ForEach-Object { Get-ItemProperty $_.PSPath } |
      Where-Object { $_.DisplayName -like 'NeoDesk*' } | ForEach-Object { "$($_.PSChildName)=$($_.DisplayName) $($_.DisplayVersion)" }
  }
}
# Every firewall rule for the installed program, whatever its name.
function Firewall-Rules {
  @(Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue | Where-Object { $_.Program -eq $app } | Get-NetFirewallRule |
    ForEach-Object { "$($_.DisplayName)|$($_.Direction)|$($_.Action)|$($_.Enabled)" })
}
function Check-Firewall($kind, $when) {
  $rules = @(Firewall-Rules)
  $wanted = if ($script:firewall) { 2 } else { 0 }
  Check "$kind exactly $wanted firewall rules for the installed program $when" { $rules.Count -eq $wanted } ($rules -join ', ')
  if ($env:NEXT) {
    $saved = (Get-ItemProperty 'HKLM:\SOFTWARE\NeoDesk\NeoDesk Desktop' -ErrorAction SilentlyContinue).FIREWALLRULES
    Check "$kind the firewall choice is saved $when" { "$saved" -eq $(if ($script:firewall) { '1' } else { '0' }) } "'$saved'"
  }
}
function Processes {
  Get-CimInstance Win32_Process -Filter "Name='neodesk.exe'" -ErrorAction SilentlyContinue |
    ForEach-Object { "$($_.ProcessId)/s$($_.SessionId) $($_.CommandLine)" }
}
# The app's logs: the service and its --server run as SYSTEM.
$logRoots = @(
  "$env:ProgramData\NeoDesk Desktop\log",
  "$env:WINDIR\System32\config\systemprofile\AppData\Roaming\NeoDesk Desktop\log",
  "$env:WINDIR\ServiceProfiles\LocalService\AppData\Roaming\NeoDesk Desktop\log",
  "$env:APPDATA\NeoDesk Desktop\log"
)
function Save-Logs($stage) {
  $to = Join-Path $env:OUT ("logs-$stage" -replace '[^A-Za-z0-9-]', '')
  New-Item -ItemType Directory -Force -Path $to | Out-Null
  foreach ($root in $logRoots) {
    if (Test-Path $root) {
      $name = ($root -replace '[:\\ ]', '_')
      Copy-Item -Recurse -Force $root (Join-Path $to $name) -ErrorAction SilentlyContinue
    }
  }
}
function Log-Lines($pattern) {
  foreach ($root in $logRoots) {
    Get-ChildItem $root -Recurse -Filter '*.log' -ErrorAction SilentlyContinue |
      Select-String -Pattern $pattern -ErrorAction SilentlyContinue | ForEach-Object { $_.Line }
  }
}
# Installers and partial downloads of the updater in the temp folders of
# SYSTEM (the updater's) and of the person.
function Temp-Files {
  Get-ChildItem "$env:WINDIR\SystemTemp", "$env:WINDIR\Temp", $env:TEMP -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'neodesk-*' -or $_.Name -like '.neodesk-*' -or $_.Name -like 'neodesk_verified*' } |
    ForEach-Object { "$($_.FullName) $($_.Length) $($_.LastWriteTime.ToString('HH:mm:ss'))" }
}
function Restart-App {
  Restart-Service $service -Force -ErrorAction SilentlyContinue
  Start-Sleep 5
  Info 'processes after the restart' ((Processes) -join ' | ')
}
function Wait-Service-Runs {
  for ($i = 0; $i -lt 120; $i++) {
    if ((Get-Service $service -ErrorAction SilentlyContinue).Status -eq 'Running') { return $true }
    Start-Sleep 1
  }
  return $false
}
# Waits up to $seconds for the installed version to become $want.
function Wait-Version($want, $seconds) {
  $until = (Get-Date).AddSeconds($seconds)
  while ((Get-Date) -lt $until) {
    if ((Installed-Version) -eq $want) { return $true }
    Start-Sleep 10
  }
  return $false
}

# Off within the 30 seconds an updater waits after its start, so nothing
# updates before the checks that need the dev build.
function Updates-Off($kind) {
  $until = (Get-Date).AddSeconds(25)
  do { Set-Opt 'allow-auto-update' 'N'; $now = Opt 'allow-auto-update'; if ($now -ne 'N') { Start-Sleep 1 } } while ($now -ne 'N' -and (Get-Date) -lt $until)
  Check "$kind automatic updates are off before the first check" { $now -eq 'N' } "$now"
}
# <x.y.z>-<suffix> as something -gt and -eq compare: a version with a suffix
# is older than the plain one. A dev build sorts before every rc, and by its
# number among dev builds.
function Version-Key($v) {
  $core, $pre = $v -split '-', 2
  $n = [version]$core
  $rank = if (-not $pre) { 99999 } elseif ($pre -match '^rc\.(\d+)$') { 50000 + [int]$Matches[1] } elseif ($pre -match '^dev\.(\d+)$') { [int]$Matches[1] } else { 0 }
  '{0:D5}.{1:D5}.{2:D5}.{3:D5}' -f $n.Major, $n.Minor, $n.Build, $rank
}
function Newer($a, $b) { $a -and (Version-Key $a) -gt (Version-Key $b) }

# On $channel with automatic updates on: the updater installs $want by itself.
function Update-To($kind, $channel, $want, $id) {
  Set-Opt 'update-channel' $channel.ToLower()
  $stored = Opt 'update-channel'
  Set-Opt 'allow-auto-update' 'Y'
  Restart-App
  $updated = Wait-Version $want 600
  Save-Logs "$kind-$channel"
  Info "$kind version after the wait" (Installed-Version)
  Info "$kind update lines in the logs" (((Log-Lines 'update|Update|release') | Select-Object -Last 40) -join ' || ')
  Check "$kind $channel installs $want by itself" { $updated }
  if (-not $updated) { return }
  Start-Sleep 20
  Check "$kind the service runs after the update" { (Get-Service $service -ErrorAction Stop).Status -eq 'Running' }
  Check "$kind same ID after the update" { (Get-Id) -eq $id }
  Check "$kind the channel stays $channel" { "$(Opt 'update-channel')" -eq "$stored" } "$stored / $(Opt 'update-channel')"
  Check "$kind a setting is kept" { (Opt 'updater-test-marker') -eq 'kept' }
  $entries = @(Uninstall-Entries)
  Info "$kind uninstall entries" ($entries -join '; ')
  Check "$kind one NeoDesk entry in Apps, of $want" { $entries.Count -eq 1 -and ($entries[0] -match [regex]::Escape($want.Split('-')[0])) }
  Check-Firewall $kind "after the update to $want"
  Info "$kind processes" ((Processes) -join ' | ')
  Info "$kind update files in the temp folders after the update" ((Temp-Files) -join ', ')
}

# $channel: the one that takes the release when both channels offer the same.
function Run-Stages($kind, $channel) {
  Updates-Off $kind
  $start = Installed-Version
  Info "$kind installed version" $start
  if (-not (Check-Older $kind $start)) { return }
  Check "$kind the service runs" { (Get-Service $service -ErrorAction Stop).Status -eq 'Running' }
  Set-Opt 'updater-test-marker' 'kept'
  $id = Get-Id
  Info "$kind ID" $id
  Check-Firewall $kind 'before the update'
  if (-not $script:firewall) {
    # The rest ran with the install that has the rules
    Update-To $kind $channel $env:TARGET $id
    return
  }

  # What an update leaves in SYSTEM's temp folder (the installer, the
  # verified copy msiexec ran, a partial download of an updater ended
  # mid-download), older than the hour a start leaves alone: the next start
  # of the build under test removes it. Before any update runs: the files
  # of a real one are younger and stay.
  $sysTemp = @("$env:WINDIR\SystemTemp", "$env:WINDIR\Temp") | Where-Object { Test-Path $_ } | Select-Object -First 1
  foreach ($name in @("neodesk-$($env:TARGET)-windows-x86_64.msi", "neodesk-verified-4321-1234567.msi", ".neodesk-$($env:TARGET)-windows-x86_64.exe.4321.1234567.download")) {
    $f = Join-Path $sysTemp $name
    Set-Content -Path $f -Value 'left over' -ErrorAction SilentlyContinue
    try { (Get-Item $f -Force).LastWriteTime = (Get-Date).AddHours(-2) } catch { }
  }
  Info "$kind leftovers planted" ((Temp-Files) -join ', ')

  # Beta with Install updates automatically off: no update.
  Set-Opt 'update-channel' 'beta'
  Info "$kind channel / auto update" "$(Opt 'update-channel') / $(Opt 'allow-auto-update')"
  Restart-App
  Start-Sleep 30
  $after = @(Temp-Files | Where-Object { $_ -notlike "$env:TEMP*" })
  Check "$kind a start removes the updater's leftovers from SYSTEM's temp folder" { $after.Count -eq 0 } ($after -join ', ')
  Start-Sleep 90
  Check "$kind Beta with automatic updates off keeps the dev build" { (Installed-Version) -eq $start } (Installed-Version)
  Save-Logs "$kind-off"

  if ($env:STABLE -eq $env:TARGET) {
    # The newest release is a stable one: both channels take it
    Update-To $kind $channel $env:TARGET $id
    return
  }
  if (Newer $env:STABLE $start) {
    Update-To $kind 'Stable' $env:STABLE $id
  } else {
    # Stable: the release candidate is no update.
    Set-Opt 'update-channel' 'stable'
    Set-Opt 'allow-auto-update' 'Y'
    Restart-App
    Start-Sleep 120
    Check "$kind Stable keeps the dev build" { (Installed-Version) -eq $start } (Installed-Version)
    Save-Logs "$kind-stable"
  }
  Update-To $kind 'Beta' $env:TARGET $id
}
function Check-Older($kind, $start) {
  $older = Newer $env:TARGET $start
  Check "$kind the build under test is older than the newest release" { $older } "$start / $($env:TARGET)"
  return $older
}

$msi = Get-ChildItem $env:NEW_DESKTOP -Filter 'neodesk-*-x86_64.msi' | Select-Object -First 1
$exe = Get-ChildItem $env:NEW_DESKTOP -Filter 'neodesk-*-x86_64.exe' | Select-Object -First 1
Info 'dev MSI / exe' "$($msi.Name) / $($exe.Name)"

function Msi-Code {
  (Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall' -ErrorAction SilentlyContinue |
    Where-Object { $_.PSChildName -like '{*}' } | ForEach-Object { Get-ItemProperty $_.PSPath } | Where-Object { $_.DisplayName -eq 'NeoDesk Desktop' } | Select-Object -First 1).PSChildName
}
# Removes the app and what a removal keeps (the settings) or an update
# leaves in the temp folders: the next install starts as on a new computer.
function Remove-App($kind) {
  $code = Msi-Code
  if ($code) { Start-Process msiexec.exe -ArgumentList @('/x', $code, '/qn', '/norestart') -Wait }
  elseif (Test-Path $app) { $null = (Start-Process $app -ArgumentList '--uninstall' -PassThru).WaitForExit(240000) }
  $until = (Get-Date).AddSeconds(60)
  while (((Test-Path $app) -or (Get-Service $service -ErrorAction SilentlyContinue)) -and (Get-Date) -lt $until) { Start-Sleep 1 }
  Check "$kind NeoDesk Desktop is removed for the next install" { -not (Test-Path $app) -and -not (Get-Service $service -ErrorAction SilentlyContinue) } ((Uninstall-Entries) -join '; ')
  Remove-Item -Recurse -Force "$env:ProgramData\NeoDesk Desktop" -ErrorAction SilentlyContinue
  Get-ChildItem "$env:WINDIR\SystemTemp", "$env:WINDIR\Temp" -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -like 'neodesk-*' -or $_.Name -like '.neodesk-*' } | Remove-Item -Force -ErrorAction SilentlyContinue
  # The firewall rules an install adds outlast its uninstall. Clear them by
  # both names (the old 'neodesk Service' of 1.6.1 and the current
  # 'NeoDesk Desktop Service') and by the program, so a following install
  # that chooses no rules starts at zero.
  foreach ($n in 'NeoDesk Desktop Service', 'neodesk Service') { Remove-NetFirewallRule -DisplayName $n -ErrorAction SilentlyContinue }
  @(Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue | Where-Object { $_.Program -eq $app } | Get-NetFirewallRule) | Remove-NetFirewallRule -ErrorAction SilentlyContinue
}

# This machine as GitHub, with the build in NEXT as its only release.
$key = Join-Path $env:OUT 'stand-in.key'
if ($env:NEXT) {
  $root = Join-Path $env:RUNNER_TEMP 'stand-in-releases'
  $fake = Join-Path $env:RUNNER_TEMP 'stand-in-github'
  python -m pip install --quiet cryptography
  $env:TARGET = python (Join-Path $PSScriptRoot 'stand_in_desktop.py') release $env:NEXT $root $key
  if ($LASTEXITCODE -ne 0) { Record FAIL 'the next build becomes a release' "$($env:TARGET)"; exit 1 }
  $env:STABLE = $env:TARGET
  python (Join-Path $PSScriptRoot 'fake_github.py') make-cert $fake
  certutil -addstore -f Root (Join-Path $fake 'ca.pem') | Out-Null
  Add-Content -Path "$env:WINDIR\System32\drivers\etc\hosts" -Value "`n127.0.0.1 github.com api.github.com # neodesk-no-releases"
  ipconfig /flushdns | Out-Null
  $server = Start-Process python -ArgumentList "`"$(Join-Path $PSScriptRoot 'fake_github.py')`" serve `"$root`" `"$fake`" 443" -PassThru -WindowStyle Hidden
  for ($i = 0; $i -lt 30 -and -not (Test-Path (Join-Path $fake 'ready')); $i++) { Start-Sleep 1 }
  $tags = try { @(Invoke-RestMethod 'https://api.github.com/repos/neodeskapp/neodesk-client/releases').tag_name } catch { "$_" }
  Check 'this machine stands in for GitHub with the next build as its release' { "$tags" -eq "desktop-v$($env:TARGET)" } "$tags"
}
# The installed app takes the stand-in's signature instead of the release key's.
function Trust-StandIn($kind) {
  Stop-Service $service -Force -ErrorAction SilentlyContinue
  $out = ''
  for ($i = 0; $i -lt 15; $i++) {
    Get-Process neodesk -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep 1
    $out = python (Join-Path $PSScriptRoot 'stand_in_desktop.py') trust (Join-Path $dir 'librustdesk.dll') $key 2>&1
    if ($LASTEXITCODE -eq 0) { break }
  }
  Check "$kind the installed app trusts the stand-in's key" { $LASTEXITCODE -eq 0 } "$($out | Select-Object -Last 1)"
  Start-Service $service
  $null = Wait-Service-Runs
}

$installs = @(
  @{ Kind = 'msi:'; Channel = 'Stable'; Firewall = $true },
  @{ Kind = 'exe:'; Channel = 'Beta'; Firewall = $true },
  @{ Kind = 'exe without firewall rules:'; Channel = 'Beta'; Firewall = $false }
)
if ($env:NEXT -or (Newer $env:TARGET '1.6.1')) {
  $installs += @{ Kind = 'msi without firewall rules:'; Channel = 'Beta'; Firewall = $false }
} else {
  Info 'msi without firewall rules' "skipped: the MSI of $($env:TARGET) adds its rules whatever the install chose"
}
# KIND: msi or exe, for a job of its own; empty runs both
$first = $true
foreach ($install in $installs | Where-Object { $_.Kind -like "$($env:KIND)*" }) {
  if (-not $first) { Remove-App $install.Kind }
  $first = $false
  $script:firewall = $install.Firewall
  $choice = @(if (-not $install.Firewall) { 'FIREWALLRULES=0' })
  if ($install.Kind -like 'msi*') {
    $log = 'msi-install' + $(if ($choice) { '-no-firewall' }) + '.log'
    $p = Start-Process msiexec.exe -ArgumentList (@('/i', "`"$($msi.FullName)`"", '/qn', '/norestart', '/l*v', "`"$(Join-Path $env:OUT $log)`"") + $choice) -Wait -PassThru
    Info "$($install.Kind) install exit" $p.ExitCode
  } else {
    $p = Start-Process $exe.FullName -ArgumentList (@('--silent-install') + $choice) -PassThru
    if (-not $p.WaitForExit(240000)) { Info "$($install.Kind) install still running" '' }
  }
  $null = Wait-Service-Runs
  if ($env:NEXT) { Trust-StandIn $install.Kind }
  Run-Stages $install.Kind $(if ($env:NEXT) { 'Beta' } else { $install.Channel })
}

if ($env:NEXT) {
  Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
  Copy-Item (Join-Path $fake 'requests.log') (Join-Path $env:OUT 'stand-in-requests.log') -ErrorAction SilentlyContinue
}
Write-Host "== results"; Get-Content $results
if (Select-String -Path $results -Pattern '^FAIL' -Quiet) { exit 1 }
exit 0
