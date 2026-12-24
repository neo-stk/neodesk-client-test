# privacy mode and auto login on Windows (neodesk-client#386, #392)
# saved <key = value lines>: what the caller keeps for the Windows computer; without its system the app removes the entry
saved(){ d=$(ls -d /home/lab/.config/*eo[dD]esk* | head -1); mkdir -p "$d/peers"; printf "%s\n[info]\nplatform = 'Windows'\n" "$1" > "$d/peers/$WID.toml"; chown -R lab:lab "$d"; }
locked(){ [ "$(w locked)" = yes ]; }
saved "privacy_mode = true"
rec "INFO $(w opt enable-privacy-mode Y), saved in $(ls -d /home/lab/.config/*eo[dD]esk* /home/lab/.config/*eo[dD]esk*/peers/* | tr '\n' ' ')"; rec "INFO privacy window before: $(w privacy)"
bgl "neodesk --connect $WID --password $P"; sleep 18; win_in "privacy mode"; state=$(w privacy); shot privacy-on; rec "INFO saved now: $(grep -hE '^(privacy_mode|lock_after)' /home/lab/.config/*eo[dD]esk*/peers/$WID.toml | tr '\n' ' ')"
case "$state" in shown*) rec "PASS privacy mode covers the Windows screen: $state";;  *) rec "FAIL privacy mode doesn't cover the screen: $state";; esac
n=$(x 'import -window root -crop 700x400+200+250 +repage txt:- 2>/dev/null | tail -n +2 | grep -oE "#[0-9A-F]{6}" | sort -u | wc -l'); [ "${n:-0}" -gt 20 ] && rec "PASS the caller still sees the desktop: $n colours" || rec "FAIL the caller sees no desktop: $n colours"
lend; for _ in $(seq 10); do sleep 2; case "$(w privacy)" in shown*) ;; *) break;; esac; done; state=$(w privacy)
case "$state" in shown*) rec "FAIL the privacy window stays after the session: $state";; *) rec "PASS the privacy window is gone after the session: $state";; esac
w opt enable-privacy-mode ''; saved ""
# auto login goes only with Lock after session end, which leaves Windows locked
if [ "$LINUX_IS" = new ] && [ "$WINDOWS_IS" = new ]; then
 PW="Nd-$(head -c 9 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')-a1!"; printf %s "$PW" > $T/pw.txt; w account-password 'C:\t\pw.txt'; rm -f $T/pw.txt
 saved "lock_after_session_end = true
[options]
os-password = '$PW'
auto-login = 'Y'"
 w lock-like-windows-11; w receiver-clear; before=$(cat $T/typed.txt 2>/dev/null)
 bgl "neodesk --connect $WID --password $P"; sleep 15; win_in "auto login, open desktop"; sleep 6
 eq "$(cat $T/typed.txt)" "$before" "auto login types nothing into an open desktop"; lend
 grep -rqaF "Auto login skipped, the device is at an open desktop" /home/lab/.local/share/logs && rec "PASS the caller had a password to type and left it" || rec "FAIL the caller doesn't say that it left the password out"
 for _ in $(seq 15); do locked && break; sleep 1; done; locked && rec "PASS Windows is locked when the session ends" || { rec "FAIL Windows isn't locked when the session ends"; w lock; sleep 5; }
 bgl "neodesk --connect $WID --password $P"; for _ in $(seq 25); do sleep 2; locked || break; done; shot auto-login
 locked && rec "FAIL auto login: Windows is still locked" || rec "PASS auto login unlocks Windows"; lend
 grep -rlaF "$PW" /home/lab/.local/share/logs 2>/dev/null | grep -q . && rec "FAIL the caller's log holds the password" || rec "PASS the caller's log doesn't hold the password"
 grep -rlaF "$PW" "/mnt/c/ProgramData/NeoDesk Desktop" 2>/dev/null | grep -q . && rec "FAIL a log on Windows holds the password" || rec "PASS no log on Windows holds the password"
 saved ""
fi
