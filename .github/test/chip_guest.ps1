# A Windows Server on a disk of its own, for the virtual computers of
# chip_windows.py. Written from the install image, without setup: the answer
# file does the rest at the first start.
#   chip_guest.ps1 -Iso <evaluation ISO> -Image <number in it> -Disk <vhdx> -Files <folder for C:\chip>
# Env: CHIP_PASSWORD of the Administrator.
param([string]$Iso, [int]$Image, [string]$Disk, [string]$Files)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
function Say($text) { "$(Get-Date -Format HH:mm:ss) $text" }

Say 'disk'
$cd = (Mount-DiskImage -ImagePath $Iso -PassThru | Get-Volume).DriveLetter
New-VHD -Path $Disk -SizeBytes 40GB -Dynamic | Out-Null
$number = (Mount-VHD -Path $Disk -Passthru | Get-Disk).Number
Initialize-Disk -Number $number -PartitionStyle GPT
$boot = New-Partition -DiskNumber $number -Size 260MB -GptType '{c12a7328-f81f-11d2-ba4b-00a0c93ec93b}'
$boot | Format-Volume -FileSystem FAT32 -Confirm:$false | Out-Null
$boot | Add-PartitionAccessPath -AccessPath 'S:'
$main = New-Partition -DiskNumber $number -UseMaximumSize
$main | Format-Volume -FileSystem NTFS -Confirm:$false | Out-Null
$main | Add-PartitionAccessPath -AccessPath 'W:'

Say 'Windows'
Expand-WindowsImage -ImagePath "${cd}:\sources\install.wim" -Index $Image -ApplyPath 'W:\' | Out-Null
# The image's own: the runner's newer one wants boot files that the image lacks
W:\Windows\System32\bcdboot.exe W:\Windows /s S: /f UEFI
if ($LASTEXITCODE) { throw "bcdboot: $LASTEXITCODE" }
Copy-Item -Recurse $Files W:\chip
New-Item -ItemType Directory -Force W:\Windows\Panther | Out-Null
$part = 'processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS"'
@"
<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend">
  <settings pass="oobeSystem">
    <component name="Microsoft-Windows-International-Core" $part>
      <InputLocale>en-US</InputLocale><SystemLocale>en-US</SystemLocale><UILanguage>en-US</UILanguage><UserLocale>en-US</UserLocale>
    </component>
    <component name="Microsoft-Windows-Shell-Setup" $part>
      <OOBE><HideEULAPage>true</HideEULAPage><ProtectYourPC>3</ProtectYourPC></OOBE>
      <UserAccounts><AdministratorPassword><Value>$env:CHIP_PASSWORD</Value><PlainText>true</PlainText></AdministratorPassword></UserAccounts>
      <AutoLogon><Enabled>true</Enabled><LogonCount>99</LogonCount><Username>Administrator</Username><Password><Value>$env:CHIP_PASSWORD</Value><PlainText>true</PlainText></Password></AutoLogon>
    </component>
  </settings>
</unattend>
"@ | Set-Content -Encoding UTF8 W:\Windows\Panther\unattend.xml

Dismount-VHD -Path $Disk
Dismount-DiskImage -ImagePath $Iso | Out-Null
Say 'ready'
