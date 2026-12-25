# The note privacy mode 2 leaves about the display settings it changed, on
# Windows (test repo only, neo-stk/neodesk#1143). When the app's server starts
# and finds the note of a session that was cut off, it puts the setting back.
# This writes such notes itself, into the service's own settings, so no
# virtual display is needed: that a session makes one isn't shown here.
# MODE new: the build of desktop_run. MODE old: the released 1.6.0, where the
# checks that tell the two apart have to see the opposite.
# Env: SETUP (the exe), MODE, OUT.
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory -Force -Path $env:OUT | Out-Null
$results = Join-Path $env:OUT 'results.txt'
Set-Content -Path $results -Value '' -Encoding utf8
function Record($kind, $name, $detail = '') { $line = "$kind`t$name`t$detail"; Add-Content -Path $results -Value $line -Encoding utf8; Write-Host $line }
function Check($name, $ok, $detail = '') { Record $(if ($ok) { 'PASS' } else { 'FAIL' }) $name $detail }
function Guard($name, $ok, $opposite, $detail = '') { if ($env:MODE -eq 'old') { Check "${name}: not in the version before" ($opposite -and -not $ok) $detail } else { Check $name $ok $detail } }

$service = 'NeoDesk Desktop'; $app = "$env:ProgramFiles\$service\neodesk.exe"
$p = Start-Process $env:SETUP -ArgumentList '--silent-install' -PassThru; $p.WaitForExit(180000) | Out-Null
function Server { Get-CimInstance Win32_Process -Filter "Name='neodesk.exe'" | Where-Object { $_.CommandLine -match '--server' } }
function Wait-Server { for ($i = 0; $i -lt 60 -and -not (Server); $i++) { Start-Sleep 1 }; Start-Sleep 8; [bool](Server) }
Check 'the app is installed and its server runs' (Wait-Server) (& $app --version | Select-Object -Last 1)
$homes = "$env:ProgramData\$service", "$env:SystemRoot\ServiceProfiles\LocalService\AppData\Roaming\$service"
$found = @(Get-ChildItem $homes -Recurse -Force -Filter "${service}2.toml" -ErrorAction SilentlyContinue)
Record INFO 'settings files' (($found | ForEach-Object { "$($_.FullName) $($_.LastWriteTime)" }) -join ', ')
$settings = $found | Select-Object -First 1
Check "the service's settings are there" $settings $settings.FullName

$display = 'SYSTEM\CurrentControlSet\Control\GraphicsDrivers\Connectivity\NDE2E0001_00_07E8_D4'
$other = 'SOFTWARE\NeoDesk-E2E'
foreach ($k in $display, $other) { New-Item "HKLM:\$k" -Force | Out-Null }
function Value($key, $name) { (Get-ItemProperty "HKLM:\$key" -Name $name -ErrorAction SilentlyContinue).$name }
# The value stands as privacy mode changed it (17); the note says it was 34
function Restart-With($key, $name) {
  Set-ItemProperty "HKLM:\$key" -Name $name -Value 17 -Type DWord
  Stop-Service $service -Force; for ($i = 0; $i -lt 20 -and (Server); $i++) { Start-Sleep 1 }
  Server | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
  $note = @{ path = $key; key = $name; old = @(@(34, 0, 0, 0), 4); new = @(@(17, 0, 0, 0), 4) } | ConvertTo-Json -Compress -Depth 4
  $lines = @(Get-Content $settings.FullName | Where-Object { $_ -notmatch '^reg_recovery' })
  if ($lines -notcontains '[options]') { $lines += '[options]' }
  $lines = $lines | ForEach-Object { $_; if ($_ -eq '[options]') { "reg_recovery = '$note'" } }
  [IO.File]::WriteAllLines($settings.FullName, [string[]]$lines)
  Start-Service $service; Wait-Server | Out-Null
  $left = [bool](Select-String -Path $settings.FullName -Pattern "^reg_recovery = '\{" -Quiet)
  @{ value = Value $key $name; left = $left }
}
$r = Restart-With $display 'Recent'
Check 'a display setting that was left changed is put back' ($r.value -eq 34) "value $($r.value)"
Check 'and its note is gone' (-not $r.left)
$r = Restart-With $other 'Recent'
Guard 'a note about anything else in the registry changes nothing' ($r.value -eq 17) ($r.value -eq 34) "value $($r.value)"
Check 'and is gone too' (-not $r.left)
$r = Restart-With $display 'Other'
Guard 'nor does one about another value of the display' ($r.value -eq 17) ($r.value -eq 34) "value $($r.value)"

# Only the service writes the note: a settings command doesn't
$note = @{ path = $display; key = 'Recent'; old = @(@(34, 0, 0, 0), 4); new = @(@(17, 0, 0, 0), 4) } | ConvertTo-Json -Compress -Depth 4
& $app --option reg_recovery ($note -replace '"', '\"') | Out-Null; Start-Sleep 3
$stored = [bool](Select-String -Path $settings.FullName -Pattern "^reg_recovery = .*NDE2E" -Quiet)
Guard "a settings command can't leave such a note" (-not $stored) $stored "stored: $stored"
& $app --option enable-audio N | Out-Null; Start-Sleep 3
Check 'while it does change a setting' ((& $app --option enable-audio | Select-Object -Last 1) -eq 'N')
Check 'the server runs at the end' ([bool](Server))

Get-ChildItem $homes -Recurse -Force -Filter '*.log' -ErrorAction SilentlyContinue | Copy-Item -Destination $env:OUT -ErrorAction SilentlyContinue
foreach ($k in $display, $other) { Remove-Item "HKLM:\$k" -Recurse -Force }
if (Select-String -Path $results -Pattern '^FAIL' -Quiet) { exit 1 }
