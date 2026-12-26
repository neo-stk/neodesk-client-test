# from Linux to Windows
bgl "neodesk --connect $WID --password $P"; sleep 14; shot lw-session
win_in "Linux to Windows"
clips "Linux to Windows"
shot lw-clips; more 227; sleep 3; shot lw-shot; x "w=\$(xdotool search --onlyvisible --name 'Remote control' | tail -1); eval \$(xdotool getwindowgeometry --shell \$w); xdotool mousemove 658 \$((Y+439)); sleep .2; xdotool click 1"; sleep 2; rec "INFO screenshot $(xl 'timeout 5 xclip -o -selection clipboard -t image/png | identify -format "%wx%h %k" -')"
more 299 hover; sleep 1.5; shot lw-display; lend
for k in --file-transfer --terminal --view-camera; do bgl "neodesk $k $WID --password $P"; sleep 9; shot lw$k; win_in "Linux to Windows $k"; none "Linux to Windows $k"; lend; done
# from Windows to Linux
w start "connect $LID --password $P"; sleep 14; shot wl-session; lin_in "Windows to Linux"; clips "Windows to Linux"; shot wl-clips; wend
for k in --file-transfer --terminal --view-camera; do w start "${k#--} $LID --password $P"; sleep 9; shot wl$k; lin_in "Windows to Linux $k"; none "Windows to Linux $k"; wend; done
# a download on Windows
rm -rf "/home/lab/!dl"; files "/home/lab/!dl"; chown -R lab:lab "/home/lab/!dl"; w start "file-transfer $LID --password $P"; sleep 10; t="$LID@$(hostname) - File transfer - NeoDesk Desktop"
powershell.exe -NoProfile -Command "Get-Process neodesk | ForEach-Object MainWindowTitle" </dev/null 2>/dev/null | tr -d '\r' > $O/titles.txt; t=$(grep -m1 "File transfer" $O/titles.txt); ui -Action dump -Title "$t" > $O/dump-files.txt
ui -Action click -Title "$t" -Name '*!dl*' | tee -a $O/ui.txt; sleep 1; ui -Action click -Title "$t" -Name '*Receive*' | tee -a $O/ui.txt; sleep 8; shot wdl
eq "$(wtree 'C:\Users\runneradmin\!dl')" "$(ltree '/home/lab/!dl' | { [ "$LINUX_IS$WINDOWS_IS" = newnew ] && cat || grep -v '/\.'; })" "download on Windows from Linux"; wend
# finding computers on the network, both ways
bgl 'neodesk'; sleep 8; mainat 675 313; sleep 6; shot lan-linux; grep -q "id = '$WID'" /home/lab/.config/*eo[dD]esk*/*lan_peers.toml && rec "PASS the Linux computer finds the Windows one" || rec "FAIL the Linux computer doesn't find the Windows one"; pkill -xf neodesk
