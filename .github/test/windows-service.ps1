# The exe installer, its updates and the service (neo-stk/neodesk#1276, test
# repo only): the service runs, stays switched off or stays away as before,
# also after an update that was cut off, and the app did it itself, not the
# script. windows-service.yml says what each part does.
# Env: OLD (the released exe to update from), NEW and NEW_MSI (the new exe and
# MSI), PART (install, updates or hanging), OUT.
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force -Path $env:OUT | Out-Null
$results = Join-Path $env:OUT 'results.txt'
Set-Content -Path $results -Value '' -Encoding utf8
function Record($kind, $name, $detail = '') { $line = "$kind`t$name`t$detail"; Add-Content -Path $results -Value $line -Encoding utf8; Write-Host $line }
function Check($name, [scriptblock]$test, $detail = '') { $ok = $false; try { $ok = [bool](& $test) } catch { $detail = "$detail $($_.Exception.Message)" }; if ($ok) { Record PASS $name $detail } else { Record FAIL $name $detail } }

$service = 'NeoDesk Desktop'
$dir = Join-Path $env:ProgramFiles $service
$app = Join-Path $dir 'neodesk.exe'
$new = (& $env:NEW --version 2>$null | Select-Object -Last 1)
function Version { (& $app --version 2>$null | Select-Object -Last 1) }
function Run($file, $arguments, $seconds = 240) {
  $p = Start-Process $file -ArgumentList $arguments -PassThru
  if (-not $p.WaitForExit($seconds * 1000)) { $p.Kill(); return 'no end' }
  Start-Sleep 5; return $p.ExitCode
}
# Status, start type and program, "none" without the service
function State {
  $s = Get-CimInstance Win32_Service -Filter "Name='$service'"
  if (-not $s) { return 'none' }
  "$($s.State) $($s.StartMode) $($s.PathName)"
}
$running = "Running Auto `"$app`" --service"
function Wait-State($want, $seconds = 40) { for ($i = 0; $i -lt $seconds; $i++) { if ((State) -eq $want) { return $true }; Start-Sleep 1 }; return $false }
# What an installer leaves behind; the service removes it after an hour
function Leftovers { @(Get-ChildItem "$env:SystemRoot\Temp", $env:ProgramData -Filter 'neodesk-install-*' -Force -ErrorAction SilentlyContinue) }
# The lines that say the script had to do the service step, with the reason
function By-Script {
  Get-ChildItem "$env:ProgramData\$service", "$env:APPDATA\$service", "$env:SystemRoot\ServiceProfiles" -Recurse -Filter '*.log' -Force -ErrorAction SilentlyContinue |
    Select-String "couldn't set up its service itself" | ForEach-Object { $_.Line.Trim() }
}
function Remove-App {
  if (Test-Path $app) { Run $app '--uninstall' 120 | Out-Null }
  for ($i = 0; $i -lt 40 -and ((State) -ne 'none' -or (Test-Path $app)); $i++) { Start-Sleep 1 }
  Remove-Item "$env:ProgramData\$service", "$env:APPDATA\$service" -Recurse -Force -ErrorAction SilentlyContinue
}
# The old app, with the service in the state the person left it in
function Install-Old($what) {
  Remove-App
  $code = Run $env:OLD '--silent-install'
  Check "${what}: the old app is installed and its service runs" { $code -eq 0 -and (Wait-State $running) } "exit $code, $(Version), $(State)"
  # Or it takes the newest release from GitHub in between
  & $app --option allow-auto-update N 2>$null | Out-Null
}
function Update($what, $want) {
  $code = Run $env:NEW '--update'
  Check "${what}: the update is installed" { (Version) -eq $new } "exit $code, $(Version)"
  $reached = Wait-State $want
  # Nothing may start it later either
  Start-Sleep 12
  Check "${what}: the service is as before" { $reached -and (State) -eq $want } "wanted '$want', is '$(State)'"
}

# The app's entry under Apps and its shortcuts, with what they hold
$entry = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$service"
$menu = Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs'
function Shortcuts { "$menu\$service\$service.lnk", "$menu\$service\Uninstall $service.lnk", "$menu\Startup\$service Tray.lnk", "$env:PUBLIC\Desktop\$service.lnk", "$dir\Uninstall $service.lnk" | Where-Object { Test-Path $_ } }
function In-Windows {
  $shell = New-Object -ComObject WScript.Shell
  $key = Get-ItemProperty $entry -ErrorAction SilentlyContinue
  $key.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' -and $_.Name -notin 'EstimatedSize', '(default)' } | Sort-Object Name | ForEach-Object { "$($_.Name)=$($_.Value)" }
  Shortcuts | ForEach-Object { $l = $shell.CreateShortcut($_); "$_ -> $($l.TargetPath) $($l.Arguments) $($l.IconLocation)" }
}

# What the app notes under its own key: the version and the firewall choice
$noted = "HKLM:\SOFTWARE\NeoDesk\$service"
$notes = { $k = Get-ItemProperty $noted -ErrorAction SilentlyContinue; "$($k.Version) $($k.FIREWALLRULES)" }
# The registry refuses the app's own key, and takes it again
function Refuse-Notes {
  $acl = Get-Acl $noted
  foreach ($sid in 'S-1-5-18', 'S-1-5-32-544') { $acl.AddAccessRule([Security.AccessControl.RegistryAccessRule]::new([Security.Principal.SecurityIdentifier]::new($sid), 'SetValue, CreateSubKey, Delete', 'Deny')) }
  Set-Acl $noted $acl
}
function Take-Notes {
  # Set-Acl opens the key for writing, which is what the rule refuses
  $k = [Microsoft.Win32.Registry]::LocalMachine.OpenSubKey("SOFTWARE\NeoDesk\$service", 'ReadWriteSubTree', 'ReadPermissions, ChangePermissions')
  $acl = $k.GetAccessControl()
  $acl.Access | Where-Object AccessControlType -eq 'Deny' | ForEach-Object { $acl.RemoveAccessRule($_) | Out-Null }
  $k.SetAccessControl($acl); $k.Close()
}
# The launcher doesn't wait for an update: its process does, and its log says how it went
function Update-Runs { @(Get-CimInstance Win32_Process -Filter "Name='neodesk.exe'" | Where-Object CommandLine -match '--update').Count }
function Run-Update($seconds = 240) {
  $t = Get-Date; Start-Process $env:NEW -ArgumentList '--update'
  for ($i = 0; $i -lt 40 -and -not (Update-Runs); $i++) { Start-Sleep -Milliseconds 500 }
  $w = [Diagnostics.Stopwatch]::StartNew(); while ((Update-Runs) -and $w.Elapsed.TotalSeconds -lt $seconds) { Start-Sleep 1 }
  $script:updateSeconds = [int]$w.Elapsed.TotalSeconds; Start-Sleep 3
  $log = Get-ChildItem "$env:APPDATA\$service\log\update" -Recurse -File -ErrorAction SilentlyContinue | Where-Object LastWriteTime -ge $t | Get-Content
  Copy-Item "$env:APPDATA\$service\log\update" "$env:OUT\update-$([DateTime]::Now.ToString('HHmmss'))" -Recurse -ErrorAction SilentlyContinue
  if ($log -match 'Update completed') { return 'done' }
  ($log | Where-Object { $_ -match 'Failed with error' } | Select-Object -Last 1) -replace '^.*Failed with error', 'failed'
}

if ($env:PART -eq 'install') {
# --- A fresh install by the new app, after the person used it without ---
Remove-App
$p = Start-Process $env:NEW -PassThru; Start-Sleep 25
Get-Process neodesk* -ErrorAction SilentlyContinue | Stop-Process -Force; if (-not $p.HasExited) { $p.Kill() }; Start-Sleep 2
$profileFile = "$env:APPDATA\$service\config\$service.toml"; $profile2 = "$env:APPDATA\$service\config\${service}2.toml"
# 64 and 32 bytes, as text without spaces
function Key-Of($file) { $t = ([string](Get-Content $file -Raw -ErrorAction SilentlyContinue)) -replace '\s', ''; if ($t -match 'key_pair=\[\[([\d,]+)\],\[([\d,]+)\],?\]') { "$($Matches[1].Trim(','));$($Matches[2].Trim(','))" } else { '' } }
# A short run has no key pair yet: it gets one
$random = { param($n) $b = [byte[]]::new($n); [Security.Cryptography.RandomNumberGenerator]::Fill($b); $b -join ', ' }
$text = [string](Get-Content $profileFile -Raw -ErrorAction SilentlyContinue)
$text = [regex]::Replace($text, '(?s)key_pair\s*=\s*\[.*?\]\s*,\s*\[.*?\]\s*,?\s*\]', "key_pair = [[$(& $random 64)], [$(& $random 32)]]")
[IO.File]::WriteAllText($profileFile, $text)
$key = Key-Of $profileFile
Check 'import: the person has settings and a key pair of their own' { $key -match '^\d+,.*;\d+,' -and $text -match "(?m)^enc_id\s*=\s*'\S+'" } "$($key.Length) characters"
# One setting to look for in the service afterwards
$two = [string](Get-Content $profile2 -Raw -ErrorAction SilentlyContinue)
$two = if ($two -match '(?m)^\[options\]\s*$') { $two -replace '(?m)^\[options\]\s*$', "[options]`nnd-test-marker = 'kept'" } else { "$two`n[options]`nnd-test-marker = 'kept'`n" }
[IO.File]::WriteAllText($profile2, $two)
$code = Run $env:NEW '--silent-install'
Check 'fresh: installed, the service runs' { $code -eq 0 -and (Wait-State $running) } "exit $code, $(State)"
$rules = (& sc.exe qfailure $service) -join ' '
Check 'fresh: the service starts again after a crash (5, 10 and 30 seconds)' { $rules -match '86400' -and $rules -match '5000' -and $rules -match '10000' -and $rules -match '30000' } $rules
Check 'fresh: also after an end with an error' { ((& sc.exe qfailureflag $service) -join ' ') -match 'TRUE|1' }
Check 'fresh: the app did it itself' { -not (By-Script) } "$(By-Script)"
Check 'fresh: nothing left in Windows\Temp' { (Leftovers).Count -eq 0 } "$(Leftovers)"
$own = "$env:ProgramData\$service\config"
Check 'import: the service has the key pair of the person' { $key -and (Key-Of "$own\$service.toml") -eq $key } "$((Key-Of "$own\$service.toml").Length) characters"
Check 'import: and the settings' { [bool](Select-String -Path "$own\${service}2.toml" -Pattern "nd-test-marker = 'kept'" -SimpleMatch -Quiet) }
Check 'import: asked for once' { -not (Test-Path "$dir\import-settings.txt") }

& $app --option allow-auto-update N 2>$null | Out-Null
# --- The entry and the shortcuts an antivirus took ---
$before = In-Windows
Check 'entry: there after an install' { @($before).Count -ge 14 } ($before -join ' | ')
$notesBefore = & $notes
Shortcuts | Remove-Item -Force; Remove-Item $entry -Recurse -Force
Remove-ItemProperty $noted -Name Version, FIREWALLRULES
Restart-Service $service
for ($i = 0; $i -lt 90 -and -not (Get-ItemProperty $entry -ErrorAction SilentlyContinue).DisplayName; $i++) { Start-Sleep 1 }
Start-Sleep 3
$after = In-Windows
$differ = Compare-Object @($before) @($after) | ForEach-Object { "$($_.SideIndicator) $($_.InputObject)" }
Check 'entry: back as it was once the service started' { @($after).Count -ge 14 -and -not $differ } ($differ -join ' | ')
Check 'entry: the version noted again, an unknown firewall choice stays unknown' { $notesBefore -match '^\S+ 1$' -and (& $notes) -eq "$new " } "before '$notesBefore', now '$(& $notes)'"
# A shortcut alone somebody deleted on purpose
Remove-Item "$env:PUBLIC\Desktop\$service.lnk" -Force; Restart-Service $service; Start-Sleep 75
Check 'entry: a shortcut the person deleted stays away' { -not (Test-Path "$env:PUBLIC\Desktop\$service.lnk") -and (Get-ItemProperty $entry).DisplayName }
# An uninstall that ends right after it took the entry; then the app sets its service up again
$cut = $false; $p = Start-Process $app -ArgumentList '--uninstall' -PassThru
for ($i = 0; $i -lt 3000 -and -not $cut; $i++) { $cut = -not (Test-Path $entry); if (-not $cut) { Start-Sleep -Milliseconds 10 } }
Get-Process cmd, reg, neodesk -ErrorAction SilentlyContinue | Where-Object { $_.Id -ne $PID } | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep 2; $there = Test-Path $app
if ($there) { Run $app '--install-service' 90 | Out-Null; Wait-State $running | Out-Null; Start-Sleep 75 }
Check 'uninstall cut off: the entry stays away though the service runs' { $cut -and $there -and (State) -eq $running -and -not (Test-Path $entry) } "cut $cut, program there $there, $(State), $((Shortcuts).Count) shortcuts"
# Its folder is the service's to clear, in an hour
Leftovers | Remove-Item -Recurse -Force
$code = Run $env:NEW '--silent-install'
Check 'uninstall cut off: an install over it is whole again' { $code -eq 0 -and (Wait-State $running) -and (Get-ItemProperty $entry).DisplayName -and @(Shortcuts).Count -eq 5 } "exit $code, $(State), $(@(Shortcuts).Count) shortcuts"

# --- Files the service comes across that somebody holds ---
Add-Type @'
using System; using System.IO; using System.Runtime.InteropServices; using Microsoft.Win32.SafeHandles;
public class Held : IDisposable {
  [DllImport("kernel32", CharSet = CharSet.Unicode, SetLastError = true)] static extern SafeFileHandle CreateFile(string f, uint a, uint s, IntPtr x, uint c, uint g, IntPtr t);
  [DllImport("kernel32", SetLastError = true)] static extern bool DeviceIoControl(SafeFileHandle h, uint c, IntPtr i, int il, IntPtr o, int ol, out int n, IntPtr ov);
  SafeFileHandle h; IntPtr ov;
  public Held(string path) {
    h = CreateFile(path, 0x80000000, 7, IntPtr.Zero, 3, 0x40000000, IntPtr.Zero);
    if (h.IsInvalid) throw new IOException("open " + Marshal.GetLastWin32Error());
    ov = Marshal.AllocHGlobal(64); for (int i = 0; i < 64; i++) Marshal.WriteByte(ov, i, 0); int n;
    if (!DeviceIoControl(h, 0x90000, IntPtr.Zero, 0, IntPtr.Zero, 0, out n, ov) && Marshal.GetLastWin32Error() != 997) throw new IOException("oplock " + Marshal.GetLastWin32Error());
  }
  public void Dispose() { h.Dispose(); }
}
'@
function Answers { $p = Start-Process $app -ArgumentList '--option', 'allow-auto-update' -PassThru -WindowStyle Hidden; $p.WaitForExit(15000) -and $p.ExitCode -eq 0 }
function Seconds([scriptblock]$what) { $w = [Diagnostics.Stopwatch]::StartNew(); & $what | Out-Null; [int]$w.Elapsed.TotalSeconds }
$left = "$env:SystemRoot\Temp\neodesk-install-held"; Set-Content $left 'x'; (Get-Item $left).LastWriteTime = (Get-Date).AddHours(-2)
$held = [Held]::new($left)
Restart-Service $service; Start-Sleep 12
$answers = Answers; $server = @(Get-CimInstance Win32_Process -Filter "Name='neodesk.exe'" | Where-Object CommandLine -match '--server').Count
$stop = Seconds { Stop-Service $service -Force }
Check 'clean-up: the service works beside it' { $answers -and $server -ge 1 -and $stop -le 10 } "answers $answers, $server server processes, stopped in $stop s"
$held.Dispose(); Start-Service $service
for ($i = 0; $i -lt 30 -and (Test-Path $left); $i++) { Start-Sleep 1 }
Check 'clean-up: done once the file is free' { -not (Test-Path $left) }

# The settings import: the service without its own settings, a profile it can't read
$slow = Join-Path $env:TEMP 'nd-slow'; New-Item -ItemType Directory -Force $slow | Out-Null
Copy-Item "$env:APPDATA\$service\config\*" $slow -Force; $slowConfig = "$slow\$service.toml"
Stop-Service $service -Force; Rename-Item "$env:ProgramData\$service\config" 'config-kept'
Set-Content "$dir\import-settings.txt" "$slowConfig`nadministrator`n"
$held = [Held]::new($slowConfig)
Start-Service $service; Start-Sleep 30
$answers = Answers; $asked = Test-Path "$dir\import-settings.txt"
Check 'import in time: the service works without it' { $answers -and -not $asked -and (State) -eq $running } "answers $answers, still asked for $asked, $(State)"
$held.Dispose(); Start-Sleep 3
Check 'import in time: no copies left' { -not (Get-ChildItem "$env:SystemRoot\Temp" -Filter 'neodesk-install-*.settings') }
Stop-Service $service -Force; Remove-Item "$env:ProgramData\$service\config" -Recurse -Force; Rename-Item "$env:ProgramData\$service\config-kept" 'config'
Start-Service $service

# --- The service step without the libraries of the window ---
Stop-Service $service -Force; Get-Process neodesk -ErrorAction SilentlyContinue | Stop-Process -Force; Start-Sleep 1
$taken = Join-Path $env:TEMP 'nd-taken'; New-Item -ItemType Directory -Force $taken | Out-Null
Get-ChildItem $dir -File | Where-Object Name -match '^flutter_windows\.dll$|_plugin\.dll$' | Move-Item -Destination $taken
$n = @(Get-ChildItem $taken).Count
Set-Content "$env:TEMP\nd-step.bat" "@echo off`r`n`"$app`" --service-control start `"$service`"`r`nexit /b %ERRORLEVEL%"
$p = Start-Process cmd.exe -ArgumentList '/D', '/C', "$env:TEMP\nd-step.bat" -PassThru -WindowStyle Hidden; $ended = $p.WaitForExit(40000)
if (-not $ended) { taskkill /F /T /PID $p.Id 2>&1 | Out-Null }
Check 'service step: answers a script without Flutter and the plugins' { $n -ge 10 -and $ended -and $p.ExitCode -eq 0 } "$n libraries away, ended $ended, exit $(if ($ended) { $p.ExitCode })"
Move-Item "$taken\*" $dir -Force; Restart-Service $service -Force

# --- A registry that refuses the version and the firewall choice, as an antivirus does ---
Set-ItemProperty $noted Version '1.0.0'; Remove-ItemProperty $noted FIREWALLRULES -ErrorAction SilentlyContinue
Refuse-Notes
$refused = try { Set-ItemProperty $noted Version 'x' -ErrorAction Stop; $false } catch { $true }
$code = Run $env:NEW '--silent-install'
$rules = @(netsh advfirewall firewall show rule name="$service Service" | Select-String 'Rule Name').Count
Check 'refused: the install succeeds, with its service and firewall rules' { $refused -and $code -eq 0 -and (Wait-State $running) -and $rules -eq 2 } "refused $refused, exit $code, $(State), $rules rules"
Check 'refused: the app did the service step itself' { -not (By-Script) } "$(By-Script)"
& $app --option allow-auto-update N 2>$null | Out-Null
1..3 | ForEach-Object { Restart-Service $service; Start-Sleep 8 }; Start-Sleep 65
Check 'refused: still the old version after three more starts' { (& $notes) -match '^1\.0\.0 $' } "'$(& $notes)'"
Take-Notes
Restart-Service $service; for ($i = 0; $i -lt 90 -and (& $notes) -notmatch ' 1$'; $i++) { Start-Sleep 1 }
Check 'refused: both written once the registry takes them' { (& $notes) -eq "$new 1" } "'$(& $notes)', the app is $new"
# A person's own "no", which the registry doesn't take, and later loses
$rule = { @(netsh advfirewall firewall show rule name="$service Service" | Select-String 'Rule Name').Count }
Refuse-Notes
$code = Run $env:NEW '--silent-install FIREWALLRULES=0'
Check 'no rules: installed without them, though the registry still says yes' { $code -eq 0 -and (& $rule) -eq 0 -and (& $notes) -like '* 1' } "exit $code, $(& $rule) rules, '$(& $notes)'"
& $app --option allow-auto-update N 2>$null | Out-Null
Take-Notes; Restart-Service $service; for ($i = 0; $i -lt 90 -and (& $notes) -notlike '* 0'; $i++) { Start-Sleep 1 }
Check 'no rules: the registry says so later' { (& $notes) -eq "$new 0" } "'$(& $notes)'"
Remove-ItemProperty $noted FIREWALLRULES
$code = Run $env:NEW '--silent-install'
Check 'no rules: still none after the registry lost it and an install over it' { $code -eq 0 -and (& $rule) -eq 0 -and (& $notes) -eq "$new 0" } "exit $code, $(& $rule) rules, '$(& $notes)'"
$code = Run $env:NEW '--silent-install FIREWALLRULES=1'
Check 'no rules: a yes brings them' { $code -eq 0 -and (& $rule) -eq 2 -and (& $notes) -eq "$new 1" } "exit $code, $(& $rule) rules, '$(& $notes)'"

# --- Stop and start the service in the app ---
Run $app '--uninstall-service' 90 | Out-Null
Check 'app: Stop service removes it' { Wait-State 'none' } (State)
Run $app '--install-service' 90 | Out-Null
Check 'app: Start service brings it back' { Wait-State $running } (State)
Check 'app: it did both itself' { -not (By-Script) } "$(By-Script)"

}
if ($env:PART -eq 'updates') {
# --- Updates of the released app ---
Install-Old 'running'
Update 'running' $running
Check 'running: the update gives the install its mark' { (Get-ItemProperty "HKLM:\SOFTWARE\Classes\.$($service.ToLower())" -ErrorAction SilentlyContinue).EXEINSTALL -eq '1' }
Check 'running: the app did it itself' { -not (By-Script) } "$(By-Script)"

Install-Old 'paused'
& $app --option stop-service Y 2>$null | Out-Null
Update 'paused' $running
Check 'paused: still paused' { (& $app --option stop-service 2>$null | Select-Object -Last 1) -eq 'Y' }

Install-Old 'switched off'
Stop-Service $service -Force; Set-Service $service -StartupType Disabled
Update 'switched off' "Stopped Disabled `"$app`" --service"

Install-Old 'removed'
Run $app '--uninstall-service' 90 | Out-Null
Check 'removed: the old app removed its service' { Wait-State 'none' } (State)
Update 'removed' 'none'

# --- A registry that refuses the version while no service follows ---
Install-Old 'stopped, refused'
Stop-Service $service -Force; Set-Service $service -StartupType Disabled
Refuse-Notes
$how = Run-Update
Check 'stopped, refused: the update says that it failed' { $how -like 'failed*' } "$how, $(Version), '$(& $notes)'"
Take-Notes

# --- A library the update can't replace ---
Install-Old 'library in use'
$lib = Join-Path $dir 'url_launcher_windows_plugin.dll'
$file = [IO.File]::Open($lib, 'Open', 'Read', 'Read')
$how = Run-Update
Check 'library in use: the update says that it failed, the service runs' { $how -like 'failed*' -and (Wait-State $running) } "$how, $(State), $(Version)"
$file.Dispose()
Update 'library in use, the update again' $running

# --- An update that is cut off, as when the computer is switched off ---
foreach ($moment in 'service stopped', 'program replaced') {
  Install-Old $moment
  $old = (Get-Item $app).LastWriteTimeUtc
  $p = Start-Process $env:NEW -ArgumentList '--update' -PassThru
  $cut = $false
  for ($i = 0; $i -lt 1500 -and -not $cut; $i++) {
    $cut = if ($moment -eq 'service stopped') { (State) -notlike 'Running*' } else { (Get-Item $app -ErrorAction SilentlyContinue).LastWriteTimeUtc -ne $old }
    if (-not $cut) { Start-Sleep -Milliseconds 40 }
  }
  Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'neodesk' -and $_.ProcessId -ne $PID -and $_.Name -match 'cmd|neodesk|update|xcopy|robocopy' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Check "${moment}: cut off" { $cut } (State)
  $state = State
  Check "${moment}: the service still starts at the next boot" { $state -match ' Auto ' } $state
  # The boot: Windows starts it, with whatever program is there
  Start-Service $service -ErrorAction SilentlyContinue; Start-Sleep 8
  Record INFO "${moment}: after the cut" "$(Version), $state, left: $(Leftovers)"
  Update "$moment, the update again" $running
}
# An hour later the service has cleared up. As it would be then:
Leftovers | ForEach-Object { $_.LastWriteTime = (Get-Date).AddHours(-2) }
$stale = Join-Path $env:SystemRoot 'Temp\neodesk-install-0000.stage'
New-Item -ItemType Directory -Force $stale | Out-Null; Set-Content "$stale\neodesk-install-0000.bat" 'x'; (Get-Item $stale).LastWriteTime = (Get-Date).AddHours(-2)
& $app --option allow-auto-update Y 2>$null | Out-Null
Restart-Service $service
for ($i = 0; $i -lt 60 -and (Leftovers).Count; $i++) { Start-Sleep 2 }
Check 'leftovers: gone once the service started an hour later' { (Leftovers).Count -eq 0 } "$(Leftovers)"

}
if ($env:PART -eq 'install') {
# --- An MSI install: Windows Installer's entry stays the only one ---
Remove-App
function Entries { Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue | Where-Object DisplayName -eq $service | ForEach-Object { $_.PSChildName } }
$p = Start-Process msiexec -ArgumentList "/i `"$env:NEW_MSI`" /qn /norestart" -PassThru -Wait
$one = @(Entries); Wait-State $running | Out-Null
# Or it takes the newest release from GitHub in between
& $app --option allow-auto-update N 2>$null | Out-Null
Start-Sleep 75
Check 'MSI: one entry, also after the service looked' { $p.ExitCode -eq 0 -and (State) -eq $running -and $one.Count -eq 1 -and "$(Entries)" -eq "$one" -and $one[0] -like '{*' } "exit $($p.ExitCode), $(State), first $one, now $(Entries), $(Version)"
# Even when that entry is gone
$key = "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$($one[0])"
reg export $key "$env:OUT\msi.reg" /y | Out-Null; reg delete $key /f | Out-Null
Restart-Service $service; Start-Sleep 75
Check 'MSI: no entry made for it' { @(Entries).Count -eq 0 -and (State) -eq $running } "$(Entries)"
reg import "$env:OUT\msi.reg" 2>$null
$p = Start-Process msiexec -ArgumentList "/x $($one[0]) /qn /norestart" -PassThru -Wait
Check 'MSI: uninstalled' { $p.ExitCode -eq 0 -and (State) -eq 'none' -and @(Entries).Count -eq 0 } "exit $($p.ExitCode), $(State)"
Run $env:NEW '--silent-install' | Out-Null

# --- An account without administrator rights, whose request Windows refuses ---
$policies = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System'
$asked = (Get-ItemProperty $policies).ConsentPromptBehaviorUser
Set-ItemProperty $policies -Name ConsentPromptBehaviorUser -Value 0
$name = 'nd-standard'; $word = ConvertTo-SecureString ('Aa1!' + [guid]::NewGuid().ToString('N')) -AsPlainText -Force
New-LocalUser $name -Password $word | Out-Null; Add-LocalGroupMember -SID S-1-5-32-545 -Member $name -ErrorAction SilentlyContinue
$login = [pscredential]::new(".\$name", $word)
Copy-Item $env:NEW "$env:PUBLIC\nd-new.exe" -Force
function As-Standard($file, $arguments) {
  $p = Start-Process $file -ArgumentList $arguments -Credential $login -LoadUserProfile -WorkingDirectory $env:PUBLIC -PassThru
  if (-not $p.WaitForExit(90000)) { taskkill /F /T /PID $p.Id 2>&1 | Out-Null; return 'no end' }
  Start-Sleep 4; $p.ExitCode
}
$was = State; $version = Version
$code = As-Standard "$env:PUBLIC\nd-new.exe" '--silent-install'
Check 'no rights, app installed: refused, nothing changed' { $code -ne 0 -and $code -ne 'no end' -and (State) -eq $was -and (Version) -eq $version } "exit $code, $(State)"
Remove-App
$code = As-Standard "$env:PUBLIC\nd-new.exe" '--silent-install'
Check 'no rights: refused, says so, nothing installed' { $code -ne 0 -and $code -ne 'no end' -and (State) -eq 'none' -and -not (Test-Path $app) } "exit $code, $(State)"
Check 'no rights: nothing left' { (Leftovers).Count -eq 0 -and -not (Get-ItemProperty $entry -ErrorAction SilentlyContinue) } "$(Leftovers)"
Get-ChildItem "C:\Users\$name\AppData\Roaming\$service\log" -Recurse -Filter *.log -ErrorAction SilentlyContinue | ForEach-Object { Get-Content $_.FullName -Tail 5 } | ForEach-Object { Record INFO 'no rights: log' $_ }
Set-ItemProperty $policies -Name ConsentPromptBehaviorUser -Value $asked
Remove-LocalUser $name; Remove-Item "$env:PUBLIC\nd-new.exe" -Force
Run $env:NEW '--silent-install' | Out-Null

}
# --- A person who installs with the MSI and upgrades to the new MSI ---
if ($env:PART -eq 'msi-update') {
  function Entries { Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*' -ErrorAction SilentlyContinue | Where-Object DisplayName -eq $service | ForEach-Object { $_.PSChildName } }
  Remove-App
  $p = Start-Process msiexec -ArgumentList "/i `"$env:OLD_MSI`" /qn /norestart" -PassThru -Wait
  $old = Version
  Check 'msi update: installed from the old MSI, its service runs' { ($p.ExitCode -eq 0 -or $p.ExitCode -eq 3010) -and (Wait-State $running) } "exit $($p.ExitCode), $old, $(State)"
  # Or it takes the newest release from GitHub in between
  & $app --option allow-auto-update N 2>$null | Out-Null
  $p = Start-Process msiexec -ArgumentList "/i `"$env:NEW_MSI`" /qn /norestart" -PassThru -Wait
  $reached = Wait-State $running
  Start-Sleep 12
  Check 'msi update: the upgrade to the new MSI is installed' { (Version) -eq $new } "exit $($p.ExitCode), was $old, now $(Version)"
  Check 'msi update: the service runs as before, start type kept' { $reached -and (State) -eq $running } "is '$(State)'"
  Check 'msi update: one Windows Installer entry, not two' { @(Entries).Count -eq 1 -and (Entries) -like '{*' } "$(Entries)"
  $p = Start-Process msiexec -ArgumentList "/x $(@(Entries)[0]) /qn /norestart" -PassThru -Wait
  Check 'msi update: uninstalled, no service left' { (State) -eq 'none' -and -not (Test-Path $app) } "exit $($p.ExitCode), $(State)"
}
# --- An update that hangs: the service comes back without the script ---
if ($env:PART -eq 'hanging') {
  Install-Old 'hanging'; $oldVersion = Version
  $trap = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options\xcopy.exe'
  New-Item $trap -Force | Out-Null; Set-ItemProperty $trap Debugger "$env:SystemRoot\System32\cmd.exe /d /c ping -n 100000 127.0.0.1 >nul & rem"
  $watch = Start-Job { param($service) Start-Sleep 90; (Get-Service $service).Status } -ArgumentList $service
  $how = Run-Update 700; $during = Receive-Job $watch -Wait
  Remove-Item $trap -Recurse -Force
  Check 'hanging: given up in time, the old version runs again' { "$during" -in '1', 'Stopped' -and $how -like 'failed*' -and $updateSeconds -gt 500 -and (Wait-State $running) -and (Version) -eq $oldVersion } "meanwhile $during, after $updateSeconds s: $how, $(State), $(Version)"
  Get-Process ping -ErrorAction SilentlyContinue | Stop-Process -Force; Start-Sleep 25
  Check 'hanging: also after the script went on' { (State) -eq $running } "$(State), $(Version)"
}

# --- Uninstall ---
Remove-App
Check 'uninstall: no service, no program' { (State) -eq 'none' -and -not (Test-Path $app) } (State)
# The update that was given up keeps its files, the service would clear them in an hour
if ($env:PART -ne 'hanging') { Check 'uninstall: nothing left in Windows\Temp' { (Leftovers).Count -eq 0 } "$(Leftovers)" }
Copy-Item "$env:APPDATA\$service\log", "$env:ProgramData\$service\log" $env:OUT -Recurse -Force -ErrorAction SilentlyContinue
$failed = @(Select-String -Path $results -Pattern '^FAIL').Count
Write-Host "$failed failed"; exit [int]($failed -gt 0)
