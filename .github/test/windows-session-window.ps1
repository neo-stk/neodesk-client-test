# The windows of NeoDesk Desktop, which need Flutter and its plugins loaded
# from the program's folder (neo-stk/neodesk#1276): the main window, a session
# with a picture, a second window from the first and a link that opens the
# browser. The other device is a released RustDesk on the same runner, the
# server the RustDesk server.
# Env: NEW (the new exe), RUSTDESK (its installer), SERVER (folder with hbbs
# and hbbr), OUT.
$ErrorActionPreference = 'Continue'; New-Item -ItemType Directory -Force $env:OUT | Out-Null
$results = Join-Path $env:OUT 'results.txt'; Set-Content $results '' -Encoding utf8
function Check($name, $ok, $detail = '') { $line = "$(if ($ok) { 'PASS' } else { 'FAIL' })`t$name`t$detail"; Add-Content $results $line -Encoding utf8; Write-Host $line }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
function Shot($f) { $i = New-Object Drawing.Bitmap $b.Width, $b.Height; $g = [Drawing.Graphics]::FromImage($i); $g.CopyFromScreen(0, 0, 0, 0, $i.Size); $i.Save("$env:OUT\$f.png")
  # How much of the middle is dark: a session without a picture is
  $dark = 0; $all = 0
  for ($x = [int]($b.Width * 0.2); $x -lt $b.Width * 0.8; $x += 9) { for ($y = [int]($b.Height * 0.25); $y -lt $b.Height * 0.8; $y += 9) { $all++; if ($i.GetPixel($x, $y).GetBrightness() -lt 0.12) { $dark++ } } }
  $script:black = $dark / $all }
Add-Type @'
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class Win { delegate bool P(IntPtr h, IntPtr l); [DllImport("user32")] static extern bool EnumWindows(P p, IntPtr l); [DllImport("user32")] static extern bool IsWindowVisible(IntPtr h); [DllImport("user32", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n); [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint p); [DllImport("user32")] public static extern bool ShowWindow(IntPtr h, int c); [DllImport("user32")] public static extern bool MoveWindow(IntPtr h, int x, int y, int w, int t, bool r);
  public static string[] All() { var r = new List<string>(); EnumWindows((h, l) => { if (IsWindowVisible(h)) { var s = new StringBuilder(300); GetWindowText(h, s, 300); uint p; GetWindowThreadProcessId(h, out p); if (s.Length > 0) r.Add(p + " " + h + " " + s); } return true; }, IntPtr.Zero); return r.ToArray(); } }
'@
function Windows { $ids = (Get-Process neodesk -ErrorAction SilentlyContinue).Id; [Win]::All() | Where-Object { [int]($_ -split ' ')[0] -in $ids } }
# The runner's own console lies over everything
[Win]::All() | Where-Object { $_ -match 'hosted-compute-agent' } | ForEach-Object { [Win]::ShowWindow([IntPtr][long]($_ -split ' ')[1], 6) | Out-Null }

$srv = Join-Path $env:TEMP 'hbbs'; New-Item -ItemType Directory -Force $srv | Out-Null
$hbbs = (Get-ChildItem $env:SERVER -Recurse -Filter hbbs.exe | Select-Object -First 1).FullName; $hbbr = (Get-ChildItem $env:SERVER -Recurse -Filter hbbr.exe | Select-Object -First 1).FullName
Start-Process $hbbs -ArgumentList '-r', '127.0.0.1' -WorkingDirectory $srv -WindowStyle Hidden; Start-Process $hbbr -WorkingDirectory $srv -WindowStyle Hidden; Start-Sleep 4
$key = (Get-Content "$srv\id_ed25519.pub" -Raw).Trim(); $word = 'Ab1' + [guid]::NewGuid().ToString('N').Substring(0, 12)
function Set-Up($exe) { foreach ($o in @('custom-rendezvous-server', '127.0.0.1'), @('relay-server', '127.0.0.1'), @('key', $key), @('allow-auto-update', 'N'), @('verification-method', 'use-permanent-password'), @('approve-mode', 'password')) { & $exe --option $o[0] $o[1] 2>&1 | Out-String | Out-Null } }
Start-Process $env:RUSTDESK -ArgumentList '--silent-install'; $rd = "$env:ProgramFiles\RustDesk\rustdesk.exe"
for ($i = 0; $i -lt 60 -and (Get-Service RustDesk -ErrorAction SilentlyContinue).Status -ne 'Running'; $i++) { Start-Sleep 1 }; Start-Sleep 6
Set-Up $rd; & $rd --password $word 2>&1 | Out-String; Restart-Service RustDesk; Start-Sleep 12
$id = (& $rd --get-id 2>&1 | Out-String).Trim(); Check 'the other device has an ID' ($id -match '^\d{6,}$') $id
Get-Process rustdesk -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | ForEach-Object { $_.CloseMainWindow() | Out-Null }

$p = Start-Process $env:NEW -ArgumentList '--silent-install' -PassThru; $p.WaitForExit(240000) | Out-Null; Check 'the app installs' ($p.ExitCode -eq 0) "exit $($p.ExitCode)"
$app = "$env:ProgramFiles\NeoDesk Desktop\neodesk.exe"; Start-Sleep 5; Set-Up $app; Start-Sleep 2
Start-Process $app; for ($i = 0; $i -lt 30 -and -not (Windows); $i++) { Start-Sleep 1 }; Start-Sleep 5; Shot '1-main'; Check 'the main window opens' (@(Windows).Count -eq 1) "$((Windows) -join ' | ')"
powershell -NoProfile -File "$PSScriptRoot\ui.ps1" -Action dump -Title 'NeoDesk Desktop' | Set-Content "$env:OUT\main.txt"
Start-Process $app -ArgumentList '--connect', $id, '--password', $word; Start-Sleep 22; Shot '2-session'; Check 'a session opens in a window of its own' (@(Windows | Where-Object { $_ -match "$id.*Remote control" }).Count -eq 1) "$((Windows) -join ' | ')"
# The first session window can stay empty until its size changes
# (neo-stk/neodesk#1367), with or without the plugins: say so, and go on
if ($black -ge 0.5) { Write-Host "INFO`tthe session window stayed empty until its size changed`t$([int]($black * 100)) % dark" }
$h = (Windows | Where-Object { $_ -match "$id.*Remote control" } | Select-Object -First 1)
if ($h) { [Win]::MoveWindow([IntPtr][long]($h -split ' ')[1], 60, 60, 900, 620, $true) | Out-Null; Start-Sleep 6; Shot '2-session-smaller' }
Check 'the session has a picture' ($black -lt 0.5) "$([int]($black * 100)) % dark"
Start-Process $app -ArgumentList '--file-transfer', $id, '--password', $word; Start-Sleep 15; Shot '3-second'; $ids = @(Windows | ForEach-Object { ($_ -split ' ')[0] } | Select-Object -Unique)
Check 'a file transfer opens in a second window of the same process' (@(Windows | Where-Object { $_ -match "$id.*File transfer" }).Count -eq 1 -and $ids.Count -eq 1) "$((Windows) -join ' | ')"
# A link of the main window: the plugin hands it to the browser. It is there
# while a newer version than this build is published
if (Select-String -Path "$env:OUT\main.txt" -Pattern "What's new" -SimpleMatch -Quiet) {
$before = @(Get-Process msedge, chrome, firefox -ErrorAction SilentlyContinue).Count
powershell -NoProfile -File "$PSScriptRoot\ui.ps1" -Action click -Title 'NeoDesk Desktop' -Name "What's new"; Start-Sleep 10
$after = @(Get-Process msedge, chrome, firefox -ErrorAction SilentlyContinue).Count; Shot '4-link'
Check 'a link opens the browser' ($after -gt $before) "$before processes, then $after"
} else { Write-Host "INFO`tno link to click, no newer version is published" }
$log = Get-ChildItem "$env:APPDATA\NeoDesk Desktop\log" -Recurse -File -ErrorAction SilentlyContinue | Select-String 'Failed to load texture|Failed to find symbol' | ForEach-Object Line
Check 'the texture plugins load' (-not $log) "$log"
Copy-Item "$env:APPDATA\NeoDesk Desktop\log" "$env:OUT\log" -Recurse -Force -ErrorAction SilentlyContinue
$failed = @(Select-String -Path $results -Pattern '^FAIL').Count; Write-Host "$failed failed"; exit [int]($failed -gt 0)
