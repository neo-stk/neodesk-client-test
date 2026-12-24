# two and three tunnels of one window at the same time, one of them Remote Desktop with a sign-in (neodesk#1294)
# The computers' web pages say which one was reached: 8080 PAGE, 8081 OTHER
N=40; RU=ndrdp; RP="Rd-$(head -c 9 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')-a1!"; printf %s "$RP" > $T/rdp.txt; case "$(w rdp-on 'C:\t\rdp.txt' | tee -a $O/opts.txt)" in *"may sign in: True"*) rec "PASS Windows takes Remote Desktop from $RU";; *) rec "FAIL Windows takes no Remote Desktop from $RU";; esac; rm -f $T/rdp.txt
apt-get install -y -qq --no-install-recommends freerdp3-x11 iproute2 >/dev/null 2>&1; GW=$(ip route show default | grep -oE 'via [0-9.]+' | cut -d' ' -f2)
i=0; for m in PAGE OTHER; do mkdir -p /srv/web$i $T/web$i; echo $m > /srv/web$i/m.txt; echo $m > $T/web$i/m.txt; (cd /srv/web$i; setsid nohup python3 -m http.server $((8080+i)) --bind 127.0.0.1 >/dev/null 2>&1 &); w web $((8080+i)) "C:\\t\\web$i"; i=$((i+1)); done; cp $T/wl/burst.py /tmp/burst.py; sleep 2
eq "$(curl -s http://127.0.0.1:8081/m.txt) $(w fetch 8081)" "OTHER OTHER" "both computers have their web pages"
# verdict <what> <caller is> <line>: every page is the right one; 1.6.1 as the caller has the fault and is only noted
verdict(){ if [ "$2" = new ]; then case "$3" in "$N right, 0 wrong, 0 failed"*) rec "PASS $1: $3";; *) rec "FAIL $1: $3";; esac; else rec "INFO $1, 1.6.1 as the caller: $3"; fi; }
signedin(){ w rdp-sessions $RU; }
two='[18080, "", 8080], [18081, "", 8081]'; pages="18080=PAGE 18081=OTHER"
# The computer's password changes while a tunnel is open and a program keeps connecting: the caller asks for the new one,
# and the connection then goes through. changed <what> <get> <answer> <set>: commands that take a port, a password, a password
P2="${P}2"
changed(){ (rm -f /tmp/first; $2 18080 >/tmp/first 2>/dev/null) & sleep 7; $3 $P; for _ in $(seq 20); do [ -s /tmp/first ] && break; sleep 1; done
 eq "$(cat /tmp/first)" PAGE "$1: a tunnel opens with the password the caller typed"; shot "tunnels-first-${1// /-}"; $4 $P2 >/dev/null; sleep 4
 for _ in 1 2 3 4 5 6; do $2 18080 3 >/dev/null 2>&1; done; (rm -f /tmp/second; $2 18080 >/tmp/second 2>/dev/null) & sleep 7; shot "tunnels-changed-${1// /-}"
 [ -s /tmp/second ] && rec "FAIL $1: the old password still opens the tunnel: $(cat /tmp/second)" || rec "PASS $1: the old password opens nothing"
 $3 $P2; for _ in $(seq 20); do [ -s /tmp/second ] && break; sleep 1; done; eq "$(cat /tmp/second)" PAGE "$1: after the change the caller is asked and the new password works"; shot "tunnels-answered-${1// /-}"
 eq "$($2 18081 30)" OTHER "$1: the next connection needs no question"
 $5 $P2; eq "$($2 18080 30)" PAGE "$1: a new window with the new password opens the tunnel"; $4 $P >/dev/null; sleep 3; }
lfresh(){ lend; bgl "neodesk --port-forward $WID --password $1"; sleep 10; }; wfresh(){ wend; wbg start2 port-forward $LID $1; sleep 12; }
lget_(){ curl -s -m ${2:-60} http://127.0.0.1:$1/m.txt; }; lanswer(){ x "w=\$(xdotool search --onlyvisible --name $WID | tail -1); xdotool windowactivate \$w; sleep .5; xdotool type --delay 120 $1; sleep .5; xdotool key Return"; }; lset(){ nd --password $1; }
wget2(){ (cd $T; timeout 70 curl.exe -s -m ${2:-60} http://127.0.0.1:$1/m.txt </dev/null | tr -d '\r'); }; wanswer(){ local t o; t=$(w field $LID | tail -1); ui -Action dump -Title "$t" > $O/dump-password.txt
 # The field by its role (42: text) and name, else whatever is called so; click and typing in one go
 o=$(ui -Action type -Title "$t" -Name '*assword*' -Role 42 -Text "$1"); case "$o" in *TYPED*) ;; *) o="$o, then $(ui -Action type -Title "$t" -Name 'Enter your password*' -Text "$1")";; esac
 rec "INFO $(echo "$o" | tr '\t\n' '  ' | cut -c1-200)"; sleep 1; w shot 'C:\t\out\tunnels-typed-windows.png'; rec "INFO $(ui -Action click -Title "$t" -Name OK | tr '\t\n' '  ' | cut -c1-120)"; }; wset(){ w nd password $1; }
w receiver-end
# Linux calls, Windows is the computer
ltun(){ lend; d=$(ls -d /home/lab/.config/*eo[dD]esk* | head -1); mkdir -p "$d/peers"; printf "port_forwards = [$1]\n[info]\nplatform = 'Windows'\n" > "$d/peers/$WID.toml"; chown -R lab:lab "$d"
 bgl "neodesk --port-forward $WID --password $P"; for _ in $(seq 25); do [ "$(ss -ltn | grep -cE '127.0.0.1:(1808[01]|13389) ')" = $2 ] && break; sleep 1; done; sleep 2; [ "$(ss -ltn | grep -cE '127.0.0.1:(1808[01]|13389) ')" = $2 ] && rec "PASS Linux to Windows: $2 tunnels are open" || rec "FAIL Linux to Windows: not $2 tunnels"; }
ltun "$two" 2; if [ -z "$ONLY_PASSWORD" ]; then
verdict "Linux to Windows, two tunnels at once" $LINUX_IS "$(timeout 150 python3 /tmp/burst.py $N 20 $pages)"; shot tunnels-lw-two
fi
lend; bgl "neodesk --port-forward $WID"; sleep 10; if [ "$LINUX_IS" = new ]; then changed "Linux to Windows" lget_ lanswer wset lfresh; fi
if [ -z "$ONLY_PASSWORD" ]; then
ltun "$two, [13389, \"\", 3389]" 3
(xl "setsid nohup xfreerdp3 /v:127.0.0.1:13389 /u:$RU '/p:$RP' /cert:ignore /size:900x600 >/tmp/rdp.log 2>&1 &"); sleep 1
verdict "Linux to Windows, three at once while Remote Desktop signs in" $LINUX_IS "$(timeout 150 python3 /tmp/burst.py $N 20 $pages)"
for _ in $(seq 15); do s=$(signedin); case "$s" in Active*) break;; esac; sleep 2; done; sleep 4; shot tunnels-lw-rdp
if [ "$LINUX_IS" = new ]; then case "$s" in Active*) rec "PASS Linux to Windows: Remote Desktop through the tunnel is signed in: $s";; *) rec "FAIL Linux to Windows: no Remote Desktop session: $s, $(tail -3 /tmp/rdp.log | tr '\n' ' ' | cut -c1-300)";; esac
 verdict "Linux to Windows, beside the open Remote Desktop" new "$(timeout 150 python3 /tmp/burst.py $N 20 $pages)"; case "$(signedin)" in Active*) rec "PASS Linux to Windows: Remote Desktop is still there";; *) rec "FAIL Linux to Windows: Remote Desktop is gone: $(signedin)";; esac; fi
pkill xfreerdp3; w rdp-end $RU; lend
fi
# Windows calls, Linux is the computer; its Remote Desktop tunnel leads on to Windows
# WSL passes ports that listen on Linux on to Windows, so nothing of the Linux caller may be left
lend; for _ in $(seq 10); do ss -ltn | grep -qE '127.0.0.1:(1808[01]|13389) ' || break; sleep 1; done; ss -ltn | grep -qE '127.0.0.1:(1808[01]|13389) ' && rec 'FAIL a tunnel of the Linux caller is still open'
wtun(){ wend; printf "port_forwards = [$1]\n[info]\nplatform = 'Linux'\n" > $T/pf.toml; w peer $LID 'C:\t\pf.toml'; wbg start2 port-forward $LID $P; n=0; for _ in $(seq 25); do n=$(w ports); [ "$n" = $2 ] && break; sleep 1; done; sleep 2; [ "$n" = $2 ] && rec "PASS Windows to Linux: $2 tunnels are open" || rec "FAIL Windows to Linux: $n tunnels, not $2"; }
wburst(){ timeout 160 powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'C:\t\wl\w.ps1' burst $N 20 18080=PAGE 18081=OTHER </dev/null 2>&1 | tr -d '\r' | tail -1; }
cd $T; wtun "$two" 2; [ -n "$ONLY_PASSWORD" ] || verdict "Windows to Linux, two tunnels at once" $WINDOWS_IS "$(wburst)"
wend; wbg start2 port-forward $LID; sleep 12; if [ "$WINDOWS_IS" = new ]; then changed "Windows to Linux" wget2 wanswer lset wfresh; fi
if [ -z "$ONLY_PASSWORD" ]; then
wtun "$two, [13389, \"$GW\", 3389]" 3; printf %s "$RP" > $T/rdp.txt; w mstsc 13389 $RU 'C:\t\rdp.txt'; rm -f $T/rdp.txt
verdict "Windows to Linux, three at once while Remote Desktop signs in" $WINDOWS_IS "$(wburst)"
for _ in $(seq 15); do s=$(signedin); case "$s" in Active*) break;; esac; sleep 2; done; sleep 4; shot tunnels-wl-rdp
if [ "$WINDOWS_IS" = new ]; then case "$s" in Active*) rec "PASS Windows to Linux: Remote Desktop through the tunnel is signed in: $s";; *) rec "FAIL Windows to Linux: no Remote Desktop session: $s";; esac
 verdict "Windows to Linux, beside the open Remote Desktop" new "$(wburst)"; case "$(signedin)" in Active*) rec "PASS Windows to Linux: Remote Desktop is still there";; *) rec "FAIL Windows to Linux: Remote Desktop is gone: $(signedin)";; esac; fi
fi
w rdp-end $RU; wend; pkill -f 'http.server 808'; w web-end; cd /
