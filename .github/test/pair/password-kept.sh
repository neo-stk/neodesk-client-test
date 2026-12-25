#!/bin/bash
# The permanent password still lets its owner in after an update nobody sits
# in front of. The Linux computer signs in on the Windows one: with the
# password it reaches a web page there through a tunnel, which nothing else
# opens. KIND:
#   exe, msi     installed; the app then updates itself to the new version
#   exe-2fa      the same with 2FA on
#   exe-removed  the same, but the password is taken out of the service's
#                config before the update: the last sign-in has to fail
#   portable     not installed, the password set in its window; then the new
#                version installs itself for the same account
. /mnt/c/t/wl/lib.sh; K=$(cat $T/key) P="Nd$P" OLD=$(cat $T/want-old) NEW=$(cat $T/want-new); NEW=${NEW%%-*}
k(){ (cd $T; timeout ${S:-150} powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'C:\t\wl\kept.ps1' "$@" </dev/null 2>&1 | tr -d '\r'); }
lend(){ pkill -f -- '[n]eodesk --(connect|port-forward)'; sleep 1.5; }
stop(){ rec "FAIL $1"; shot stopped; tail -40 $O/server.log > $O/server-end.txt; exit; }
PAGE="page $(head -c 6 /dev/urandom | od -An -tx1 | tr -d ' \n')"; mkdir -p $T/web0; echo "$PAGE" > $T/web0/m.txt; w web 8080 'C:\t\web0'
# got <name> <password> [code]: what the page says through a tunnel opened with it
got(){ lend; local d; d=$(ls -d /home/lab/.config/*eo[dD]esk* | head -1); rm -rf "$d/peers"; mkdir -p "$d/peers"; printf 'port_forwards = [[18080, "", 8080]]\n[info]\nplatform = "Windows"\n' > "$d/peers/$WID.toml"; chown -R lab:lab "$d"
 bgl "neodesk --port-forward $WID --password $2"; for _ in $(seq 25); do ss -ltn | grep -q '127.0.0.1:18080 ' && break; sleep 1; done
 ss -ltn | grep -q '127.0.0.1:18080 ' || { echo "the caller has no tunnel"; return; }
 rm -f /tmp/got; (curl -s -m 60 http://127.0.0.1:18080/m.txt > /tmp/got 2>/dev/null) &
 if [ -n "$3" ]; then sleep 10; shot "$1-asked" >/dev/null; x "w=\$(xdotool search --onlyvisible --name $WID | tail -1); xdotool windowactivate \$w; sleep .5; xdotool type --delay 120 $3; sleep .5; xdotool key Return" >/dev/null; fi
 for _ in $(seq 25); do [ -s /tmp/got ] && break; sleep 1; done; shot "$1" >/dev/null; lend; cat /tmp/got; }
code(){ [ "$KIND" = exe-2fa ] && python3 $T/wl/totp.py code $T/2fa-secret.txt; }
# in <when>: the password opens a session; a computer that just started gets a few tries
in_(){ local g; for i in 1 2 3 4; do g=$(got "$1-password-$i" "$P" "$(code)"); [ "$g" = "$PAGE" ] && break; sleep 12; done; eq "$g" "$PAGE" "$1 the update: the password opens a session"; }
out(){ eq "$(got "$1-wrong" "${P}x" "$(code)")" "" "$1 the update: another password opens nothing"; [ "$KIND" != exe-2fa ] || eq "$(got "$1-no-code" "$P")" "" "$1 the update: the password without the code opens nothing"; }

bgl 'neodesk --server >/tmp/server.log 2>&1'; for _ in $(seq 30); do [[ "$(nd --get-id)" =~ ^[0-9]{6,}$ ]] && break; sleep 1; done
for o in "custom-rendezvous-server $IP" "relay-server $IP" "key $K" "api-server http://$IP:21114" "allow-auto-update N"; do nd --option $o; [ "$KIND" = portable ] || w opt $o >> $O/opts.txt; done; sleep 6; LID=$(nd --get-id)
seen(){ grep -oE 'PK registered for [0-9]+' $O/server.log | grep -oE '[0-9]+$' | grep -vx "$LID" | tail -1; }
if [ "$KIND" = portable ]; then rec "INFO $(k portable-start 'C:\t\old' "$IP" "$K")"; k portable-password "$P" | tee -a $O/window.txt
else [ "$KIND" != exe-2fa ] || rec "INFO 2FA is on, service $(k 2fa 'C:\t\2fa.txt')"; rec "INFO the password is set: $(k set "$P")"; fi
for _ in $(seq 40); do WID=$(seen); [ -n "$WID" ] && break; sleep 2; done; [ -n "$WID" ] || stop "the Windows computer isn't registered"
sleep 5; rec "INFO Linux $LID, Windows $WID; the service holds: $(k held); the person's profile holds: $(k mine)"
[ "$KIND" = portable ] && eq "$(k version)" none "before the update: nothing is installed" || eq "$(k version | grep -oE '^[0-9]+\.[0-9]+\.[0-9]+')" "$OLD" "before the update: the old version is installed"
out before; in_ before; grep -q '^FAIL' $O/results.txt && stop "the old version doesn't let the caller in, so an update proves nothing"

if [ "$KIND" = portable ]; then case "$(k mine)" in *password*) rec "PASS before the update: the password is in the person's profile";; *) rec "FAIL before the update: the person's profile has no password";; esac
 rec "INFO installed: $(S=400 k install 'C:\t\new')"
else eq "$(k mine)" nothing "before the update: the person's profile has none of it, only the service"
 [ "$KIND" != exe-removed ] || { rec "INFO the password is taken out: $(k forget)"; eq "$(k held)" nothing "the service has no password any more"; }
 rec "INFO updated: $(S=800 k update)"; fi
k procs > $O/procs-after.txt; rec "INFO after the update the service holds: $(k held); the person's profile holds: $(k mine)"
eq "$(k version | grep -oE '^[0-9]+\.[0-9]+\.[0-9]+')" "$NEW" "after the update: the new version is installed"; eq "$(k service)" Running "after the update: its service runs"
[ "$KIND" = exe-removed ] || case "$(k held)" in *password*) rec "PASS after the update: the service holds the password before anybody connects";; *) rec "FAIL after the update: the service holds no password";; esac
k log 'import config|that a profile of an older version held|Left the password' | tail -20 | tee $O/taken-over.txt | sed 's/^/INFO log: /' >> $O/results.txt
if [ "$KIND" = portable ]; then grep -q 'import config: Imported { config: true' $O/taken-over.txt && rec "PASS after the update: the service took the settings over at its first start" || rec "FAIL after the update: the service's log has no settings taken over"; fi
grep -q 'Took the permanent password' $O/taken-over.txt && rec "FAIL after the update: the password came from a window of the person, not from the service"
in_ after
if [ "$KIND" = exe-removed ]; then rec "INFO the password is set again: $(k set "$P")"; sleep 4; eq "$(got set-again "$P")" "$PAGE" "with the password set again it opens a session"; else out after; fi
eq "$(seen)" "$WID" "the computer keeps its ID"; k procs > $O/procs-end.txt; rec "INFO windows of the app at the end: [$(k windows)]"; eq "$(k version | grep -oE '^[0-9]+\.[0-9]+\.[0-9]+')" "$NEW" "at the end: still the new version"
cp /tmp/server.log $O/linux-server.log; cp -r "/mnt/c/ProgramData/NeoDesk Desktop/log" $O/windows-logs; rec "PASS end: the case ran through"
