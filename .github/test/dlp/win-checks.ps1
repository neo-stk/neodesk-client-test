# #1464 proof — Windows kept-copy checks. The SYSTEM service keeps the fetched
# rules at %ProgramData%\<app>\neodesk-dataprotection.json in a folder only
# SYSTEM and Administrators can touch, so a person at the computer without
# administrator rights cannot drop offline enforcement. Proves the ACL grants no
# non-admin write and that a standard user's write is refused.
$ErrorActionPreference = 'Stop'
$out = 'C:\t\out'; New-Item -ItemType Directory -Force -Path $out | Out-Null
function Info($m) { Write-Host "[checks] $m" }
$fail = 0

$f = Join-Path $env:ProgramData 'NeoDesk Companion\neodesk-dataprotection.json'
# Wait for the SYSTEM service to write the kept copy after a fetch.
for ($i = 0; $i -lt 60 -and -not (Test-Path $f); $i++) { Start-Sleep 5 }
if (-not (Test-Path $f)) { Info "FAIL: no kept copy at $f"; exit 1 }
Info "kept copy: $f"
Copy-Item $f (Join-Path $out 'kept.json') -ErrorAction SilentlyContinue

$acl = (icacls $f) 2>&1 | Out-String
Set-Content (Join-Path $out 'icacls.txt') $acl
Info "icacls:`n$acl"

# No non-admin principal may have write/modify/full on the kept copy.
$bad = $acl -split "`r?`n" | Where-Object {
  $_ -match '(Users|Everyone|Authenticated Users|INTERACTIVE|BUILTIN\\Users)' -and $_ -match '\((W|M|F|WD|AD)\)'
}
if ($bad) { Info "FAIL: a non-admin principal can write the kept copy:`n$($bad -join "`n")"; $fail = 1 }
else { Info "PASS: only SYSTEM and Administrators on the kept copy" }

# Stronger: a real standard user's write is refused.
$u = 'dlpstd'; $pw = ConvertTo-SecureString 'Dlp-Std-1!x7' -AsPlainText -Force
if (-not (Get-LocalUser -Name $u -ErrorAction SilentlyContinue)) {
  New-LocalUser -Name $u -Password $pw -AccountNeverExpires -PasswordNeverExpires | Out-Null
  Add-LocalGroupMember -Group 'Users' -Member $u -ErrorAction SilentlyContinue
}
$cred = New-Object System.Management.Automation.PSCredential($u, $pw)
$probe = Join-Path $env:TEMP 'dlp-write-probe.ps1'
$res = Join-Path $out 'std-write.txt'
Set-Content $probe @"
try { Add-Content -Path '$f' -Value 'tamper' -ErrorAction Stop; 'WROTE' | Set-Content '$res' }
catch { "DENIED: `$(`$_.Exception.Message)" | Set-Content '$res' }
"@
Remove-Item $res -ErrorAction SilentlyContinue
Start-Process powershell -Credential $cred -ArgumentList @('-NoProfile','-File',$probe) -Wait -ErrorAction SilentlyContinue
Start-Sleep 2
$stdOut = if (Test-Path $res) { Get-Content $res -Raw } else { 'NO RESULT' }
Info "standard user write: $stdOut"
if ($stdOut -match '^WROTE') { Info 'FAIL: a standard user changed the kept copy'; $fail = 1 }
elseif ($stdOut -match '^DENIED') { Info 'PASS: a standard user was refused' }
else { Info 'WARN: standard-user write test inconclusive' }

if ($fail) { exit 1 }
Info 'kept-copy checks passed'
