# Approves the UAC prompt that is up with a separate administrator's
# account, as the administrator called to the computer does: fills the name
# and the password into the prompt on the secure desktop (test repo only;
# the accounts are this throwaway runner's own). The prompt and its policies
# stay as they are; Windows gives the secure desktop to SYSTEM only, so the
# filling runs there with PsExec.
#   windows-uac-approve.ps1 -User <name>   the password in ND_ADMIN_PW
# Prints no secret, takes no picture, and removes what it wrote.
param(
  [string]$User = '',
  # What runs on the secure desktop: fills in the lines of this file
  [string]$TypeFrom = ''
)
$ErrorActionPreference = 'Stop'

if ($TypeFrom) {
  # Everything below reads and fills the prompt by its fields' names. $said
  # goes to a file for the caller: names of fields before anything is typed.
  Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
  $said = "$TypeFrom.said"
  function Say($text) { Add-Content -LiteralPath $said -Value $text -Encoding utf8 }
  try {
    $name, $password = Get-Content -LiteralPath $TypeFrom
    Remove-Item -LiteralPath $TypeFrom -Force
    $consent = (Get-Process consent | Select-Object -First 1).Id
    $any = [System.Windows.Automation.Condition]::TrueCondition
    $tree = [System.Windows.Automation.TreeScope]
    $byProcess = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ProcessIdProperty, $consent)
    function Elements {
      foreach ($window in [System.Windows.Automation.AutomationElement]::RootElement.FindAll($tree::Children, $byProcess)) {
        $window
        $window.FindAll($tree::Descendants, $any)
      }
    }
    function Kind($e) { $e.Current.ControlType.ProgrammaticName -replace '^ControlType\.', '' }
    function Fill($e, $text) { $e.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($text) }
    function Press($e) {
      # The element itself, or the one around it that can be chosen
      $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
      for ($i = 0; $e -and $i -lt 5; $i++) {
        $pattern = $null
        if ($e.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$pattern)) { $pattern.Select(); return }
        if ($e.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pattern)) { $pattern.Invoke(); return }
        $e = $walker.GetParent($e)
      }
      throw 'nothing to press there'
    }
    function Named($like) { $all | Where-Object { $_.Current.Name -like $like } | Select-Object -First 1 }
    function Look($when) {
      Start-Sleep 1
      $script:all = @(Elements)
      Say "$when -> $(($all | Where-Object { $_.Current.Name } | ForEach-Object { "$(Kind $_): $($_.Current.Name)" }) -join ' | ')"
    }
    $short = $name.Split('\')[-1]
    Look 'the prompt'
    # Not $user: names ignore case, and that one is the parameter, a string
    $nameField = $all | Where-Object { (Kind $_) -eq 'Edit' -and -not $_.Current.IsPassword } | Select-Object -First 1
    if ($nameField) {
      Fill $nameField $name
    } elseif (-not (Named "*\$short")) {
      # It offers another administrator: this one is under More choices
      Press (Named 'More choices')
      Look 'more choices'
      $mine = Named "*$short*"
      if (-not $mine) { throw 'the prompt lists no such account' }
      Press $mine
      Look 'the account chosen'
    }
    $secret = $all | Where-Object { (Kind $_) -eq 'Edit' -and $_.Current.IsPassword } | Select-Object -First 1
    if (-not $secret) { throw 'the prompt has no field for a password' }
    Fill $secret $password
    $yes = $all | Where-Object { (Kind $_) -eq 'Button' -and $_.Current.Name -eq 'Yes' } | Select-Object -First 1
    if (-not $yes) { throw 'the prompt has no Yes button' }
    $yes.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Say 'filled and answered Yes'
    exit 0
  } catch {
    Say "stopped: $($_.Exception.Message)"
    exit 1
  }
}

$work = 'C:\nd-uac-secret'
New-Item -ItemType Directory -Force -Path $work | Out-Null
& icacls.exe $work /inheritance:r /grant:r 'SYSTEM:(OI)(CI)F' 'Administrators:(OI)(CI)F' | Out-Null
try {
  $psexec = Join-Path $work 'PsExec64.exe'
  Invoke-WebRequest -UseBasicParsing 'https://live.sysinternals.com/PsExec64.exe' -OutFile $psexec
  $signature = Get-AuthenticodeSignature -LiteralPath $psexec
  if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notlike '*O=Microsoft Corporation*') { throw 'PsExec is not signed by Microsoft' }
  $script = Join-Path $work 'type.ps1'
  Copy-Item -LiteralPath $PSCommandPath -Destination $script
  $consent = Get-Process consent -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $consent) { throw 'no UAC prompt is up' }
  $lines = Join-Path $work 'lines.txt'
  Set-Content -LiteralPath $lines -Value @("$env:COMPUTERNAME\$User", $env:ND_ADMIN_PW) -Encoding ascii
  $p = Start-Process -FilePath $psexec -NoNewWindow -PassThru -Wait -ArgumentList @('-accepteula', '-nobanner', '-s', '-i', $consent.SessionId, '-x',
    'powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $script, '-TypeFrom', $lines)
  "on the secure desktop of session $($consent.SessionId): exit $($p.ExitCode)"
  Get-Content -LiteralPath "$lines.said" -ErrorAction SilentlyContinue
  $null = $consent.WaitForExit(20000)
  "the prompt closed: $($consent.HasExited)"
  exit [int]($p.ExitCode -ne 0 -or -not $consent.HasExited)
} finally {
  Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
}
