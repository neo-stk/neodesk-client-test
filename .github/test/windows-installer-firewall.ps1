# The exact client builds are supplied by the installer job in rename-e2e.yml.
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force $env:OUT | Out-Null

$script:failures = 0

function Assert-That([bool]$Passed, [string]$Step, [string]$Detail = '') {
    if ($Passed) {
        Write-Output "PASS $Step $Detail"
    } else {
        $script:failures++
        Write-Output "FAIL $Step $Detail"
    }
}

function Invoke-Installer([string]$File, [string[]]$Arguments, [int]$Timeout = 240000) {
    $process = Start-Process -FilePath $File -ArgumentList $Arguments -PassThru
    # Keep the handle even if a rejected argument exits before WaitForExit.
    $null = $process.Handle
    if (-not $process.WaitForExit($Timeout)) {
        & taskkill.exe /PID $process.Id /T /F | Out-Host
        return -1
    }
    return $process.ExitCode
}

function Invoke-Checked([string]$File, [string[]]$Arguments) {
    $code = Invoke-Installer $File $Arguments
    if ($code -ne 0) { throw "$File returned $code" }
}

function Get-Rules([string]$Product, [string]$Step, [string]$Program) {
    $output = & netsh.exe advfirewall firewall show rule name=all verbose
    if ($LASTEXITCODE -ne 0) { throw 'netsh could not list the firewall rules' }
    $name = [regex]::Escape("$Product Service")
    $file = [regex]::Escape($Program)
    $rules = @(($output -join "`n") -split '(?m)(?=^[ \t]*Rule Name:)' | Where-Object {
        $_ -match "(?m)^[ \t]*Rule Name:[ \t]*(?:$name|neodesk Service)[ \t]*$" -and
        $_ -match "(?m)^[ \t]*Program:[ \t]*$file[ \t]*$"
    })
    $output | Set-Content (Join-Path $env:OUT "$Product-$Step.txt")
    return ,$rules
}

function Assert-Rules([string]$Product, [int]$Expected, [string]$Step, [string]$Program = '') {
    if (-not $Program) { $Program = Join-Path $env:ProgramFiles "$Product\neodesk.exe" }
    $rules = Get-Rules $Product $Step $Program
    Assert-That ($rules.Count -eq $Expected) "$Product $Step" "expected $Expected firewall rules for $Program, found $($rules.Count)"
}

function Add-TestRule([string]$Name, [string]$Program) {
    & netsh.exe advfirewall firewall add rule "name=$Name" dir=in action=allow "program=$Program" | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "could not add fixture rule $Name for $Program" }
}

function Clear-TestRules([string]$Product, [string]$Program) {
    foreach ($name in "$Product Service", 'neodesk Service') {
        & netsh.exe advfirewall firewall delete rule "name=$name" "program=$Program" | Out-Null
    }
}

function Assert-Running([string]$Product) {
    (Get-Service -Name $Product).WaitForStatus('Running', [TimeSpan]::FromSeconds(30))
}

function Assert-Removed([string]$Product) {
    $until = (Get-Date).AddSeconds(30)
    $registry = "HKLM:\SOFTWARE\NeoDesk\$Product"
    $exe = Join-Path $env:ProgramFiles "$Product\neodesk.exe"
    while ((Get-Service -Name $Product -ErrorAction SilentlyContinue) -or
           (Test-Path $registry) -or (Test-Path $exe)) {
        if ((Get-Date) -ge $until) { throw "$Product still has a service, registry key or installed program" }
        Start-Sleep -Milliseconds 500
    }
}

function Remove-ExeInstall([string]$Installed, [string]$Product) {
    # The uninstaller stops the installed exe, including its own caller,
    # before the cleanup script finishes.
    $process = Start-Process -FilePath $Installed -ArgumentList '--uninstall' -PassThru
    if (-not $process.WaitForExit(240000)) {
        throw "$Product uninstall did not stop the program within four minutes"
    }
    Assert-Removed $Product
}

function Product-Code([string]$Product) {
    (Get-ItemProperty "HKLM:\SOFTWARE\NeoDesk\$Product" -Name MsiProductCode).MsiProductCode
}

function Run-Msi([string[]]$Arguments, [string]$Step) {
    $log = Join-Path $env:OUT "$Step.log"
    Invoke-Installer msiexec.exe ($Arguments + @('/qn', '/norestart', '/l*v', "`"$log`""))
}

function Invoke-Msi([string[]]$Arguments, [string]$Step) {
    $code = Run-Msi $Arguments $Step
    if ($code -ne 0) { throw "$Step returned $code" }
}

function Released-Product-Code([string]$Product) {
    (Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall' |
        Where-Object { $_.PSChildName -match '^\{' -and $_.GetValue('DisplayName') -eq $Product } |
        Select-Object -First 1).PSChildName
}

function Invoke-MsiSql($Database, [string]$Sql, $Record = $null) {
    $view = $Database.GetType().InvokeMember('OpenView', 'InvokeMethod', $null, $Database, @($Sql))
    try {
        $parameters = if ($null -ne $Record) { ,$Record } else { @() }
        $null = $view.GetType().InvokeMember('Execute', 'InvokeMethod', $null, $view, $parameters)
        $null = $view.GetType().InvokeMember('Close', 'InvokeMethod', $null, $view, @())
    } finally { $null = [Runtime.InteropServices.Marshal]::ReleaseComObject($view) }
}

function New-UpgradeMsi([string]$Source, [string]$Target, [switch]$FailAfterRemoveFiles) {
    # Give the fixture a new identity within the same upgrade family. The
    # package supports same-version major upgrades, so it removes the old MSI.
    Copy-Item $Source $Target
    $installer = New-Object -ComObject WindowsInstaller.Installer
    $db = $installer.GetType().InvokeMember('OpenDatabase', 'InvokeMethod', $null, $installer, @($Target, 1))
    try {
        $product = [Guid]::NewGuid().ToString('B').ToUpperInvariant()
        Invoke-MsiSql $db "UPDATE ``Property`` SET ``Value`` = '$product' WHERE ``Property`` = 'ProductCode'"
        if ($FailAfterRemoveFiles) {
            # Only this fixture copy contains the fault. Type 34 + in-script +
            # no impersonation runs the command during the transaction.
            # Sequence 3750 is between RemoveFiles (3500) and InstallFiles (4000).
            $action = $installer.GetType().InvokeMember('CreateRecord', 'InvokeMethod', $null, $installer, @(4))
            try {
                $null = $action.GetType().InvokeMember('StringData', 'SetProperty', $null, $action, @(1, 'FirewallRollbackFixture'))
                $null = $action.GetType().InvokeMember('IntegerData', 'SetProperty', $null, $action, @(2, 3106))
                $null = $action.GetType().InvokeMember('StringData', 'SetProperty', $null, $action, @(3, 'System64Folder'))
                $null = $action.GetType().InvokeMember('StringData', 'SetProperty', $null, $action, @(4, '"[System64Folder]cmd.exe" /d /c exit 42'))
                Invoke-MsiSql $db 'INSERT INTO `CustomAction` (`Action`, `Type`, `Source`, `Target`) VALUES (?, ?, ?, ?)' $action
            } finally { $null = [Runtime.InteropServices.Marshal]::ReleaseComObject($action) }
            Invoke-MsiSql $db "INSERT INTO ``InstallExecuteSequence`` (``Action``, ``Sequence``) VALUES ('FirewallRollbackFixture', 3750)"

        }

        $summary = $db.GetType().InvokeMember('SummaryInformation', 'GetProperty', $null, $db, @(1))
        try {
            $package = [Guid]::NewGuid().ToString('B').ToUpperInvariant()
            $null = $summary.GetType().InvokeMember('Property', 'SetProperty', $null, $summary, @(9, $package))
            $null = $summary.GetType().InvokeMember('Persist', 'InvokeMethod', $null, $summary, @())
        } finally { $null = [Runtime.InteropServices.Marshal]::ReleaseComObject($summary) }
        $null = $db.GetType().InvokeMember('Commit', 'InvokeMethod', $null, $db, @())
    } finally {
        $null = [Runtime.InteropServices.Marshal]::ReleaseComObject($db)
        $null = [Runtime.InteropServices.Marshal]::ReleaseComObject($installer)
    }
}

function Set-RollbackPolicy([bool]$Disabled) {
    $key = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Installer'
    if ($Disabled) {
        New-Item -Path $key -Force | Out-Null
        Set-ItemProperty -Path $key -Name DisableRollback -Value 1 -Type DWord
    } else {
        Remove-ItemProperty -Path $key -Name DisableRollback -ErrorAction SilentlyContinue
    }
}

# One app per job when PRODUCT names it, else all three
function Wanted([string]$Name) { -not $env:PRODUCT -or $env:PRODUCT -eq $Name }
$products = @(
    @{ Name = 'NeoDesk Desktop'; Artifacts = $env:NEW_DESKTOP; ReleasedMsi = $env:RELEASED_DESKTOP_MSI },
    @{ Name = 'NeoDesk Companion'; Artifacts = $env:NEW_COMPANION; ReleasedMsi = $env:RELEASED_COMPANION_MSI }
)

foreach ($item in $products | Where-Object { Wanted $_.Name }) {
    $product = $item.Name
    $msi = (Get-ChildItem $item.Artifacts -Filter 'neodesk-*.msi' -Recurse -File | Select-Object -First 1).FullName
    $exe = (Get-ChildItem $item.Artifacts -Filter 'neodesk-*.exe' -Recurse -File | Select-Object -First 1).FullName
    $installed = Join-Path $env:ProgramFiles "$product\neodesk.exe"
    $other = Join-Path $env:RUNNER_TEMP 'other-app.exe'

    $rollback = Join-Path $env:RUNNER_TEMP "$product rollback.msi"
    New-UpgradeMsi $msi $rollback -FailAfterRemoveFiles
    Invoke-Msi @('/i', "`"$($item.ReleasedMsi)`"") "$product-released-msi-before-rollback"
    $releasedCode = Released-Product-Code $product
    if (-not $releasedCode) { throw "No product code for the released $product" }
    Assert-Rules $product 2 'released-before-rollback'
    $step = "$product-released-rollback"
    $code = Run-Msi @('/i', "`"$rollback`"", 'FIREWALLRULES=0') $step
    $log = Get-Content -Raw (Join-Path $env:OUT "$step.log")
    Assert-That ($code -eq 1603 -and $log -match 'CustomAction FirewallRollbackFixture returned actual error code 42') "$product MSI hits the rollback fixture" "exit $code"
    Assert-That ((Released-Product-Code $product) -eq $releasedCode) "$product MSI restores the released product"
    Assert-Rules $product 2 'released-after-rollback'
    Invoke-Msi @('/x', $releasedCode) "$product-released-remove-after-rollback"
    Assert-Removed $product
    Clear-TestRules $product $installed

    foreach ($expected in 0, 2) {
        $upgrade = Join-Path $env:RUNNER_TEMP "$product upgrade $expected.msi"
        New-UpgradeMsi $msi $upgrade
        $options = @(if ($expected -eq 0) { 'FIREWALLRULES=0' })
        Invoke-Msi @('/i', "`"$($item.ReleasedMsi)`"") "$product-released-msi-$expected"
        Assert-Rules $product 2 "released-msi-$expected"
        $releasedCode = Released-Product-Code $product
        if (-not $releasedCode) { throw "No product code for the released $product" }
        Invoke-Msi (@('/i', "`"$upgrade`"") + $options) "$product-released-upgrade-$expected"
        Assert-Running $product
        $upgradedCode = Product-Code $product
        Assert-That ($upgradedCode -ne $releasedCode) "$product released-major-upgrade-$expected"
        Assert-Rules $product $expected "released-upgrade-$expected"
        Invoke-Msi @('/x', $upgradedCode) "$product-released-remove-$expected"
        Assert-Removed $product
        Assert-Rules $product 0 "released-removed-$expected"
        Clear-TestRules $product $installed
    }

    # An update into another folder leaves nothing for the old one, and no
    # rule of another program goes (neodesk#1218).
    $moved = Join-Path $env:SystemDrive "$product moved\$product\neodesk.exe"
    foreach ($policy in $false, $true) {
        $name = if ($policy) { 'moved-no-rollback' } else { 'moved' }
        Invoke-Msi @('/i', "`"$($item.ReleasedMsi)`"") "$product-$name-released"
        Assert-Rules $product 2 "$name-released"
        # The released MSI deletes two rules by the shared name alone, of any
        # program, on its way out. What it leaves of these must stay.
        foreach ($i in 1..4) { Add-TestRule 'neodesk Service' $other }
        Set-RollbackPolicy $policy
        try {
            Invoke-Msi @('/i', "`"$(Join-Path $env:RUNNER_TEMP "$product upgrade 2.msi")`"", "INSTALLFOLDER=`"$(Split-Path (Split-Path $moved))`"") "$product-$name-upgrade"
        } finally {
            Set-RollbackPolicy $false
        }
        Assert-Running $product
        Assert-That (Test-Path $moved) "$product $name is in the new folder" $moved
        Assert-Rules $product 0 "$name-old-folder"
        Assert-Rules $product 2 "$name-new-folder" $moved
        $kept = (Get-Rules $product "$name-other-program" $other).Count
        Assert-That ($kept -ge 2) "$product $name keeps the other program's rules" "$kept of 4 left"
        Invoke-Msi @('/x', (Product-Code $product)) "$product-$name-remove"
        Assert-Removed $product
        Assert-Rules $product 0 "$name-removed" $moved
        foreach ($program in $installed, $moved, $other) { Clear-TestRules $product $program }
    }

    # Windows Installer skips commit actions with rollback disabled, by the
    # policy or by the property (neodesk#1175).
    foreach ($case in @(
        @{ Name = 'policy-0'; Expected = 0; Options = @('FIREWALLRULES=0') },
        @{ Name = 'policy-2'; Expected = 2; Options = @() },
        @{ Name = 'property-0'; Expected = 0; Options = @('FIREWALLRULES=0', 'DISABLEROLLBACK=1') }
    )) {
        $expected = $case.Expected
        $name = "no-rollback-$($case.Name)"
        # Built by the released upgrades above.
        $upgrade = Join-Path $env:RUNNER_TEMP "$product upgrade $expected.msi"
        Invoke-Msi @('/i', "`"$($item.ReleasedMsi)`"") "$product-$name-released"
        Assert-Rules $product 2 "$name-released"
        Set-RollbackPolicy ($case.Name -like 'policy-*')
        try {
            Invoke-Msi (@('/i', "`"$upgrade`"") + $case.Options) "$product-$name-upgrade"
        } finally {
            Set-RollbackPolicy $false
        }
        Assert-Running $product
        $log = Get-Content -Raw (Join-Path $env:OUT "$product-$name-upgrade.log")
        Assert-That ($log -match 'RollbackDisabled') "$product $name ran with rollback disabled"
        Assert-Rules $product $expected "$name-upgrade"
        Invoke-Msi @('/x', (Product-Code $product)) "$product-$name-remove"
        Assert-Removed $product
        Assert-Rules $product 0 "$name-removed"
        Clear-TestRules $product $installed
    }

    $invalidMsi = Run-Msi @('/i', "`"$msi`"", 'FIREWALLRULES=2') "$product-msi-invalid"
    Assert-That ($invalidMsi -eq 1603) "$product MSI rejects an invalid value" "exit $invalidMsi"
    if ($invalidMsi -eq 0) { Invoke-Msi @('/x', (Product-Code $product)) "$product-msi-remove-invalid" }
    Assert-Removed $product

    foreach ($expected in 0, 2) {
        $options = @(if ($expected -eq 0) { 'FIREWALLRULES=0' })
        if ($product -eq 'NeoDesk Companion' -and $expected -eq 0) {
            $options += 'SERVER=127.0.0.1:21116'
        }
        Invoke-Msi (@('/i', "`"$msi`"") + $options) "$product-msi-install-$expected"
        Assert-Running $product
        Assert-Rules $product $expected "msi-install-$expected"
        if ($product -eq 'NeoDesk Companion' -and $expected -eq 0) {
            $content = Get-Content (Join-Path (Split-Path $installed) 'neodesk-install.txt') -ErrorAction SilentlyContinue
            Assert-That ($content -contains 'server=127.0.0.1:21116') "$product MSI retains SERVER with firewall rules off"
        }
        $oldCode = Product-Code $product

        $upgrade = Join-Path $env:RUNNER_TEMP "$product upgrade $expected.msi"
        Invoke-Msi @('/i', "`"$upgrade`"") "$product-msi-upgrade-$expected"
        Assert-Running $product
        $newCode = Product-Code $product
        Assert-That ($oldCode -ne $newCode) "$product MSI performs major update $expected"
        Assert-Rules $product $expected "msi-update-$expected"

        # Repair must reconcile the firewall with the saved choice.
        Clear-TestRules $product $installed
        if ($expected -eq 0) { Add-TestRule "$product Service" $installed }
        Invoke-Msi @('/fa', $newCode) "$product-msi-repair-$expected"
        Assert-Rules $product $expected "msi-repair-$expected"

        # More than a pair, and a shared-name rule for another executable.
        foreach ($i in 1..3) { Add-TestRule "$product Service" $installed }
        Add-TestRule 'neodesk Service' $installed
        Add-TestRule 'neodesk Service' $other
        Assert-Rules $product ($expected + 4) "msi-duplicates-$expected"
        Invoke-Msi @('/x', $newCode) "$product-msi-remove-$expected"
        Assert-Removed $product
        Assert-Rules $product 0 "msi-removed-$expected"
        Assert-Rules $product 1 "msi-other-program-$expected" $other
        Clear-TestRules $product $installed
        Clear-TestRules $product $other
    }

    foreach ($arg in 'FIREWALLRULES=2', 'FIREWALLRULES=', '/FIREWALLRULES=0', 'FIREWALLRULE=0') {
        $code = Invoke-Installer $exe @('--silent-install', $arg)
        Assert-That ($code -eq 1) "$product EXE rejects $arg" "exit $code"
        if (Test-Path $installed) { Remove-ExeInstall $installed $product }
        Assert-Removed $product
    }
    $env:NO_DIALOG = 'Y'
    $env:WRITE_TO_FILE = Join-Path $env:OUT "$product-interactive-error.txt"
    try {
        $code = Invoke-Installer $exe @('--install', 'FIREWALLRULES=0') 20000
        $message = Get-Content $env:WRITE_TO_FILE -ErrorAction SilentlyContinue
        Assert-That ($code -eq 1 -and $message -like '*--silent-install*') "$product EXE rejects the option outside silent install" "exit $code"
        Assert-Removed $product
    } finally {
        Remove-Item Env:NO_DIALOG, Env:WRITE_TO_FILE
    }

    Invoke-Checked $exe @('--elevate', '--silent-install', 'FIREWALLRULES=0')
    Assert-Running $product
    Assert-Rules $product 0 'exe-opt-out'
    Invoke-Checked $exe @('--silent-install')
    Assert-Running $product
    Assert-Rules $product 0 'exe-reinstall-opt-out'

    # Keep the installed file locked across the old uninstall, copy and
    # binary comparison. The failed explicit opt-in must keep the saved 0.
    Stop-Service -Name $product -Force
    $locked = [IO.File]::Open($installed, 'Open', 'Read', 'None')
    try {
        $failedCopy = Invoke-Installer $exe @('--silent-install', 'FIREWALLRULES=1')
        Assert-That ($failedCopy -eq 1) "$product locked EXE reinstall fails" "exit $failedCopy"
        $saved = (Get-ItemProperty "HKLM:\SOFTWARE\NeoDesk\$product" -Name FIREWALLRULES -ErrorAction SilentlyContinue).FIREWALLRULES
        Assert-That ($saved -eq '0') "$product failed EXE reinstall keeps opt-out" "saved $saved"
        Assert-Rules $product 0 'exe-failed-copy'
    } finally {
        $locked.Dispose()
    }
    Invoke-Checked $exe @('--silent-install')
    Assert-Running $product
    Assert-Rules $product 0 'exe-retry'

    Add-TestRule "$product Service" $installed
    Add-TestRule "$product Service" $other
    Assert-Rules $product 1 'exe-opt-out-uninstall-fixture'
    Remove-ExeInstall $installed $product
    Assert-Rules $product 0 'exe-removed-opt-out'
    Assert-Rules $product 1 'exe-other-program' $other
    Clear-TestRules $product $other

    Invoke-Checked $exe @('--silent-install')
    Assert-Running $product
    Assert-Rules $product 2 'exe-default'
    Stop-Service -Name $product -Force
    $locked = [IO.File]::Open($installed, 'Open', 'Read', 'None')
    try {
        $failedCopy = Invoke-Installer $exe @('--silent-install', 'FIREWALLRULES=0')
        Assert-That ($failedCopy -eq 1) "$product locked EXE opt-out reinstall fails" "exit $failedCopy"
        $saved = (Get-ItemProperty "HKLM:\SOFTWARE\NeoDesk\$product" -Name FIREWALLRULES -ErrorAction SilentlyContinue).FIREWALLRULES
        Assert-That ($saved -eq '1') "$product failed EXE reinstall keeps opt-in" "saved $saved"
        Assert-Rules $product 2 'exe-failed-copy-default'
    } finally {
        $locked.Dispose()
    }
    Invoke-Checked $exe @('--silent-install')
    Assert-Running $product
    Assert-Rules $product 2 'exe-reinstall-default'
    Remove-ExeInstall $installed $product
    Assert-Rules $product 0 'exe-removed'
}

if (Wanted 'NeoDesk Headless') {
    $product = 'NeoDesk Headless'
    $installer = (Get-ChildItem $env:NEW_HEADLESS -Filter install.ps1 -Recurse -File | Select-Object -First 1).FullName
    $command = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$installer`"")
    $invalid = Invoke-Installer powershell.exe ($command + @('-FirewallRules', '2'))
    Assert-That ($invalid -eq 1) "$product rejects an invalid value" "exit $invalid"
    if ($invalid -eq 0) { Invoke-Checked powershell.exe ($command + '-Uninstall') }
    Assert-Removed $product

    Invoke-Checked powershell.exe ($command + @('-FirewallRules', '0'))
    Assert-Running $product
    Assert-Rules $product 0 'opt-out'
    Invoke-Checked powershell.exe $command
    Assert-Running $product
    Assert-Rules $product 0 'update'
    Invoke-Checked powershell.exe ($command + '-Uninstall')
    Assert-Removed $product

    Invoke-Checked powershell.exe $command
    Assert-Running $product
    Assert-Rules $product 0 'default'
    Invoke-Checked powershell.exe ($command + @('-FirewallRules', '1'))
    Assert-Rules $product 2 'opt-in'
    Invoke-Checked powershell.exe $command
    Assert-Rules $product 2 'update-opt-in'
    Invoke-Checked powershell.exe ($command + @('-FirewallRules', '0'))
    Assert-Rules $product 0 'explicit-opt-out-over-opt-in'
    Invoke-Checked powershell.exe ($command + '-Uninstall')
    Assert-Removed $product
    Assert-Rules $product 0 'removed'
}

if ($script:failures) { throw "$script:failures firewall assertions failed" }
