# A support invite (neodesk://support/...) on Windows with NeoDesk Desktop and
# the Companion installed, with the Companion alone and with Desktop alone:
# the app opens it once and shows it. The Companion is installed for the
# server at 127.0.0.1; an invite of the same server as "localhost" is one of
# another server to it, which opens quick support.
# Env: DESKTOP_MSI, COMPANION_MSI, SERVER_EXE, OUT.
$ErrorActionPreference = 'Continue'; New-Item -ItemType Directory -Force $env:OUT | Out-Null
$results = Join-Path $env:OUT 'results.txt'; Set-Content $results '' -Encoding utf8
function Record($kind, $name, $detail) { $line = "$kind`t$name`t$detail"; Add-Content $results $line -Encoding utf8; Write-Host $line }
function Check($name, $ok, $detail = '') { Record $(if ($ok) { 'PASS' } else { 'FAIL' }) $name $detail }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
function Shot($name) {
  $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; $i = New-Object Drawing.Bitmap $b.Width, $b.Height
  $g = [Drawing.Graphics]::FromImage($i); $g.CopyFromScreen(0, 0, 0, 0, $i.Size); $i.Save("$env:OUT\$name.png"); $g.Dispose(); $i.Dispose()
}
function Msi($what, $arguments, $log) {
  $p = Start-Process msiexec.exe -ArgumentList ($arguments + @('/qn', '/norestart', '/l*v', "`"$env:OUT\$log.log`"")) -Wait -PassThru
  Check $what ($p.ExitCode -in 0, 3010) "exit $($p.ExitCode)"
}
function Apps { @(Get-CimInstance Win32_Process -Filter "Name='neodesk.exe'") }
function Close-Windows {
  for ($i = 0; $i -lt 10; $i++) {
    $open = @(Apps | Where-Object { $_.CommandLine -notmatch '--(service|server|tray)' }); if (-not $open) { return }
    $open | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep 1
  }
}

# The console makes the invites, the API port is what the Companion joins
$api = 'http://127.0.0.1:21114'; $web = 'http://127.0.0.1:3375'
$srv = Join-Path $env:RUNNER_TEMP 'invite-server'; New-Item -ItemType Directory -Force $srv | Out-Null
$env:ENROLLMENT_MODE = 'open'; $pass = "Invite-$(Get-Random)-Test"
Start-Process $env:SERVER_EXE -WindowStyle Hidden -WorkingDirectory $srv -ArgumentList '-init-admin-pass', $pass, '-db', 'db.sqlite3', '-key-file', 'id_ed25519' -RedirectStandardError "$env:OUT\server.log" -RedirectStandardOutput "$env:OUT\server-out.log"
for ($i = 0; $i -lt 40; $i++) { try { Invoke-RestMethod "$api/api/health" | Out-Null; break } catch { Start-Sleep 1 } }
$key = (Get-Content "$srv\id_ed25519.pub" -Raw).Trim()
function Ask($method, $path, $body) {
  $a = @{ Method = $method; Uri = "$web$path"; WebSession = $script:web_session; Headers = @{ 'X-CSRF-Token' = $script:csrf }; ContentType = 'application/json' }
  if ($body) { $a.Body = $body | ConvertTo-Json }; Invoke-RestMethod @a
}
$script:web_session = New-Object Microsoft.PowerShell.Commands.WebRequestSession; $script:csrf = ''
for ($i = 0; $i -lt 40 -and -not $script:csrf; $i++) { try { $script:csrf = (Ask Get '/api/auth/login-page').csrf_token } catch { Start-Sleep 1 } }
$login = Ask Post '/api/auth/login' @{ username = 'admin'; password = $pass }; $script:csrf = (Ask Get '/api/auth/login-page').csrf_token
Check 'the server runs and the admin signs in' ($login.success -eq $true)

$desktop = "$env:ProgramFiles\NeoDesk Desktop\neodesk.exe"; $companion = "$env:ProgramFiles\NeoDesk Companion\neodesk.exe"
# What the installed entry for neodesk:// starts opens the invite; $shows is
# the program whose window has to show it
function Invite($what, $server, $starts, $shows) {
  Close-Windows
  $command = (Get-ItemProperty 'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Classes\neodesk\shell\open\command' -ErrorAction SilentlyContinue).'(default)'
  Check "${what}: neodesk:// starts the right app" ($command -like "`"$starts`"*") $command
  $made = Ask Post '/api/support/sessions' @{ name = 'Test person' }
  if (-not $made.code) { Check "${what}: the console makes an invite" $false "$made"; return }
  $link = "neodesk://support/${server}:3375/$($made.code)?http=1"; $seen = @{}; $t = [Diagnostics.Stopwatch]::StartNew()
  Start-Process $starts -ArgumentList $link
  while ($t.Elapsed.TotalSeconds -lt 15) {
    foreach ($p in (Apps | Where-Object { $_.CommandLine -like "*$($made.code)*" })) { $seen[[int]$p.ProcessId] = "$($p.ProcessId)<$($p.ParentProcessId) $($p.ExecutablePath)" }
    Start-Sleep -Milliseconds 100
  }
  Check "${what}: the invite starts each app once" ($seen.Count -ge 1 -and $seen.Count -le 2) "$($seen.Count) processes: $(($seen.Values | Select-Object -First 4) -join ' | ')"
  $before = $seen.Count; Start-Sleep 5
  $more = @(Apps | Where-Object { $_.CommandLine -like "*$($made.code)*" -and -not $seen[[int]$_.ProcessId] })
  Check "${what}: nothing starts later" ($more.Count -eq 0) "$($more.Count) more"
  $state = (Ask Get "/api/support/sessions/$($made.session.id)").session
  Check "${what}: the server sees the invite opened" ($state.status -in 'opened', 'asking', 'allowed') "$($state.status) device $($state.device_id)"
  $windows = @(Apps | Where-Object { $_.CommandLine -notmatch '--(service|server|tray)' } | ForEach-Object { $_.ExecutablePath } | Select-Object -Unique)
  Check "${what}: the window is the right app's" ($windows.Count -eq 1 -and $windows[0] -eq $shows) ($windows -join ' | ')
  $name = $what -replace '[^A-Za-z]+', '-'; Shot $name
  $text = @(powershell -NoProfile -File "$PSScriptRoot\ui.ps1" -Action dump -Title 'NeoDesk Companion'); $text | Set-Content "$env:OUT\$name.txt" -Encoding utf8
  $title = @($text | Where-Object { $_ -match 'wants to see your screen to help you' } | Select-Object -First 1) -join ''
  Check "${what}: the window shows the invite" ([bool]$title) $(if ($title) { ($title -split "`t")[1] } else { ($text | Select-Object -First 12) -join ' / ' })
  Ask Delete "/api/support/sessions/$($made.session.id)" | Out-Null; Start-Sleep 3; Close-Windows
}

Msi 'the Companion installs' @('/i', "`"$env:COMPANION_MSI`"", 'SERVER=127.0.0.1:21116', "KEY=$key", "API=$api") 'companion'; Start-Sleep 12
Invite 'Companion alone, own server' '127.0.0.1' $companion $companion
Invite 'Companion alone, another server' 'localhost' $companion $companion
Msi 'Desktop installs next to it' @('/i', "`"$env:DESKTOP_MSI`"") 'desktop'; Start-Sleep 12
Invite 'both apps, own server' '127.0.0.1' $desktop $companion
Invite 'both apps, another server' 'localhost' $desktop $companion
Msi 'the Companion is removed' @('/x', "`"$env:COMPANION_MSI`"") 'companion-removed'; Start-Sleep 8
Invite 'Desktop alone' '127.0.0.1' $desktop $desktop
$failed = @(Select-String -Path $results -Pattern '^FAIL').Count; Write-Host "$failed failed"; exit [int]($failed -gt 0)
