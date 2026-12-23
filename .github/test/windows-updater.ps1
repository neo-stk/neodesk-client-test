# The in-app updater of NeoDesk Desktop on Windows (test repo only). A dev
# build of a release run (version <x.y.z>-dev.<n>) is older than the
# published release of the same version, so the app's own updater must find
# the newest release on GitHub, check its signature and install it by itself
# after the service starts: a stable release on either channel (the MSI
# takes it on Stable, the exe on Beta), a release candidate on Beta only.
# With Install updates automatically turned off it must leave the app alone.
# Runs for the MSI and for the exe install.
# Env: NEW_DESKTOP (the dev build's MSI and exe), TARGET (the newest
# release, which Beta takes), STABLE (the newest without a suffix), OUT.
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
# is older than the plain one. A dev build sorts before every rc.
function Version-Key($v) {
  $core, $pre = $v -split '-', 2
  $n = [version]$core
  $rank = if (-not $pre) { 99999 } elseif ($pre -match '^rc\.(\d+)$') { 1 + [int]$Matches[1] } else { 0 }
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

# --- MSI ---
$p = Start-Process msiexec.exe -ArgumentList @('/i', "`"$($msi.FullName)`"", '/qn', '/norestart', '/l*v', "`"$(Join-Path $env:OUT 'msi-install.log')`"") -Wait -PassThru
Info 'MSI install exit' $p.ExitCode
$null = Wait-Service-Runs
Run-Stages 'msi:' 'Stable'
$code = (Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall' -ErrorAction SilentlyContinue |
  Where-Object { $_.PSChildName -like '{*}' } | ForEach-Object { Get-ItemProperty $_.PSPath } | Where-Object { $_.DisplayName -eq 'NeoDesk Desktop' } | Select-Object -First 1).PSChildName
if ($code) { Start-Process msiexec.exe -ArgumentList @('/x', $code, '/qn', '/norestart') -Wait }
Start-Sleep 5
Info 'after the MSI uninstall' "$((Uninstall-Entries) -join '; ') / $(Test-Path $app)"
# The exe stage starts as a new computer: no settings of the MSI stage
# (removal keeps them) and nothing in the temp folders.
Remove-Item -Recurse -Force "$env:ProgramData\NeoDesk Desktop" -ErrorAction SilentlyContinue
Get-ChildItem "$env:WINDIR\SystemTemp", "$env:WINDIR\Temp" -Force -ErrorAction SilentlyContinue |
  Where-Object { $_.Name -like 'neodesk-*' -or $_.Name -like '.neodesk-*' } | Remove-Item -Force -ErrorAction SilentlyContinue

# --- exe ---
$p = Start-Process $exe.FullName -ArgumentList '--silent-install' -PassThru
if (-not $p.WaitForExit(240000)) { Info 'exe install still running' '' }
$null = Wait-Service-Runs
Run-Stages 'exe:' 'Beta'

Write-Host "== results"; Get-Content $results
if (Select-String -Path $results -Pattern '^FAIL' -Quiet) { exit 1 }
exit 0
