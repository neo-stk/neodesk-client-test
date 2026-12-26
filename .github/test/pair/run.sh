#!/bin/bash
# the Linux computer calls the Windows one and the other way round
. /mnt/c/t/wl/lib.sh; K=$(cat $T/key)
runs(){ # start or end: both computers run what the job installed
 for c in "Windows $(w nd version)|$(cat $T/want-windows)" "Linux $(nd --version)|$(cat $T/want-linux)"; do [[ "${c%%|*}" == "${c%% *} "${c##*|} ]] && rec "PASS $1: ${c%%|*}" || { rec "FAIL $1: ${c%%|*}, not ${c##*|}"; [ "$1" = end ] || exit 1; }; done; }
lend(){ pkill -f -- '[n]eodesk --(connect|file-transfer|terminal|view-camera|port-forward)'; pkill -f -- '[n]eodesk.* --cm'; sleep 1.5; }
[ "$PARTS" = service ] && { . $T/wl/service.sh; rec "PASS end: the service part ran through"; exit; }
runs start
bgl 'neodesk --server >/tmp/server.log 2>&1'; for _ in $(seq 30); do [[ "$(nd --get-id)" =~ ^[0-9]{6,}$ ]] && break; sleep 1; done
for o in "custom-rendezvous-server $IP" "relay-server $IP" "key $K" "api-server http://$IP:21114" "allow-auto-update N"; do nd --option $o; w opt $o | tee -a $O/opts.txt; echo "linux ${o%% *}=$(nd --option ${o%% *})" >> $O/opts.txt; done
nd --password $P; w nd password $P >/dev/null; sleep 6; LID=$(nd --get-id) WID=$(w nd get-id); rec "INFO Linux $LID, Windows $WID"; w procs | tee $O/procs.txt
for n in "$LID" "$WID"; do for _ in $(seq 30); do grep -q "PK registered for $n" $O/server.log && break; sleep 1; done; grep -q "PK registered for $n" $O/server.log && rec "PASS $n is registered" || { rec "FAIL $n isn't registered"; tail -30 /tmp/server.log | cut -c1-300 >> $O/results.txt; cp -r /home/lab/.local/share/logs $O/linux-logs; exit 1; }; done
[[ $LID =~ ^[0-9]{6,}$ && $WID =~ ^[0-9]{6,}$ ]] || { rec 'FAIL no IDs'; exit 1; }
rm -f $T/typed.txt; wbg receiver; sleep 4
clips(){ # $1 what
 lput "text Linux äöü € $1"; sleep 2.5; eq "$(wget_)" "text Linux äöü € $1" "$1: text from Linux to Windows"
 wput "text Windows äöü € $1"; sleep 2.5; eq "$(lget)" "text Windows äöü € $1" "$1: text from Windows to Linux"
 convert -size 310x2$((RANDOM%90+10)) plasma: -depth 8 PNG24:/tmp/l.png; chmod 644 /tmp/l.png; bgl 'xclip -selection clipboard -t image/png -i /tmp/l.png'; sleep 3; rm -f $T/wi.png; w clip-getimg 'C:\t\wi.png'; eq "$(pic $T/wi.png)" "$(pic /tmp/l.png)" "$1: picture from Linux to Windows"
 convert -size 330x2$((RANDOM%90+10)) plasma: -depth 8 PNG24:$T/w.png; w clip-setimg 'C:\t\w.png'; sleep 3; xl 'timeout 5 xclip -o -selection clipboard -t image/png >/tmp/li.png'; cp /tmp/li.png "$O/pic-${1// /-}-linux.png"; cp $T/w.png "$O/pic-${1// /-}-windows.png"; if [ "$WINDOWS_IS" = new ]; then eq "$(pic /tmp/li.png)" "$(pic $T/w.png)" "$1: picture from Windows to Linux"; else rec "INFO $1: 1.6.1 shifts a picture from Windows by three pixels (neo-stk/neodesk#1281)"; fi
 rm -rf /home/lab/cp $T/pasted; files "/home/lab/cp/Ordner ü"; rm "/home/lab/cp/Ordner ü/  führend.txt"; head -c 2500000 /dev/urandom >"/home/lab/cp/groß ä.bin"; chown -R lab:lab /home/lab/cp
 printf 'file:///home/lab/cp/gro%%C3%%9F%%20%%C3%%A4.bin\r\nfile:///home/lab/cp/Ordner%%20%%C3%%BC\r\n' >/tmp/uris; chmod 644 /tmp/uris; bgl 'xclip -selection clipboard -t text/uri-list -i /tmp/uris'; sleep 4
 rec "INFO $1: formats on Windows $(w clip-formats)"; shot "paste-${1// /-}-before"; rec "INFO $1: $(w paste 'C:\t\pasted' "C:\\t\\out\\paste-${1// /-}.png")"; eq "$(wtree 'C:\t\pasted')" "$(ltree /home/lab/cp)" "$1: copied files from Linux to Windows, pasted by Explorer"
 rm -rf $T/cpw /home/lab/pasted; files "$T/cpw/Ordner ü"; head -c 2500000 /dev/urandom >"$T/cpw/groß ä.bin"; w clip-setfiles 'C:\t\cpw'; sleep 4
 xl 'mkdir -p ~/pasted; for u in $(timeout 4 xclip -o -selection clipboard -t text/uri-list | tr -d "\r"); do p=$(python3 -c "import sys,urllib.parse as u;print(u.unquote(sys.argv[1][7:]))" $u); timeout 40 cp -r "$p" ~/pasted/; done'; eq "$(ltree /home/lab/pasted)" "$(ltree $T/cpw)" "$1: copied files from Windows to Linux"; }
# a session of this kind is on: the server's log counts them
linwin(){ x 'for w in $(xdotool search --onlyvisible --name .); do xdotool getwindowname $w; done' 2>/dev/null | sort -u | tr '\n' ';'; }
none(){ # $1 what: neither side takes the other's clipboard
 lput "Linux $1"; wput "Windows $1"; sleep .5; lput "Linux neu $1"; sleep 2; eq "$(wget_)" "Windows $1" "$1: nothing from Linux to Windows"; wput "Windows neu $1"; sleep 2; eq "$(lget)" "Linux neu $1" "$1: nothing from Windows to Linux"; }
wend(){ w kill '(connect|file-transfer|terminal|view-camera|port-forward)'; sleep 3; pkill -f -- '[n]eodesk.* --cm'; sleep 1; }
for part in ${PARTS:-sessions chat displays files signin}; do . $T/wl/$part.sh; done; runs end
shot end; cp -r /home/lab/.local/share/logs $O/linux-logs 2>/dev/null; cp -r "/mnt/c/ProgramData/NeoDesk Desktop" $O/windows-logs 2>/dev/null; true
