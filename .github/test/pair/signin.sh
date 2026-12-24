# privacy mode and auto login on Windows (neodesk-client#386, #392)
# saved <key = value lines>: what the caller keeps for the Windows computer; without its system the app removes the entry
saved(){ d=$(ls -d /home/lab/.config/*eo[dD]esk* | head -1); mkdir -p "$d/peers"; printf "%s\n[info]\nplatform = 'Windows'\n" "$1" > "$d/peers/$WID.toml"; chown -R lab:lab "$d"; }
locked(){ [ "$(w locked)" = yes ]; }
if [ -z "$PARTS_SKIP_PRIVACY" ]; then
saved "privacy_mode = true"
rec "INFO $(w opt enable-privacy-mode Y), saved in $(ls -d /home/lab/.config/*eo[dD]esk* /home/lab/.config/*eo[dD]esk*/peers/* | tr '\n' ' ')"; rec "INFO privacy window before: $(w privacy)"
bgl "neodesk --connect $WID --password $P"; sleep 18; win_in "privacy mode"; state=$(w privacy); shot privacy-on; rec "INFO saved now: $(grep -hE '^(privacy_mode|lock_after)' /home/lab/.config/*eo[dD]esk*/peers/$WID.toml | tr '\n' ' ')"
case "$state" in shown*) rec "PASS privacy mode covers the Windows screen: $state";;  *) rec "FAIL privacy mode doesn't cover the screen: $state";; esac
n=$(x 'import -window root -crop 700x400+200+250 +repage txt:- 2>/dev/null | tail -n +2 | grep -oE "#[0-9A-F]{6}" | sort -u | wc -l'); [ "${n:-0}" -gt 20 ] && rec "PASS the caller still sees the desktop: $n colours" || rec "FAIL the caller sees no desktop: $n colours"
lend; for _ in $(seq 10); do sleep 2; case "$(w privacy)" in shown*) ;; *) break;; esac; done; state=$(w privacy)
case "$state" in shown*) rec "FAIL the privacy window stays after the session: $state";; *) rec "PASS the privacy window is gone after the session: $state";; esac
w opt enable-privacy-mode ''; saved ""
fi
# auto login goes only with Lock after session end, which leaves Windows locked
if [ "$LINUX_IS" = "$WINDOWS_IS" ]; then
 # keep <password>: the account's, and the one the caller saved
 keep(){ PW=$1; printf %s "$PW" > $T/pw.txt; case "$(w account-password 'C:\t\pw.txt')" in *"takes it: True"*) rec "PASS the Windows account has the password";; *) rec "FAIL the Windows account doesn't take the password";; esac; rm -f $T/pw.txt; saved "lock_after_session_end = true
[options]
os-password = '$PW'
auto-login = 'Y'"; }
 # unlock <what>: a session at the lock screen, with a picture each second at first
 unlock(){ bgl "neodesk --connect $WID --password $P"; for n in $(seq 12); do sleep 1; x 'import -window root /tmp/s.png'; cp /tmp/s.png "$O/auto-login-$2-$(printf %02d $n).png"; done
  for _ in $(seq 15); do locked || break; sleep 2; done; locked && rec "FAIL auto login unlocks Windows, $1: still locked" || rec "PASS auto login unlocks Windows, $1"; lend; for _ in $(seq 15); do locked && break; sleep 1; done; }
 R=$(head -c 12 /dev/urandom | base64 | tr -dc 'a-z0-9'); keep "Nd-$R-a1!"
 w lock-like-windows-11; w receiver-clear; before=$(cat $T/typed.txt 2>/dev/null)
 bgl "neodesk --connect $WID --password $P"; sleep 15; win_in "auto login, open desktop"; sleep 6
 eq "$(cat $T/typed.txt)" "$before" "auto login types nothing into an open desktop"; lend
 if [ "$LINUX_IS" = new ]; then grep -rqaF "Auto login skipped, the device is at an open desktop" /home/lab/.local/share/logs && rec "PASS the caller had a password to type and left it" || rec "FAIL the caller doesn't say that it left the password out"; fi
 for _ in $(seq 15); do locked && break; sleep 1; done; locked && rec "PASS Windows is locked when the session ends" || { rec "FAIL Windows isn't locked when the session ends"; w lock; sleep 5; }
 unlock "a password with signs" signs
 grep -rlaF "$PW" /home/lab/.local/share/logs 2>/dev/null | grep -q . && rec "FAIL the caller's log holds the password" || rec "PASS the caller's log doesn't hold the password"
 grep -rlaF "$PW" "/mnt/c/ProgramData/NeoDesk Desktop" 2>/dev/null | grep -q . && rec "FAIL a log on Windows holds the password" || rec "PASS no log on Windows holds the password"
 keep "ndlab${R}a1B"; unlock "a password of letters and digits" letters; saved ""
fi
