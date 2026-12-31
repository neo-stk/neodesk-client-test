# #1565 --enroll proof, Windows side. Installs NeoDesk Headless as the SYSTEM
# service, then runs `install.ps1 -Enroll` (which runs `neodesk.exe --enroll`)
# in three cases and checks the message, the exit code, the device token and
# the log folder. The server runs in WSL2 and is reached at 127.0.0.1 /
# https://desk.lab.example (see server.sh).
$ErrorActionPreference = 'Stop'
$enroll = 'C:\t\enroll'
$out = 'C:\t\out'; New-Item -ItemType Directory -Force -Path $out | Out-Null
function Info($m) { Write-Host "[win] $m" }
function Fail($m) { Write-Host "::error::$m"; exit 1 }

$key   = (Get-Content "$enroll\key" -Raw).Trim()
$token = (Get-Content "$enroll\token" -Raw).Trim()
$api   = 'https://desk.lab.example/client-api'
$sig   = '127.0.0.1:21116'

# desk.lab.example -> the WSL2 server on 127.0.0.1
Add-Content -Path "$env:windir\System32\drivers\etc\hosts" -Value "`n127.0.0.1 desk.lab.example"

# The Headless package (neodesk.exe + install.ps1) from the build artifact
$pkg = Get-ChildItem C:\t\win -Recurse -Filter 'install.ps1' | Select-Object -First 1
if (-not $pkg) { Fail 'no install.ps1 in the artifact' }
$dir = $pkg.Directory.FullName
Info "package $dir"

# Install the service (runs as SYSTEM). No enrol yet.
& powershell -ExecutionPolicy Bypass -File $pkg.FullName 2>&1 | Tee-Object "$out\install.log"
if ($LASTEXITCODE -ne 0) { Fail "install.ps1 exit $LASTEXITCODE" }

function Enroll($server, $apiUrl) {
    # Returns @{ out = <combined text>; code = <exit> }
    $f = "$out\enroll-$($script:n).log"; $script:n++
    & powershell -ExecutionPolicy Bypass -File $pkg.FullName -Enroll -Server $server -Key $key -Api $apiUrl -Token $token *>&1 |
        Tee-Object $f | Out-Null
    return @{ out = (Get-Content $f -Raw); code = $LASTEXITCODE }
}
$script:n = 0
$fail = $false

# 1) Untrusted certificate: the lab CA is NOT in the Windows store yet.
Info '--- 1) untrusted certificate ---'
$r = Enroll $sig $api
Write-Host $r.out
if ($r.code -eq 0) { Write-Host '::error::untrusted: exit was 0'; $fail = $true }
if ($r.out -notmatch 'certificate' -or $r.out -notmatch 'issuer is not trusted') { Write-Host '::error::untrusted: message missing'; $fail = $true }

# 2) Timeout: a black-hole API so the register never finishes in the wait; the
# service is up (real signal), so it answers its own log folder over the IPC.
Info '--- 2) timeout, log folder ---'
$r = Enroll $sig 'https://192.0.2.1/client-api'
Write-Host $r.out
if ($r.code -eq 0) { Write-Host '::error::timeout: exit was 0'; $fail = $true }
$folder = $null
if ($r.out -match "Its log says why:\s*(.+?)\s*$") { $folder = $Matches[1].Trim() }
if (-not $folder) { Write-Host '::error::timeout: no log folder in the message'; $fail = $true }
else {
    Info "log folder: $folder"
    if ($folder -notlike "$env:ProgramData*") { Write-Host "::error::log folder is not under ProgramData: $folder"; $fail = $true }
    if (-not (Test-Path $folder)) { Write-Host "::error::log folder does not exist: $folder"; $fail = $true }
    else {
        $logs = Get-ChildItem $folder -Filter '*.log' -ErrorAction SilentlyContinue
        if (-not $logs) { Write-Host "::error::log folder holds no .log: $folder"; $fail = $true }
        else { Info "service log present: $($logs.Name -join ', ')" }
    }
}

# 3) Admitted: trust the lab CA, then enrol for real.
Info '--- 3) admitted ---'
Import-Certificate -FilePath "$enroll\ca.crt" -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
$r = Enroll $sig $api
Write-Host $r.out
if ($r.code -ne 0) { Write-Host "::error::admitted: exit was $($r.code)"; $fail = $true }
if ($r.out -notmatch 'enrolled') { Write-Host '::error::admitted: message missing'; $fail = $true }

# the service's own config and its active device token (%ProgramData%)
Start-Sleep -Seconds 8
$cfg = Get-ChildItem "$env:ProgramData\NeoDesk Headless" -Recurse -Filter '*_local.toml' -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $cfg) { $cfg = Get-ChildItem "$env:ProgramData\NeoDesk Headless" -Recurse -Filter '*.toml' -ErrorAction SilentlyContinue | Where-Object { (Get-Content $_.FullName -Raw) -match 'neodesk-device-token' } | Select-Object -First 1 }
if (-not $cfg) { Write-Host '::error::admitted: no service config with a device token'; $fail = $true }
else {
    $c = Get-Content $cfg.FullName -Raw
    $status = if ($c -match "neodesk-enrollment-status\s*=\s*'([^']*)'") { $Matches[1] } else { '?' }
    $hasTok = $c -match "neodesk-device-token\s*=\s*'[^']+'"
    Info "service config: $($cfg.FullName) status=$status device-token=$hasTok"
    if ($status -ne 'approved') { Write-Host "::error::admitted: status is $status"; $fail = $true }
    if (-not $hasTok) { Write-Host '::error::admitted: no active device token'; $fail = $true }
}

if ($fail) { Fail 'one or more enroll checks failed' }
Info 'all enroll checks passed'
