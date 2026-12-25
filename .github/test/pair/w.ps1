# The Windows side: w.ps1 <action> [arguments]. Texts go through files, UTF-8.
param([string]$a, [string]$p1, [string]$p2, [string]$p3, [string]$p4, [string]$p5)
# Started from the Linux side, Windows PowerShell inherits PowerShell 7's module folders and loads modules it can't use
$env:PSModulePath = "$env:ProgramFiles\WindowsPowerShell\Modules;$env:SystemRoot\System32\WindowsPowerShell\v1.0\Modules"
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$app = "$env:ProgramFiles\NeoDesk Desktop\neodesk.exe"; $svc = "$env:ProgramFiles\NeoDesk Headless\neodesk.exe"
function Use-Kb {
    Add-Type -TypeDefinition @'
using System; using System.Text; using System.Threading; using System.Runtime.InteropServices;
public static class NdKb {
  [StructLayout(LayoutKind.Sequential)] public struct G { public int cb, flags; public IntPtr active, focus, capture, menu, move, caret; public int l, t, r, b; }
  [DllImport("user32.dll")] static extern bool GetGUIThreadInfo(uint t, ref G g); [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint p); [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n); [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr FindWindowEx(IntPtr p, IntPtr a, string c, string n);
  [DllImport("user32.dll")] static extern bool AttachThreadInput(uint a, uint b, bool on); [DllImport("user32.dll")] static extern IntPtr SetFocus(IntPtr h);
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr w, IntPtr l); [DllImport("user32.dll")] static extern void keybd_event(byte vk, byte sc, uint f, UIntPtr e);
  [DllImport("user32.dll")] static extern short VkKeyScan(char c); [DllImport("user32.dll")] static extern uint MapVirtualKey(uint c, uint t);
  static string N(IntPtr h) { var c = new StringBuilder(200); var t = new StringBuilder(200); GetClassName(h, c, 200); GetWindowText(h, t, 200); return h + " " + c + " '" + t + "'"; }
  public static string Focus() { var f = GetForegroundWindow(); uint p; var g = new G(); g.cb = Marshal.SizeOf(typeof(G)); GetGUIThreadInfo(GetWindowThreadProcessId(f, out p), ref g); return "foreground " + N(f) + " of " + p + ", keyboard " + N(g.focus); }
  static IntPtr View(IntPtr top) { var v = FindWindowEx(top, IntPtr.Zero, "FLUTTERVIEW", null); if (v != IntPtr.Zero) return v; for (var c = FindWindowEx(top, IntPtr.Zero, null, null); c != IntPtr.Zero; c = FindWindowEx(top, c, null, null)) { v = View(c); if (v != IntPtr.Zero) return v; } return IntPtr.Zero; }
  public static string ToView(IntPtr top) { uint p; var v = View(top); var me = GetCurrentThreadId(); var it = GetWindowThreadProcessId(top, out p); AttachThreadInput(me, it, true); SetFocus(v); AttachThreadInput(me, it, false); return "view " + N(v); }
  public static void Keys(string s) { foreach (var c in s) { var k = VkKeyScan(c); bool sh = (k & 0x100) != 0; byte vk = (byte)k; if (sh) keybd_event(16, 42, 0, UIntPtr.Zero); keybd_event(vk, (byte)MapVirtualKey(vk, 0), 0, UIntPtr.Zero); keybd_event(vk, (byte)MapVirtualKey(vk, 0), 2, UIntPtr.Zero); if (sh) keybd_event(16, 42, 2, UIntPtr.Zero); Thread.Sleep(30); } }
  public static void Paste() { keybd_event(17, 29, 0, UIntPtr.Zero); keybd_event(86, 47, 0, UIntPtr.Zero); keybd_event(86, 47, 2, UIntPtr.Zero); keybd_event(17, 29, 2, UIntPtr.Zero); }
  public static void Chars(IntPtr top, string s) { foreach (var c in s) { SendMessage(View(top), 0x102, (IntPtr)c, (IntPtr)1); Thread.Sleep(20); } }
}
'@
}
switch ($a) {
  'clip-set' { [Windows.Forms.Clipboard]::SetText([IO.File]::ReadAllText($p1)) }
  'clip-get' { [IO.File]::WriteAllText($p1, [Windows.Forms.Clipboard]::GetText()) }
  'clip-setimg' { $i = [Drawing.Image]::FromFile($p1); [Windows.Forms.Clipboard]::SetImage($i); Start-Sleep 1 }
  'clip-getimg' { $i = [Windows.Forms.Clipboard]::GetImage(); if ($i) { $i.Save($p1, [Drawing.Imaging.ImageFormat]::Png); "$($i.Width)x$($i.Height)" } else { 'none' } }
  'clip-setfiles' { Set-Clipboard -LiteralPath (Get-ChildItem -LiteralPath $p1 -Force | ForEach-Object FullName) }
  'clip-formats' { ([Windows.Forms.Clipboard]::GetDataObject()).GetFormats($false) -join ',' }
  'paste' { # Ctrl+V in a window of the desktop's own Explorer
    New-Item -ItemType Directory -Force $p1 | Out-Null; $name = Split-Path $p1 -Leaf
    Add-Type -Namespace Nd -Name Win -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h); [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int n);'
    explorer.exe $p1; Start-Sleep 5
    $win = (New-Object -ComObject Shell.Application).Windows() | Where-Object { $_.LocationURL -like "*/$name" } | Select-Object -First 1
    if (-not $win) { 'no Explorer window'; break }
    [Nd.Win]::ShowWindow([IntPtr]$win.HWND, 3) | Out-Null; [Nd.Win]::SetForegroundWindow([IntPtr]$win.HWND) | Out-Null; Start-Sleep 1
    [Windows.Forms.SendKeys]::SendWait('{F5}'); Start-Sleep 1; [Windows.Forms.SendKeys]::SendWait('^v')
    $old = -1; for ($i = 0; $i -lt 40; $i++) { Start-Sleep 1; $m = Get-ChildItem $p1 -Recurse -Force -File | Measure-Object Length -Sum; if ($i -gt 6 -and $m.Count -gt 2 -and $m.Sum -eq $old) { break }; $old = $m.Sum }
    "Explorer $((Get-Process explorer | Select-Object -First 1).Id): $($m.Count) files after $i s"
    if ($p2) { powershell.exe -NoProfile -File $PSCommandPath shot $p2 }
    $win.Quit() }
  'shot' { $b = [Windows.Forms.SystemInformation]::VirtualScreen; $m = New-Object Drawing.Bitmap $b.Width, $b.Height; $g = [Drawing.Graphics]::FromImage($m); $g.CopyFromScreen($b.Left, $b.Top, 0, 0, $m.Size); $m.Save($p1, [Drawing.Imaging.ImageFormat]::Png) }
  'press' { # the mouse at a place on the screen
    Add-Type -Namespace Nd -Name Mouse -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y); [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, UIntPtr e);'
    [Nd.Mouse]::SetCursorPos([int]$p1, [int]$p2) | Out-Null; Start-Sleep -Milliseconds 300
    [Nd.Mouse]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 80; [Nd.Mouse]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero) }
  'start' { Start-Process -FilePath $app -ArgumentList "--$p1" }
  'kill' { Get-CimInstance Win32_Process -Filter "Name='neodesk.exe'" | Where-Object { $_.CommandLine -match $p1 } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force } }
  'opt' { & $app --option $p1 $p2 | Out-Null; "$p1=$(& $app --option $p1 | Select-Object -Last 1)" }
  'nd' { $l = @("--$p1"); if ($p2) { $l += $p2 }; & $app $l 2>$null | Select-Object -Last 1 }
  'screens' { ([Windows.Forms.Screen]::AllScreens | ForEach-Object { "$($_.Bounds.Width)x$($_.Bounds.Height)" }) -join ' ' }
  'procs' { Get-CimInstance Win32_Process -Filter "Name='neodesk.exe'" | ForEach-Object { "$($_.SessionId) $($_.CommandLine)" } }
  'tree' { Get-ChildItem -LiteralPath $p1 -Recurse -Force | ForEach-Object { $n = $_.FullName.Substring($p1.Length).Replace('\', '/'); if ($_.PSIsContainer) { "$n/" } else { "$n " + ([BitConverter]::ToString([Security.Cryptography.MD5]::Create().ComputeHash([IO.File]::ReadAllBytes($_.FullName))) -replace '-').ToLower() } } | Set-Content -Encoding utf8 $p2 }
  'lock-like-windows-11' { # Windows Server asks for Ctrl+Alt+Delete at its lock screen
    Set-ItemProperty HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System DisableCAD 1 -Type DWord }
  'lock' { rundll32.exe user32.dll,LockWorkStation }
  'locked' { $me = (Get-Process -Id $PID).SessionId; if (Get-Process LogonUI -ErrorAction SilentlyContinue | Where-Object SessionId -eq $me) { 'yes' } else { 'no' } }
  'account-password' { ([ADSI]"WinNT://./$env:USERNAME,user").SetPassword([IO.File]::ReadAllText($p1))
    Add-Type -AssemblyName System.DirectoryServices.AccountManagement
    "the account takes it: $((New-Object DirectoryServices.AccountManagement.PrincipalContext 'Machine').ValidateCredentials($env:USERNAME, [IO.File]::ReadAllText($p1)))" }
  'hold' { $f = [IO.File]::Open($p1, 'Open', 'ReadWrite', 'None'); Start-Sleep ([int]$p2); $f.Close() }
  'receiver-clear' { [IO.File]::WriteAllText('C:\t\clear.txt', 'x'); Start-Sleep 1 }
  'privacy' { # the program that covers the screen and its visible windows, found by name: they lie in a layer EnumWindows leaves out, and hide from screenshots
    Add-Type -TypeDefinition @'
using System; using System.Collections.Generic; using System.Runtime.InteropServices;
public static class NdTop {
  public struct R { public int Left, Top, Right, Bottom; }
  [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr FindWindowEx(IntPtr p, IntPtr after, string c, string name);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h); [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out R r);
  public static List<string> Shown() { var l = new List<string>(); var h = IntPtr.Zero; R r; while ((h = FindWindowEx(IntPtr.Zero, h, "RustDeskPrivacyWindowClass", "RustDeskPrivacyWindow")) != IntPtr.Zero) if (IsWindowVisible(h) && GetWindowRect(h, out r)) l.Add((r.Right - r.Left) + "x" + (r.Bottom - r.Top)); return l; }
}
'@
    $q = @(Get-CimInstance Win32_Process -Filter "Name='RuntimeBroker_neodesk.exe'"); $b = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    $w = @([NdTop]::Shown()); $full = $w -contains "$($b.Width)x$($b.Height)"
    "$(if ($full) { 'shown' } else { 'hidden' }), windows: $($w -join ' '), screen $($b.Width)x$($b.Height), program: $(if ($q) { $q.CommandLine -join ' ' } else { 'none' })" }
  'rdp-on' { # Remote Desktop for a person of its own, whose password is in the file
    Set-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server' fDenyTSConnections 0; Enable-NetFirewallRule -DisplayGroup 'Remote Desktop' -ErrorAction SilentlyContinue
    $c = [ADSI]'WinNT://.'; $u = $c.Create('User', 'ndrdp'); $u.SetPassword([IO.File]::ReadAllText($p1)); $u.SetInfo(); net localgroup Administrators ndrdp /add | Out-Null; "rdp: $((Get-Service TermService).Status), may sign in: $((net localgroup Administrators) -contains 'ndrdp')" }
  'rdp-sessions' { $l = @(quser 2>$null) | Where-Object { $_ -match "^[> ]$p1\s" }; if ($l -match 'rdp-tcp#\d+\s+\d+\s+Active') { "Active $(($l | Select-Object -First 1).Trim() -replace '\s+', ' ')" } else { "none $l" } }
  'rdp-end' { Get-Process mstsc -ErrorAction SilentlyContinue | Stop-Process -Force; @(quser 2>$null) | Where-Object { $_ -match "^[> ]$p1\s" } | ForEach-Object { if ($_ -match '\s(\d+)\s+(Active|Disc)') { logoff $Matches[1] } } }
  'mstsc' { cmdkey /generic:TERMSRV/localhost "/user:$env:COMPUTERNAME\$p2" "/pass:$([IO.File]::ReadAllText($p3))" | Out-Null; reg add 'HKCU\Software\Microsoft\Terminal Server Client' /v AuthenticationLevelOverride /t REG_DWORD /d 0 /f | Out-Null
    Start-Process mstsc "/v:localhost:$p1 /w:900 /h:600" }
  'web' { Start-Process -WindowStyle Hidden (Get-ChildItem C:\hostedtoolcache\windows\Python\3.*\x64\python.exe | Select-Object -Last 1).FullName "-m http.server $p1 --bind 127.0.0.1 --directory $p2" }
  'web-end' { Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'http.server 808' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force } }
  'fetch' { (curl.exe -s "http://127.0.0.1:$p1/m.txt" | Out-String).Trim() }
  'burst' { & (Get-ChildItem C:\hostedtoolcache\windows\Python\3.*\x64\python.exe | Select-Object -Last 1).FullName C:\t\wl\burst.py $p1 $p2 $p3 $p4 }
  'ports' { @(Get-NetTCPConnection -State Listen -LocalAddress 127.0.0.1 -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -in 18080, 18081, 13389 }).Count }
  'peer' { # what the person's app keeps for that computer
    $d = Get-ChildItem "$env:APPDATA\NeoDesk*" -Directory | Select-Object -First 1; if (-not $d) { $d = New-Item -ItemType Directory "$env:APPDATA\NeoDesk Desktop" }
    New-Item -ItemType Directory -Force "$($d.FullName)\config\peers" | Out-Null; Copy-Item $p2 "$($d.FullName)\config\peers\$p1.toml" -Force; "$($d.FullName)" }
  'start2' { Start-Process -FilePath $app -ArgumentList $(if ($p3) { "--$p1 $p2 --password $p3" } else { "--$p1 $p2" }) }
  'person' { # p1: the window's title has this, p2: a password. Answers the prompt with mouse and keys alone, as a person does, once after a click away to the taskbar; says who had the keyboard each time
    Use-Kb; Add-Type -Namespace Nd -Name Ms -MemberDefinition '[DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, UIntPtr e);'
    function Click-At($x, $y) { [Windows.Forms.Cursor]::Position = New-Object Drawing.Point $x, $y; Start-Sleep -Milliseconds 250; [Nd.Ms]::mouse_event(2, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 60; [Nd.Ms]::mouse_event(4, 0, 0, 0, [UIntPtr]::Zero); Start-Sleep -Milliseconds 700 }
    # The field is a little above the middle of the 1024x768 screen, the taskbar at its bottom
    "at first: $([NdKb]::Focus())"; Click-At 512 371; "after a click into the field: $([NdKb]::Focus())"
    Click-At 90 745; "after a click on the taskbar: $([NdKb]::Focus())"; Click-At 512 371; "back in the field: $([NdKb]::Focus())"
    [NdKb]::Keys($p2); Start-Sleep 1; & $PSCommandPath shot 'C:\t\out\tunnels-typed-windows.png'; [Windows.Forms.SendKeys]::SendWait('{ENTER}') }
  'trust-front' { Import-Certificate -FilePath C:\t\ca.crt -CertStoreLocation Cert:\LocalMachine\Root | Out-Null; Add-Content C:\Windows\System32\drivers\etc\hosts "`n$p1 console.lab"; "front: $((curl.exe -s --ssl-no-revoke --retry 8 --retry-delay 1 --retry-all-errors -o NUL -w '%{http_code}' https://console.lab/api/health) )" }
  'service-join' { Expand-Archive C:\t\svc.zip C:\t\svc -Force; $i = Get-ChildItem C:\t\svc -Recurse -Filter install.ps1 | Select-Object -First 1; & $i.FullName 2>&1 | Select-Object -Last 2
    $t = [IO.File]::ReadAllText($p1).Trim(); (& $svc --enroll --server $p2 --key $p3 --token $t --api $p4 2>&1 | Select-Object -Last 1) -replace [regex]::Escape($t), '<token>'; Restart-Service 'NeoDesk Headless'; "service: $((Get-Service 'NeoDesk Headless').Status)" }
  'service-id' { & $svc --get-id 2>$null | Select-Object -Last 1 }
  'service-version' { & $svc --version 2>$null | Select-Object -Last 1 }
  'service-password' { & $svc --password $p1 2>$null | Select-Object -Last 1 }
  # Joined again: the addresses it joined with are fixed, --option does not change them
  'service-rejoin' { $t = [IO.File]::ReadAllText($p1).Trim(); (& $svc --enroll --server $p2 --key $p3 --token $t --api $p4 2>&1 | Select-Object -Last 1) -replace [regex]::Escape($t), '<token>'; Restart-Service 'NeoDesk Headless'; Start-Sleep 6; "service api: $(& $svc --option api-server 2>$null | Select-Object -Last 1)" }
  'service-log' { Get-ChildItem 'C:\ProgramData\NeoDesk Headless\log' -Recurse -Filter *.log -ErrorAction SilentlyContinue | ForEach-Object { Get-Content $_.FullName -ErrorAction SilentlyContinue } | Where-Object { $_ -match 'ERROR|terminal as|file helper' } }
  'receiver-end' { Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -match 'w\.ps1"? receiver' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force } }
  'receiver' {
    $f = New-Object Windows.Forms.Form; $f.Text = 'receiver'; $f.StartPosition = 'Manual'; $f.Left = 0; $f.Top = 330; $f.Width = 700; $f.Height = 380; $f.TopMost = $true
    $t = New-Object Windows.Forms.TextBox; $t.Multiline = $true; $t.Dock = 'Fill'; $t.Text = ''; $f.Controls.Add($t); $script:up = 0; $script:down = 0
    $t.Add_MouseWheel({ if ($_.Delta -gt 0) { $script:up += $_.Delta } else { $script:down -= $_.Delta } })
    $k = New-Object Windows.Forms.Timer; $k.Interval = 300; $k.Add_Tick({ if (Test-Path 'C:\t\clear.txt') { Remove-Item 'C:\t\clear.txt'; $t.Text = '' }; [IO.File]::WriteAllText('C:\t\typed.txt', $t.Text); [IO.File]::WriteAllText('C:\t\wheel.txt', "$($script:down) $($script:up)") }); $k.Start()
    [Windows.Forms.Application]::Run($f) }
}
