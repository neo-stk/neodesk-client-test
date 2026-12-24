# two and three tunnels of one window at the same time, one of them Remote Desktop with a sign-in (neodesk#1294)
# The computers' web pages say which one was reached: 8080 PAGE, 8081 OTHER
N=40; RU=ndrdp; RP="Rd-$(head -c 9 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')-a1!"; printf %s "$RP" > $T/rdp.txt; w rdp-on 'C:\t\rdp.txt' | tee -a $O/opts.txt; rm -f $T/rdp.txt
apt-get install -y -qq --no-install-recommends freerdp3-x11 iproute2 >/dev/null 2>&1; GW=$(ip route show default | grep -oE 'via [0-9.]+' | cut -d' ' -f2)
i=0; for m in PAGE OTHER; do mkdir -p /srv/web$i $T/web$i; echo $m > /srv/web$i/m.txt; echo $m > $T/web$i/m.txt; (cd /srv/web$i; setsid nohup python3 -m http.server $((8080+i)) --bind 127.0.0.1 >/dev/null 2>&1 &); w web $((8080+i)) "C:\\t\\web$i"; i=$((i+1)); done; cp $T/wl/burst.py /tmp/burst.py; sleep 2
eq "$(curl -s http://127.0.0.1:8081/m.txt) $(w fetch 8081)" "OTHER OTHER" "both computers have their web pages"
# verdict <what> <caller is> <line>: every page is the right one; 1.6.1 as the caller has the fault and is only noted
verdict(){ if [ "$2" = new ]; then case "$3" in "$N right, 0 wrong, 0 failed"*) rec "PASS $1: $3";; *) rec "FAIL $1: $3";; esac; else rec "INFO $1, 1.6.1 as the caller: $3"; fi; }
signedin(){ w rdp-sessions $RU; }
two='[18080, "", 8080], [18081, "", 8081]'; pages="18080=PAGE 18081=OTHER"
# Linux calls, Windows is the computer
ltun(){ lend; d=$(ls -d /home/lab/.config/*eo[dD]esk* | head -1); mkdir -p "$d/peers"; printf "port_forwards = [$1]\n[info]\nplatform = 'Windows'\n" > "$d/peers/$WID.toml"; chown -R lab:lab "$d"
 bgl "neodesk --port-forward $WID --password $P"; for _ in $(seq 25); do [ "$(ss -ltn | grep -cE '127.0.0.1:(1808[01]|13389) ')" = $2 ] && break; sleep 1; done; sleep 2; [ "$(ss -ltn | grep -cE '127.0.0.1:(1808[01]|13389) ')" = $2 ] && rec "PASS Linux to Windows: $2 tunnels are open" || rec "FAIL Linux to Windows: not $2 tunnels"; }
ltun "$two" 2; verdict "Linux to Windows, two tunnels at once" $LINUX_IS "$(timeout 150 python3 /tmp/burst.py $N 20 $pages)"; shot tunnels-lw-two
ltun "$two, [13389, \"\", 3389]" 3
(xl "setsid nohup xfreerdp3 /v:127.0.0.1:13389 /u:$RU '/p:$RP' /cert:ignore /size:900x600 >/tmp/rdp.log 2>&1 &"); sleep 1
verdict "Linux to Windows, three at once while Remote Desktop signs in" $LINUX_IS "$(timeout 150 python3 /tmp/burst.py $N 20 $pages)"
for _ in $(seq 15); do s=$(signedin); case "$s" in Active*) break;; esac; sleep 2; done; sleep 4; shot tunnels-lw-rdp
if [ "$LINUX_IS" = new ]; then case "$s" in Active*) rec "PASS Linux to Windows: Remote Desktop through the tunnel is signed in: $s";; *) rec "FAIL Linux to Windows: no Remote Desktop session: $s, $(tail -3 /tmp/rdp.log | tr '\n' ' ' | cut -c1-300)";; esac
 verdict "Linux to Windows, beside the open Remote Desktop" new "$(timeout 150 python3 /tmp/burst.py $N 20 $pages)"; case "$(signedin)" in Active*) rec "PASS Linux to Windows: Remote Desktop is still there";; *) rec "FAIL Linux to Windows: Remote Desktop is gone: $(signedin)";; esac; fi
pkill xfreerdp3; w rdp-end $RU; lend
# Windows calls, Linux is the computer; its Remote Desktop tunnel leads on to Windows
wtun(){ wend; printf "port_forwards = [$1]\n[info]\nplatform = 'Linux'\n" > $T/pf.toml; w peer $LID 'C:\t\pf.toml'; wbg start2 port-forward $LID $P; n=0; for _ in $(seq 25); do n=$(w ports); [ "$n" = $2 ] && break; sleep 1; done; sleep 2; [ "$n" = $2 ] && rec "PASS Windows to Linux: $2 tunnels are open" || rec "FAIL Windows to Linux: $n tunnels, not $2"; }
wburst(){ timeout 160 powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'C:\t\wl\w.ps1' burst $N 20 18080=PAGE 18081=OTHER </dev/null 2>&1 | tr -d '\r' | tail -1; }
cd $T; wtun "$two" 2; verdict "Windows to Linux, two tunnels at once" $WINDOWS_IS "$(wburst)"; shot tunnels-wl-two
wtun "$two, [13389, \"$GW\", 3389]" 3; printf %s "$RP" > $T/rdp.txt; w mstsc 13389 $RU 'C:\t\rdp.txt'; rm -f $T/rdp.txt
verdict "Windows to Linux, three at once while Remote Desktop signs in" $WINDOWS_IS "$(wburst)"
for _ in $(seq 15); do s=$(signedin); case "$s" in Active*) break;; esac; sleep 2; done; sleep 4; shot tunnels-wl-rdp
if [ "$WINDOWS_IS" = new ]; then case "$s" in Active*) rec "PASS Windows to Linux: Remote Desktop through the tunnel is signed in: $s";; *) rec "FAIL Windows to Linux: no Remote Desktop session: $s";; esac
 verdict "Windows to Linux, beside the open Remote Desktop" new "$(wburst)"; case "$(signedin)" in Active*) rec "PASS Windows to Linux: Remote Desktop is still there";; *) rec "FAIL Windows to Linux: Remote Desktop is gone: $(signedin)";; esac; fi
w rdp-end $RU; wend; pkill -f 'http.server 808'; w web-end; cd /
