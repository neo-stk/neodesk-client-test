# The Windows computer of password-kept.sh: kept.ps1 <action> [arguments].
# After "update" and "install" nothing here starts the app or changes what
# it holds, except "set" for the case that has lost its password.
param([string]$a, [string]$p1, [string]$p2, [string]$p3, [string]$p4)
# Started from the Linux side, Windows PowerShell inherits PowerShell 7's module folders and loads modules it can't use
if ($PSVersionTable.PSVersion.Major -lt 6) { $env:PSModulePath = "$env:ProgramFiles\WindowsPowerShell\Modules;$env:SystemRoot\System32\WindowsPowerShell\v1.0\Modules" }
$service = 'NeoDesk Desktop'; $dir = "$env:ProgramFiles\$service"; $app = "$dir\neodesk.exe"
# What the service holds, and what the person's own profile does
$held = "$env:ProgramData\$service\config"; $mine = "$env:APPDATA\$service\config"
$ui = Join-Path 'C:\t' 'ui.ps1'
function Version { if (Test-Path $app) { (Get-Item $app).VersionInfo.ProductVersion } else { 'none' } }
function Exe($folder) { (Get-ChildItem $folder -Filter 'neodesk-*.exe' | Select-Object -First 1).FullName }
function Service { "$((Get-Service $service -ErrorAction SilentlyContinue).Status)" }
function End-App { Get-Process neodesk* -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep 1 }
function Wait-Running { for ($i = 0; $i -lt 120 -and (Service) -ne 'Running'; $i++) { Start-Sleep 1 }; Service }
# The service's files are changed while nothing of the app runs
function While-Stopped([scriptblock]$change) { Stop-Service $service -Force -ErrorAction SilentlyContinue; End-App; End-App; & $change; Start-Service $service; Wait-Running }
function Write-Text($file, $text) { [IO.File]::WriteAllText($file, $text) }
function Holds($folder) {
  $found = foreach ($f in "$service.toml", "${service}2.toml") { if (Test-Path "$folder\$f") { Select-String -LiteralPath "$folder\$f" -Pattern '^(password|2fa|unlock_pin) = [''"][^''"]' | ForEach-Object { $_.Matches[0].Groups[1].Value } } }
  if ($found) { ($found | Sort-Object -Unique) -join ' ' } else { 'nothing' }
}
function Ui { $o = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $ui @args 2>&1; ($o | Out-String).Trim() }
function Shot($name) { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\w.ps1" shot "C:\t\out\$name.png" }
switch ($a) {
  'version' { Version }
  'service' { Service }
  'held' { Holds $held }
  'mine' { Holds $mine }
  # Every process of the app with its session and account
  'procs' { Get-CimInstance Win32_Process -Filter "Name like 'neodesk%'" | ForEach-Object { $o = Invoke-CimMethod -InputObject $_ -MethodName GetOwner; "s$($_.SessionId) $($o.User) $($_.CommandLine)" } }
  # A window of the app: anything but the service's processes, the tray and a session's own window
  'windows' { @(Get-Process neodesk* -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle } | ForEach-Object { $_.MainWindowTitle }) -join '; ' }
  'log' { Get-ChildItem "$env:ProgramData\$service\log" -Recurse -Filter *.log -ErrorAction SilentlyContinue | ForEach-Object { Get-Content $_.FullName -ErrorAction SilentlyContinue } | Where-Object { $_ -match $p1 } }

  'stand-in' { # this machine as GitHub, with the packages in p1 as its only release; says its version
    $work = 'C:\t\stand-in'; $test = Split-Path $p2
    python -m pip install --quiet cryptography pynacl
    $version = python "$test\stand_in_desktop.py" release $p1 "$work\releases" "$work.key"
    if ($LASTEXITCODE) { throw "no release from ${p1}: $version" }
    python "$test\fake_github.py" make-cert "$work\github"
    certutil -addstore -f Root "$work\github\ca.pem" | Out-Null
    Add-Content "$env:SystemRoot\System32\drivers\etc\hosts" "`n127.0.0.1 github.com api.github.com # neodesk-no-releases"
    ipconfig /flushdns | Out-Null
    Start-Process python "`"$test\fake_github.py`" serve $work\releases $work\github 443" -WindowStyle Hidden
    for ($i = 0; $i -lt 30 -and -not (Test-Path "$work\github\ready"); $i++) { Start-Sleep 1 }
    $tags = @(Invoke-RestMethod 'https://api.github.com/repos/neodeskapp/neodesk-client/releases').tag_name
    if ("$tags" -ne "desktop-v$version") { throw "the stand-in offers $tags" }
    $version }
  'install-old' { # p1: exe or msi, p2: the test folder. The installed app takes the stand-in's signature instead of the release key's
    if ($p1 -eq 'msi') { $p = Start-Process msiexec.exe -ArgumentList '/i', "`"$((Get-ChildItem C:\t\old -Filter *.msi).FullName)`"", '/qn', '/norestart' -PassThru } else { $p = Start-Process (Exe C:\t\old) -ArgumentList '--silent-install' -PassThru }
    $null = $p.WaitForExit(240000); $null = Wait-Running
    & $app --option allow-auto-update N 2>$null | Out-Null
    While-Stopped { for ($i = 0; $i -lt 15; $i++) { python "$p2\stand_in_desktop.py" trust "$dir\librustdesk.dll" C:\t\stand-in.key; if (-not $LASTEXITCODE) { break }; End-App } }
    "installed $(Version)" }
  '2fa' { # turns 2FA on in the service's settings, as the Settings page stores it; p1: the file with the option's value
    $line = "2fa = '$([IO.File]::ReadAllText($p1).Trim())'"; $file = "$held\${service}2.toml"
    While-Stopped { $t = [IO.File]::ReadAllText($file); Write-Text $file $(if ($t -match '(?m)^\[options\]') { $t -replace '(?m)^\[options\]\r?$', "[options]`n$($line.Replace('$', '$$'))" } else { "$t`n[options]`n$line`n" }) } }
  'forget' { # takes the password out of the service's config
    $file = "$held\$service.toml"; While-Stopped { Write-Text $file ([IO.File]::ReadAllText($file) -replace '(?m)^password = .*$', "password = ''") } }
  'set' { & $app --password $p1 2>$null | Select-Object -Last 1 }

  'update' { # the installed app updates itself to p1, as after a start of the computer
    foreach ($o in @('update-channel', 'beta'), @('allow-auto-update', 'Y')) { & $app --option $o[0] $o[1] 2>$null | Out-Null }
    End-App; Restart-Service $service -Force
    $old = Version; $until = (Get-Date).AddMinutes(10)
    while ((Version) -eq $old -and (Get-Date) -lt $until) { Start-Sleep 5 }
    # Until the installer is through
    $calm = 0; while ($calm -lt 5 -and (Get-Date) -lt $until) { if ((Service) -eq 'Running' -and (Version) -ne 'none') { $calm++ } else { $calm = 0 }; Start-Sleep 4 }
    "from $old to $(Version), service $(Service)" }
  'install' { # p1: the folder with the new version's exe, which installs itself as its Install button does, without a window
    End-App; $p = Start-Process (Exe $p1) -ArgumentList '--silent-install' -PassThru; $done = $p.WaitForExit(300000)
    "exit $(if ($done) { $p.ExitCode } else { 'none' }), $(Version), service $(Wait-Running)" }

  'portable-start' { # p1: the folder with the exe, p2: the server, p3: its key: a downloaded app that already knows its server
    New-Item -ItemType Directory -Force $mine, 'C:\t\downloads' | Out-Null
    Write-Text "$mine\${service}2.toml" "[options]`ncustom-rendezvous-server = '$p2'`nrelay-server = '$p2'`nkey = '$p3'`napi-server = 'http://${p2}:21114'`nallow-auto-update = 'N'`n"
    Copy-Item (Exe $p1) C:\t\downloads; Start-Process (Exe C:\t\downloads); Start-Sleep 25; "window: $(& $PSCommandPath windows)" }
  'portable-password' { # Settings, Security, Set password, with mouse and keyboard
    $title = $service; Ui -Action click -Title $title -Name Maximize; Start-Sleep 2
    Ui -Action click -Title $title -Name Settings; Start-Sleep 3
    Ui -Action click -Title $title -Name Security; Start-Sleep 3; Shot portable-1-security
    Add-Type -Namespace Nd -Name Wheel -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y); [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, int d, UIntPtr e);'
    $clicked = ''
    for ($i = 0; $i -lt 30 -and -not $clicked; $i++) {
      $dump = (Ui -Action dump -Title $title) -split "`r?`n"
      $row = $dump | Where-Object { $f = $_ -split "`t"; $f.Count -ge 3 -and $f[1] -eq 'Set password' -and $f[2] -match '^\d+,(\d+),\d+,(\d+)$' -and [int]$Matches[1] -gt 120 -and [int]$Matches[1] + [int]$Matches[2] -lt 700 -and [int]$Matches[2] -gt 8 } | Select-Object -Last 1
      if ($row) { $clicked = Ui -Action click -Title $title -Name 'Set password'; break }
      [Nd.Wheel]::SetCursorPos(640, 450) | Out-Null; [Nd.Wheel]::mouse_event(0x800, 0, 0, -240, [UIntPtr]::Zero); Start-Sleep 1
    }
    $dump | Set-Content C:\t\out\portable-security.txt -Encoding utf8
    "set: $clicked"; Start-Sleep 3; Shot portable-2-set
    Ui -Action click -Title $title -Name 'I understand'; Start-Sleep 3
    Ui -Action dump -Title $title | Set-Content C:\t\out\portable-dialog.txt -Encoding utf8
    Ui -Action type -Title $title -Name 'Password*' -Role 42 -Text $p1; Start-Sleep 1
    Ui -Action type -Title $title -Name 'Confirmation*' -Role 42 -Text $p1; Start-Sleep 1; Shot portable-3-typed
    Ui -Action click -Title $title -Name OK; Start-Sleep 4; Shot portable-4-done }
}
