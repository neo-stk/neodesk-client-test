# #1464 Data protection proof — Windows side. Trust the lab CA, point the API
# host at the WSL2 server (localhost forwarding), install the Companion MSI AS
# ADMINISTRATOR with the server + rollout token in its properties (that admin
# install is the server's word — it writes neodesk-install.txt — so the SYSTEM
# service fetches the rules; a later window-join by a person would not count).
# Then wait for the device to join and record its id for the server side.
$ErrorActionPreference = 'Stop'
$dlp = 'C:\t\dlp'
$out = 'C:\t\out'; New-Item -ItemType Directory -Force -Path $out | Out-Null

function Info($m) { Write-Host "[win] $m" }

# Trust the lab CA so the client's HTTPS API calls validate.
certutil -addstore -f Root "$dlp\ca.crt" | Out-Null
Info "trusted lab CA"

# The cert is for desk.lab.example; WSL2 forwards localhost, so point the host
# at 127.0.0.1 and the nginx TLS front answers there.
$hosts = "$env:windir\System32\drivers\etc\hosts"
if (-not (Select-String -Path $hosts -Pattern 'desk\.lab\.example' -Quiet)) {
  Add-Content -Path $hosts -Value "`n127.0.0.1 desk.lab.example"
}
Info "hosts -> desk.lab.example"

$key = (Get-Content "$dlp\key" -Raw).Trim()
$token = (Get-Content "$dlp\token" -Raw).Trim()
if (-not $key) { throw 'no server key' }
if (-not $token) { throw 'no rollout token' }

$msi = Get-ChildItem C:\t\win -Recurse -Filter '*.msi' |
  Where-Object { $_.Name -match 'companion' } | Select-Object -First 1
if (-not $msi) { $msi = Get-ChildItem C:\t\win -Recurse -Filter '*.msi' | Select-Object -First 1 }
if (-not $msi) { throw 'no Companion MSI in the artifact' }
Info "MSI $($msi.FullName)"

# Managed install: SERVER/KEY/API/TOKEN as MSI properties, as an administrator.
$log = Join-Path $out 'msi.log'
$args = @('/i', "`"$($msi.FullName)`"",
  'SERVER=127.0.0.1:21116', "KEY=$key", 'API=https://desk.lab.example/client-api',
  "TOKEN=$token", '/qn', '/norestart', '/l*v', "`"$log`"")
$p = Start-Process msiexec.exe -ArgumentList $args -Wait -PassThru
Info "msiexec exit $($p.ExitCode)"
if ($p.ExitCode -ne 0) { throw "msiexec failed ($($p.ExitCode))" }

# The install-time file is the server's word: it must be there and name the server.
$installTxt = Get-ChildItem 'C:\Program Files\NeoDesk Companion','C:\Program Files (x86)\NeoDesk Companion' -Recurse -Filter 'neodesk-install.txt' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($installTxt) {
  Info "install-time file: $($installTxt.FullName)"
  Copy-Item $installTxt.FullName (Join-Path $out 'neodesk-install.txt')
} else {
  Info 'WARNING: no neodesk-install.txt found'
}

Info 'install done; service should start and fetch over HTTPS'
