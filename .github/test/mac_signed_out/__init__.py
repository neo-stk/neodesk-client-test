"""Terminal and files on a managed Mac while nobody is signed in
(console_e2e.py, part mac-signed-out; neo-stk/neodesk#1283).

E2E_MODE=look   somebody is signed in and stays so: what macOS says and does
                in the places the feature stands on, with small programs that
                make the same calls as the app. No server, no app.
E2E_MODE=round  the whole of it: a server, the Companion with its service, an
                organization that switched it on. Then the runner's account is
                signed out, a terminal and the files are opened from the
                console, and somebody signs in again: another account, or with
                E2E_WHO=same the one the sessions ran as. E2E_WHO=shell-role
                is a shorter one: an account with the shell permission alone
                and the files.

Signing out ends GitHub's runner, so the job starts this as a daemon
(mac_as_daemon.py), which goes on.

The log names what was looked at. What came out goes, with every other file of
the run, into results.sealed, which only the holder of the key below reads:
seal.py opens it.
"""

import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from browser_terminal import Terminal

from . import seal

HERE = Path(__file__).resolve().parent
SHARED = Path("/Users/Shared/nd-e2e")
OPS, PERSON = "ndops", "ndperson"
# Shut out in every way, and nothing else
GONE = "ndgone"
TCC = "/Library/Application Support/com.apple.TCC/TCC.db"
NOTES = "/private/var/run/neodesk-signed-out"
# The app at the login window, which is root's. Only root sees its arguments
AT_WINDOW = "pgrep -u 0 -f 'Companion --server' | head -1"
FOUND = []


def said(e, name, ok=None, detail=""):
    """One result. The log gets its name alone."""
    FOUND.append({"at": round(time.time(), 1), "name": name, "ok": ok, "detail": detail if isinstance(detail, (dict, list)) else str(detail)[:6000]})
    e.info(f"looked at: {name}")
    seal.write(e.OUT, FOUND)
    return bool(ok)


def sh(script, timeout=60, root=False):
    """exit code and all the output of a shell script."""
    try:
        p = subprocess.run([*(["sudo"] if root else []), "/bin/sh", "-c", script], capture_output=True, text=True, errors="replace", timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except subprocess.TimeoutExpired as err:
        return -1, f"no end after {timeout} s: {err.stdout!r}"


def build(e):
    """The probes, where every account can start them."""
    sh(f"mkdir -p {SHARED}/out && chmod 755 {SHARED} && chmod 1777 {SHARED}/out", root=True)
    sh(f"chown -R $(id -u) {SHARED}", root=False)
    sh(f"chown {os.getuid()} {SHARED}", root=True)
    good = True
    for name, line in {
        "probe": f"clang -O1 -Wno-deprecated-declarations -framework ApplicationServices -framework SystemConfiguration -lbsm -o {SHARED}/probe {HERE}/probe.c",
        # The same program, which nothing is allowed. The images allow /bin/bash
        # everything, so no shell may be the one that answers
        "plain": f"cp {SHARED}/probe {SHARED}/plain",
        "restless": f"clang -O1 -o {SHARED}/restless {HERE}/restless.c",
        "typist": f"swiftc -o {SHARED}/typist {HERE}/typist.swift",
        "end": f"rustc --edition 2021 -O -o {SHARED}/end {HERE}/end.rs",
    }.items():
        code, out = sh(line, 300)
        good = e.check(f"{name} is built", code == 0, out[-600:]) and good
    return good


def accounts(e):
    """Two accounts of the test's own. Their passwords are the run's."""
    made = {}
    for name in (OPS, PERSON):
        made[name] = f"Nd-{random.randrange(10**9, 10**10)}-x"
        sh(f"sysadminctl -addUser {name} -fullName {name} -password '{made[name]}' -home /Users/{name} && createhomedir -c -u {name}", 120, root=True)
        e.check(f"the account {name} is there", sh(f"id -u {name} && test -d /Users/{name}")[0] == 0)
    return made


def allow(e, client, kind):
    """The screen, the keyboard and all files in the system's own list, for a
    bundle ID (kind 0) or a program's path (kind 1)."""
    have = sh(f"sqlite3 '{TCC}' \"SELECT name FROM pragma_table_info('access')\"", root=True)[1].split()
    row = {"client": f"'{client}'", "client_type": kind, "auth_value": 2, "auth_reason": 4, "auth_version": 1, "indirect_object_identifier": "'UNUSED'",
           "indirect_object_identifier_type": 0, "flags": 0, "last_modified": int(time.time())}
    row = {k: v for k, v in row.items() if k in have}
    codes = [sh(f"sqlite3 '{TCC}' \"INSERT OR REPLACE INTO access (service, {', '.join(row)}) VALUES ('kTCCService{service}', {', '.join(map(str, row.values()))})\"", root=True)
             for service in ("ScreenCapture", "Accessibility", "PostEvent", "SystemPolicyAllFiles")]
    sh("pkill -x tccd", root=True)
    time.sleep(2)
    return all(code == 0 for code, _ in codes), codes


def domain(name):
    """What launchctl says about the account's session at a screen."""
    code, out = sh(f"launchctl print gui/$(id -u {name})", root=True)
    return [code, out[:300]]


def console_state():
    """What the app asks macOS about who has a session."""
    who = sh("who")[1]
    names = sorted({line.split()[0] for line in who.splitlines() if line.split()} | {"runner", OPS, PERSON})
    return {
        "console": sh("stat -f '%Su %u' /dev/console")[1],
        "scutil": sh("echo 'show State:/Users/ConsoleUser' | scutil")[1],
        "console user": sh(f"{SHARED}/probe console", root=True)[1],
        "who": who,
        "ioreg": sh("ioreg -n Root -d1")[1][:20000],
        "launchctl": {name: domain(name) for name in names if sh(f"id -u {name}")[0] == 0},
        "loginwindow": sh("ps -axo pid,user,args | grep -i '[l]oginwindow'")[1],
    }


STARTS = """#!/bin/sh
# As {ops}, in a session of its own: programs started in every usual way write
# down which session they are in, and go on as a sleep that names the way
p={shared}/probe; o={shared}/out/$1; mkdir -p "$o"; chmod 777 "$o"
$p session > "$o/itself"
nohup sh -c "$p session > '$o/nohup'; exec sleep 3001" < /dev/null > "$o/nohup.log" 2>&1 &
/usr/bin/perl -MPOSIX -e 'exit if fork; POSIX::setsid(); exec @ARGV' sh -c "$p session > '$o/setsid'; exec sleep 3002"
/usr/bin/expect -c "set timeout 900; spawn /usr/bin/login -fpq {ops} /bin/sh -c \\"$p session > '$o/login'; exec sleep 3003\\"; expect eof" > "$o/login.log" 2>&1 &
/usr/bin/expect -c "set timeout 900; spawn /usr/bin/su -l {person} -c \\"$p session > '$o/su'; exec sleep 3004\\"; expect -nocase password; send [exec cat {shared}/person]\\r; expect eof" > "$o/su.log" 2>&1 &
ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no localhost "$p session > '$o/ssh'; exec sleep 3005" > "$o/ssh.log" 2>&1 &
sleep 2
ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no localhost "/usr/bin/perl -MPOSIX -e 'exit if fork; POSIX::setsid(); exec @ARGV' sh -c '$p session > $o/ssh-detached; exec sleep 3010' < /dev/null > /dev/null 2>&1" >> "$o/ssh.log" 2>&1 &
echo "* * * * * $p session > '$o/cron' 2>&1; exec sleep 3006" | crontab - > "$o/cron.log" 2>&1
echo "$p session > '$o/at'; exec sleep 3007" | at now > "$o/at.log" 2>&1
printf '<plist version="1.0"><dict><key>Label</key><string>nd-e2e-%s</string><key>RunAtLoad</key><true/><key>ProgramArguments</key><array><string>/bin/sh</string><string>-c</string><string>%s</string></array></dict></plist>' "$1" "$p session &gt; $o/launchd; exec sleep 3008" > "$o/job.plist"
launchctl bootstrap user/$(id -u) "$o/job.plist" > "$o/launchd.log" 2>&1; echo "bootstrap: $?" >> "$o/launchd.log"
sleep 70
crontab -r 2>> "$o/cron.log"
echo done > "$o/done"
sleep 900
"""
WAYS = ("nohup", "setsid", "login", "su", "ssh", "cron", "at", "launchd", "ssh-detached")
SLEEPS = {**{way: 3001 + n for n, way in enumerate(WAYS[:8])}, "from before": 3009, "ssh-detached": 3010}


def ways_running():
    """Which of the programs STARTS left behind still run."""
    out = sh("ps -axo ruser=,args=")[1]
    return [way for way, n in SLEEPS.items() if any(line.split()[1:] == ["sleep", str(n)] for line in out.splitlines())]


def starts_script(e, passwords):
    """STARTS in place, with what it needs: SSH to this Mac for the account."""
    (SHARED / "starts.sh").write_text(STARTS.format(ops=OPS, person=PERSON, shared=SHARED), encoding="utf-8")
    sh(f"chmod 755 {SHARED}/starts.sh; printf %s '{passwords[PERSON]}' > {SHARED}/person; chown {OPS} {SHARED}/person; chmod 400 {SHARED}/person", root=True)
    return sh(f"launchctl load -w /System/Library/LaunchDaemons/ssh.plist; systemsetup -setremotelogin on; dseditgroup -o edit -a {OPS} -t user com.apple.access_ssh; "
              f"sudo -u {OPS} -H sh -c 'mkdir -p ~/.ssh && chmod 700 ~/.ssh && rm -f ~/.ssh/id_ed25519 && ssh-keygen -q -t ed25519 -N \"\" -f ~/.ssh/id_ed25519 && cp ~/.ssh/id_ed25519.pub ~/.ssh/authorized_keys'", 60, root=True)


def sessions_of(folder):
    """What STARTS wrote, against its own session."""
    texts = {p.name: p.read_text(encoding="utf-8", errors="replace").strip()[:400] for p in sorted((SHARED / "out" / folder).glob("*"))}
    own = texts.get("itself")
    return {way: "nothing" if way not in texts else "the same" if texts[way] == own else f"another: {texts[way]}" for way in WAYS}, texts


def disabled_accounts(e):
    """What macOS says about an account in each way it can be shut out. The
    app has to refuse it in all of them, and to take it before and after."""
    built = sh(f"clang -O1 -framework CoreFoundation -framework OpenDirectory -o {SHARED}/allowed {HERE}/allowed.c", 120)
    said(e, "the question to the directory service is built", built[0] == 0, built[1])
    app = sh(f"rustc --edition 2021 -O -o {SHARED}/may_sign_in {HERE}/may_sign_in.rs", 120)
    said(e, "the app's own question is built", app[0] == 0, app[1])
    sh(f"sysadminctl -addUser {GONE} -fullName {GONE} -password 'Nd-{random.randrange(10**9, 10**10)}-x' -home /Users/{GONE}", 120, root=True)
    expired = ('<dict><key>policyCategoryAuthentication</key><array><dict><key>policyIdentifier</key><string>nd-e2e</string><key>policyContent</key>'
               "<string>policyAttributeCurrentTime &lt; 1</string></dict></array></dict>")
    ways = {
        "as made": "true",
        "disabled": f"pwpolicy -u {GONE} -disableuser",
        "enabled again": f"pwpolicy -u {GONE} -enableuser",
        "with the old mark": f"dscl . -append /Users/{GONE} AuthenticationAuthority ';DisabledUser;'",
        "without it again": f"dscl . -delete /Users/{GONE} AuthenticationAuthority ';DisabledUser;'",
        "expired": f"printf '%s' '<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\">{expired}</plist>' > {SHARED}/policy.plist; pwpolicy -u {GONE} -setaccountpolicies {SHARED}/policy.plist",
        "not expired again": f"pwpolicy -u {GONE} -clearaccountpolicies",
        "without a password": f"dscl . -delete /Users/{GONE} AuthenticationAuthority",
    }
    shut_out = {"disabled", "with the old mark", "expired", "nd-no-such-account"}
    asks = {
        "app": f"{SHARED}/may_sign_in {GONE}",
        "directory": f"{SHARED}/allowed {GONE}",
        "pwpolicy": f"pwpolicy -u {GONE} -authentication-allowed",
        "authority": f"dscl /Search -read /Users/{GONE} AuthenticationAuthority | tr ' ' '\\n' | cut -c1-40",
        "policy": f"pwpolicy -u {GONE} -getaccountpolicies | cut -c1-200 | head -40",
        "data": f"dscl . -read /Users/{GONE} accountPolicyData | head -30",
    }
    found = {}
    for way, line in ways.items():
        done = sh(line, 30, root=True)
        found[way] = {"done": done, **{ask: sh(question, 30, root=True) for ask, question in asks.items()}}
    for name in ("root", "nobody", OPS, "nd-no-such-account"):
        found[name] = {ask: sh(asks[ask].replace(GONE, name), 30, root=True) for ask in ("app", "directory", "pwpolicy")}
    said(e, "how macOS shuts an account out", None, found)
    answers = {way: (answer["app"][0] == 0) == (way not in shut_out) for way, answer in found.items()}
    said(e, "the app tells every account that is shut out", app[0] == 0 and all(answers.values()), answers)


def look(e):
    said(e, "this Mac", None, {"system": sh("sw_vers; uname -m; csrutil status")[1], "runner": sh(
        "p=$$; while [ \"$p\" -gt 1 ]; do ps -o pid=,ppid=,pgid=,sess=,user=,args= -p $p; p=$(ps -o ppid= -p $p | tr -d ' '); done; launchctl managername; launchctl manageruid")[1]})
    if not build(e):
        return
    passwords = accounts(e)
    said(e, "who has a session while somebody is signed in", None, console_state())
    code, out = sh(f"{SHARED}/probe all", root=True)
    said(e, "every program answers for its session", code == 0, out)

    # What a program that answers for itself gets of another's permissions
    good, codes = allow(e, f"{SHARED}/probe", 1)
    said(e, "the permissions are in the system's list", good, codes)
    picture = f"{SHARED}/out/screen"
    me = f"launchctl asuser {os.getuid()} sudo -u '#{os.getuid()}'"
    (SHARED / "privacy.sh").write_text(f"""#!/bin/sh
echo "answers: $({SHARED}/probe responsible $$)"
{SHARED}/probe allowed
/usr/sbin/screencapture -x {picture}-$1.png; ls -l {picture}-$1.png
ls '/Library/Application Support/com.apple.TCC' "$HOME/Library/Mail" "$HOME/Library/Safari"
""", encoding="utf-8")
    # A window with a name to look for in the pictures
    (SHARED / "window-of-the-person.txt").write_text("text of the person\n", encoding="utf-8")
    window = sh(f"{me} open -a TextEdit {SHARED}/window-of-the-person.txt", root=True)
    time.sleep(8)
    said(e, "a window is open", window[0] == 0, window[1])
    for way in ("same", "own"):
        # The probe is launchd's own job in the session at the screen, so its
        # permissions are the only ones above the shell it starts
        label = f"nd-e2e-{way}"
        started = sh(f"{me} launchctl submit -l {label} -o {SHARED}/out/{label} -e {SHARED}/out/{label} -- {SHARED}/probe {way} {SHARED}/plain run /bin/sh {SHARED}/privacy.sh {way}", root=True)
        time.sleep(8)
        sh(f"{me} launchctl remove {label}", root=True)
        said(e, f"what the privacy settings give, {'answering for itself' if way == 'own' else 'as before'}", None, {"start": started, "text": file_text(f"{SHARED}/out/{label}")})

    sh("pkill -x TextEdit")

    disabled_accounts(e)

    # Which session the usual ways to start a program lead to
    out = starts_script(e, passwords)
    said(e, "SSH to this Mac is on", out[0] == 0, out[1])
    enter = f"{SHARED}/probe enter $(id -u {OPS}) $(id -g {OPS})"
    log = f"{SHARED}/out/enter.log"
    # The account's own from before the session, which has to stay
    sh(f"sudo -u {OPS} sh -c 'sleep 3009 > /dev/null 2>&1 &'", root=True)
    since = sh(f"{SHARED}/end now")[1]
    started = subprocess.Popen(["sudo", "/bin/sh", "-c", f"cd /Users/{OPS}; HOME=/Users/{OPS} USER={OPS} LOGNAME={OPS} {enter} /bin/sh {SHARED}/starts.sh look > {log} 2>&1"])
    # Meanwhile: somebody who is only there over SSH
    time.sleep(15)
    over_ssh = subprocess.Popen(["sudo", "-u", OPS, "-H", "ssh", "-tt", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "localhost", "sleep 20"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(8)
    said(e, "who has a session with somebody on SSH", None, console_state())
    said(e, "the programs of somebody on SSH", None, sh(f"ps -axo pid,ppid,ruser,ucomm,args | grep -E 'ssh|{OPS}'")[1])
    over_ssh.wait(60)
    e.wait_for(lambda: (SHARED / "out/look/done").exists(), 200, 2)
    ways, texts = sessions_of("look")
    said(e, "the session of programs started in the usual ways", None, {"ways": ways, "texts": texts})

    # The app's own code ends such a session, and one that starts itself anew
    own = texts.get("itself", "0")
    before = ways_running()
    ops = sh(f"id -u {OPS}")[1]
    # First as if another session of the account were open
    first = sh(f"{SHARED}/end {own} {ops} {since} not-last", 60, root=True)
    between = ways_running()
    said(e, "a session leaves what may be the other one's", first[0] == 0 and {"ssh", "ssh-detached", "from before"} <= set(between) and not {"setsid", "login", "su"} & set(between), {"before": before, "left": between, "said": first[1]})
    code, out = sh(f"{SHARED}/end {own} {ops} {since}", 60, root=True)
    left = ways_running()
    started.wait(30)
    said(e, "a session ends with all it started, and the account's program from before goes on", code == 0 and left == ["from before"], {"before": before, "left": left, "said": out})
    said(e, "a session can be ended when it opens", None, sh(f"{SHARED}/probe enter 0 0 /bin/sh -c 'exec {SHARED}/end can $({SHARED}/probe session)'", 60, root=True))
    said(e, "what is left of the account", None, sh(f"ps -axo pid,ppid,lstart,user,args | grep ' {OPS} '")[1])
    said(e, "the account's own domain ends", None, sh(f"launchctl print user/$(id -u {OPS}) | head -30; launchctl bootout user/$(id -u {OPS}); echo \"bootout $?\"; sleep 3; ps -axo pid,ppid,lstart,user,args | grep ' {OPS} '; ls -la /usr/lib/cron/tabs /usr/lib/cron/jobs", root=True)[1])
    rounds = []
    for n in range(8):
        file = f"{SHARED}/out/restless-{n}"
        sh(f"{enter} /bin/sh -c '{SHARED}/probe session > {file}; {SHARED}/restless & sleep 1'", 30, root=True)
        # Half of them from another session, as those that ssh starts
        rounds.append([*sh(f"{SHARED}/end $(cat {file}) {ops} {since}" if n % 2 else f"{SHARED}/end 99 {ops} {since}", 60, root=True), sh("ps -axo args= | grep -c '[r]estless'")[1]])
    said(e, "a program that starts itself anew ends too", all(code == 0 and left == "0" for code, _, left in rounds), rounds)
    said(e, "the names launchd knows, as root in a session of its own", None, sh(f"{enter} /bin/sh -c 'launchctl managername; launchctl manageruid; launchctl list | head -40'", 30, root=True))


def signed_out():
    owner = sh("stat -f %u /dev/console")[1]
    return owner == "0" and "kCGSessionLoginDoneKey\"=Yes" not in sh("ioreg -n Root -d1")[1]


def sign_out(e):
    """The runner's account leaves the screen, and the login window comes."""
    # Without this the Mac would sign it in again, and the window asks for a name
    sh("defaults delete /Library/Preferences/com.apple.loginwindow autoLoginUser; mv /etc/kcpassword /etc/kcpassword.away; "
       "defaults write /Library/Preferences/com.apple.loginwindow SHOWFULLNAME -bool true", root=True)
    import mac_as_daemon
    said(e, "the programs above the job", None, sh("ps -axo pid,ppid,pgid,user,args | grep -iE 'runner|provision|hosted|[l]oginwindow' | cut -c1-200")[1])
    mac_as_daemon.pause_runner()
    me = os.getuid()
    tried = []
    for way, line in (("the domain ends", f"launchctl bootout gui/{me}"), ("the login window's process ends", "pkill -9 -x loginwindow"),
                      ("the window server ends", "pkill -9 -x WindowServer")):
        tried.append([way, *sh(line, 60, root=True)])
        if e.wait_for(signed_out, 60, 2):
            time.sleep(10)
            break
    said(e, "nobody is signed in", signed_out(), {"tried": tried, "state": console_state()})
    return signed_out()


INSIDE = """#!/bin/sh
# Typed into the terminal: what this session is
p={shared}/probe; o={shared}/out/$1; mkdir -p "$o"; chmod 777 "$o"
{{ id; tty; pwd; env | sort; ps -o pid,ppid,sess,user,args -p $$,$PPID; echo "session $($p session)"; echo "answers: $($p responsible $$)"; umask; ulimit -a; }} > "$o/self" 2>&1
{{ launchctl managername; launchctl manageruid; launchctl print pid/$$ | head -60; launchctl list | head -40; }} > "$o/names" 2>&1
{{ $p allowed; /usr/sbin/screencapture -x "$o/screen.png"; ls -l "$o/screen.png"; }} > "$o/allowed" 2>&1
{{ ls '/Library/Application Support/com.apple.TCC'; ls ~/Desktop ~/Documents; ls /Users/runner/Documents; ls /private/var/root; cat {notes}/*; }} > "$o/folders" 2>&1
ls -l /dev/fd/ > "$o/files" 2>&1
{{ echo "== here"; sh {shared}/reach.sh; echo "== the same account over SSH"; ssh -n -o BatchMode=yes -o StrictHostKeyChecking=no localhost sh {shared}/reach.sh; }} > "$o/reach" 2>&1
sh {shared}/starts.sh $1-starts
"""

# What a program gets at of the screen, the clipboard and the person there
REACH = """#!/bin/sh
launchctl managername
{shared}/probe reach
echo nd-e2e-clip | pbcopy; echo "pbcopy $?"; echo "clipboard: $(pbpaste)"
osascript -e 'display dialog "nd-e2e" giving up after 3'; echo "a window: $?"
# A job of launchd's, in the domain of this program and in the login window's:
# whether it starts, and as whom
o={shared}/out/job-$$; rm -f "$o"
launchctl submit -l nd-e2e-job-$$ -- /bin/sh -c "id > $o.own; launchctl managername >> $o.own; sleep 20"; echo "a job in its own domain: $?"
printf '<plist version="1.0"><dict><key>Label</key><string>nd-e2e-window-%s</string><key>RunAtLoad</key><true/><key>LimitLoadToSessionType</key><string>LoginWindow</string><key>ProgramArguments</key><array><string>/bin/sh</string><string>-c</string><string>%s</string></array></dict></plist>' $$ "id &gt; $o.window; sleep 20" > "$o.plist"
window=$(ioreg -n Root -d1 | grep -o 'kCGSSessionAuditIDKey"=[0-9]*' | head -1 | cut -d= -f2)
launchctl bootstrap login/$window "$o.plist"; echo "a job in the login window's domain: $?"
sleep 4; for f in own window; do echo "$f: $(cat $o.$f 2>&1 | tr '\\n' ' ')"; done
launchctl remove nd-e2e-job-$$; echo "remove: $?"
app=$(pgrep -f 'Companion --server' | head -1); launchctl print pid/${{app:-0}} 2>&1 | head -3
"""


def file_text(path):
    return sh(f"cat '{path}'", root=True)[1][:5000]


def of_ops():
    """The account's programs: each one's audit session, number and line."""
    return sh(f"ps -axo pid=,user=,args= | awk '$2 == \"{OPS}\"' | while read -r pid user line; do echo \"$({SHARED}/probe session $pid) $pid $line\"; done", root=True)[1].splitlines()


def noted():
    """The sessions the app has notes of."""
    return {line.split()[0] for line in sh(f"cat {NOTES}/* 2>/dev/null", root=True)[1].splitlines() if len(line.split()) == 5}


def left_of(sessions):
    return [line for line in of_ops() if line.split()[0] in sessions]


def log_lines(e):
    """The app's and the service's own words about it."""
    return [line.strip()[-300:] for line in sh("cat /var/root/Library/Logs/NeoDesk*/*service* /var/root/Library/Logs/NeoDesk*/*/*.log /var/root/Library/Logs/NeoDesk*/*.log 2>/dev/null", root=True)[1].splitlines()
            if "signed out" in line][-60:]


def window(e, c):
    """A released app at the login window: whose it is there, what macOS tells
    it, and that it opens nothing."""
    import mac_root
    if not build(e):
        return
    accounts(e)
    device_id = mac_root.install(e, c, "a")
    if not device_id:
        return
    said(e, "the app", None, sh(f"/usr/libexec/PlistBuddy -c 'Print :NDVersion' '{e.MAC_APP}/Contents/Info.plist'; sw_vers")[1])
    said(e, "while somebody is signed in", None, console_state())
    if not sign_out(e):
        return
    e.wait_for(lambda: sh("pgrep -f 'Companion --server'", root=True)[1] and e.online(device_id, 10), 120, 5)
    servers = sh("ps -axo pid=,ppid=,user=,ruser=,args= | grep 'Companion [-]-server$'")[1]
    said(e, "whose the app is at the login window", bool(servers) and all(line.split()[2] == "root" for line in servers.splitlines()), servers)
    said(e, "what macOS says there", None, console_state())
    for label, more in (("w1-terminal", ()), ("w2-files", ("files",))):
        asked = Terminal(e, device_id, label, *more, seconds=60)
        time.sleep(25)
        state = asked.close()
        said(e, f"{label} opens nothing", not state.get("open"), state)
    said(e, "what the app wrote", None, sh("cat /var/root/Library/Logs/NeoDesk*/server/*.log | tail -80", root=True)[1])


def round_(e, c):
    import mac_root
    if not build(e):
        return
    passwords = accounts(e)
    starts_script(e, passwords)
    # The account's own from before the sessions, which has to stay
    sh(f"sudo -u {OPS} sh -c 'sleep 3009 > /dev/null 2>&1 &'", root=True)
    (SHARED / "inside.sh").write_text(INSIDE.format(shared=SHARED, notes=NOTES), encoding="utf-8")
    (SHARED / "reach.sh").write_text(REACH.format(shared=SHARED), encoding="utf-8")
    sh(f"chmod 755 {SHARED}/inside.sh {SHARED}/reach.sh; sudo -u {OPS} touch /Users/{OPS}/nd-e2e-file-of-ops.txt", root=True)

    device_id = mac_root.install(e, c, "a")
    if not device_id:
        return
    code, out = e.run(["sudo", str(e.MAC_BIN), "--install-service", "server=127.0.0.1", f"key={e.server_key()}", f"api={e.API}", "--shell-user", OPS], 400)
    e.check("a: root lets the server manage the Mac and names the account", code == 0 and mac_root.there(mac_root.MANAGED), f"exit {code} {out.strip()[-300:]}")
    said(e, "the install file", None, file_text(mac_root.MANAGED))
    mac_root.approve(e, c, "a", device_id)
    if not e.check("a: the service works for its server", bool(mac_root.capable(e, device_id, "root_channel_v1", 300)), mac_root.root_says(e, "root channel")[-5:]):
        return
    org = e.device_org("a", device_id)
    allow(e, "sk.neode.neodesk", 0)
    allow(e, str(mac_root.COPY / "Contents/MacOS/service"), 1)

    # While the runner's account is signed in: as ever
    first = Terminal(e, device_id, "t0-signed-in", seconds=60)
    time.sleep(30)
    said(e, "a terminal while somebody is signed in", None, first.close())
    if not sign_out(e):
        return
    online = e.wait_for(lambda: sh(AT_WINDOW, root=True)[1] and e.online(device_id, 10), 180, 5)
    said(e, "the app at the login window is online", bool(online), sh("ps -axo pid,ppid,user,args | grep -i '[n]eodesk'")[1])
    code, out = sh(f"{SHARED}/probe all", root=True)
    said(e, "every program answers for its session at the login window", code == 0, out)
    time.sleep(20)

    off = Terminal(e, device_id, "t1-switched-off", seconds=60)
    time.sleep(30)
    state = off.close()
    said(e, "without the switch the Mac refuses", not state.get("open") or "allow" in state.get("text", ""), state)
    status, answer = e.api_json("PUT", f"/api/org/{org}/policy/security", {"allow_shell_signed_out": True})
    e.check("p: the organization switches it on", status == 200, f"HTTP {status} {str(answer)[:200]}")

    one = Terminal(e, device_id, "t2-terminal", seconds=600)
    e.wait_for(lambda: one.state().get("open"), 60, 2)
    # A second session of the account, and the files beside: before anything
    # of it is on SSH, since the Mac refuses new ones then
    beside = Terminal(e, device_id, "t3-files", "files", seconds=90)
    listed = e.wait_for(lambda: "nd-e2e-file-of-ops" in beside.state().get("text", ""), 60, 2)
    said(e, "the files are the account's", bool(listed), {"state": beside.close(), "helper": of_ops()})
    other = Terminal(e, device_id, "t3-other-terminal", seconds=600)
    said(e, "a second terminal opens beside the first", bool(e.wait_for(lambda: other.state().get("open"), 60, 2)), other.state())
    time.sleep(5)
    one.type(f"sh {SHARED}/inside.sh one")
    came = e.wait_for(lambda: file_text(f"{SHARED}/out/one/self").count("uid="), 60, 2)
    said(e, "a terminal opens and runs what is typed", bool(came), one.state())
    said(e, "the notes of the open session", None, sh(f"ls -la {NOTES}; cat {NOTES}/*", root=True)[1])
    said(e, "its programs, from outside", None, of_ops())
    e.wait_for(lambda: sh(f"test -e {SHARED}/out/one-starts/done")[0] == 0, 200, 3)
    for part in ("self", "names", "allowed", "folders", "files", "reach"):
        said(e, f"the session: {part}", None, file_text(f"{SHARED}/out/one/{part}"))
    self_ = file_text(f"{SHARED}/out/one/self")
    said(e, "it runs as the account, with nothing of root's", f"({OPS})" in self_ and "uid=0" not in self_, self_)
    ways, texts = sessions_of("one-starts")
    said(e, "the session of programs started in the usual ways, there", None, {"ways": ways, "texts": texts, "running": ways_running()})

    late = Terminal(e, device_id, "t3-while-on-ssh", seconds=40)
    time.sleep(25)
    said(e, "a new session is refused while the account is on SSH", "over SSH" in late.state().get("text", ""), late.close())

    # The first one ends: what may be the other one's stays until that ends
    before, sessions, ways = of_ops(), noted(), ways_running()
    state = one.close()
    mine = {"setsid", "login", "su"}
    gone = e.wait_for(lambda: not mine & set(ways_running()), 40, 1)
    time.sleep(5)
    said(e, "a session ends and leaves the other one's", bool(gone) and {"ssh", "ssh-detached"} <= set(ways_running()) and other.state().get("open"),
         {"before": before, "ways": [ways, ways_running()], "notes": sh(f"ls -la {NOTES}; cat {NOTES}/*", root=True)[1], "page": state, "other": other.state()})
    state = other.close()
    gone = bool(sessions) and e.wait_for(lambda: not left_of(sessions) and ways_running() == ["from before"], 40, 1)
    said(e, "everything ends with the last caller", bool(gone), {"ways": ways_running(), "sessions": sorted(sessions), "left": of_ops(), "notes": sh(f"ls -la {NOTES}", root=True)[1], "page": state})

    two = Terminal(e, device_id, "t4-until-sign-in", seconds=400)
    e.wait_for(lambda: two.state().get("open"), 60, 2)
    time.sleep(5)
    two.type(f"({SHARED}/restless > /dev/null 2>&1 &)")
    two.type("(sleep 900 > /dev/null 2>&1 &)")
    e.wait_for(lambda: any("sleep 900" in line for line in of_ops()), 40, 2)
    before, sessions = of_ops(), noted()
    who = OPS if os.environ.get("E2E_WHO") == "same" else PERSON
    quiet_first_sign_in(who)
    reports = desktop_of(who)["crash reports"]
    way = sign_in_again(e, who, passwords[who])
    if way:
        t0 = time.time()
        gone = bool(sessions) and e.wait_for(lambda: not left_of(sessions) and "restless" not in str(of_ops()), 40, 0.5)
        said(e, "everything ends when somebody signs in", bool(gone), {"before": before, "sessions": sorted(sessions), "left": of_ops(), "after": round(time.time() - t0, 1), "way": way, "page": two.state()})
        # The sign-in comes through, and nothing of it stays away
        desktops = []
        for wait in (15, 45):
            time.sleep(wait)
            desktops.append(desktop_of(who))
            sh(f"launchctl asuser $(id -u {who}) /usr/sbin/screencapture -x {SHARED}/out/desktop-{len(desktops)}.png", 30, root=True)
        there = [d["desktop"] for d in desktops]
        said(e, "the one who signed in has their desktop", signed_in_as(who) and all(there[-1][p] and there[0][p] == there[-1][p] for p in ("Finder", "Dock")) and desktops[-1]["crash reports"] == reports,
             {"who": who, "before": reports, "after": desktops})
        three = Terminal(e, device_id, "t5-signed-in-again", seconds=60)
        time.sleep(35)
        said(e, "a new one is refused then", None, three.close())
    two.close()
    said(e, "what the app and the service wrote", None, log_lines(e))
    said(e, "the server's audit log", None, c.json("GET", "/api/settings/audit?limit=60")[1])


ROLE = "ndshellonly"


def shell_role(e, c):
    """An account with Open a shell on devices alone: the server hears from
    the service whether somebody is signed in, and the account opens the files
    only while nobody is (neo-stk/neodesk-client#672)."""
    import mac_root
    if not build(e):
        return
    accounts(e)
    sh(f"sudo -u {OPS} touch /Users/{OPS}/nd-e2e-file-of-ops.txt", root=True)
    device_id = mac_root.install(e, c, "a")
    if not device_id:
        return
    code, out = e.run(["sudo", str(e.MAC_BIN), "--install-service", "server=127.0.0.1", f"key={e.server_key()}", f"api={e.API}", "--shell-user", OPS], 400)
    e.check("a: root lets the server manage the Mac and names the account", code == 0, f"exit {code} {out.strip()[-300:]}")
    mac_root.approve(e, c, "a", device_id)
    if not e.check("a: the service works for its server", bool(mac_root.capable(e, device_id, "root_channel_v1", 300)), mac_root.root_says(e, "root channel")[-5:]):
        return
    org = e.device_org("a", device_id)
    status, answer = e.api_json("PUT", f"/api/org/{org}/policy/security", {"allow_shell_signed_out": True})
    e.check("p: the organization switches it on", status == 200, f"HTTP {status} {str(answer)[:200]}")
    file = e.WORK / "shell-only-password"
    file.write_text(f"Nd-{random.randrange(10**15, 10**16)}!c3", encoding="utf-8")
    status, answer = c.json("POST", "/api/panel/roles", {"label": "Shell only", "description": "", "permissions": ["device.view", "device.shell"]})
    found = re.search(r"custom_[a-z0-9_]+", json.dumps(answer))
    e.check("p: a role with the shell permission alone", status in (200, 201) and bool(found), f"HTTP {status} {str(answer)[:200]}")
    status, answer = c.json("POST", "/api/users", {"username": ROLE, "password": file.read_text(encoding="utf-8"), "role": found.group(0) if found else ""})
    e.check("p: an account with it", status == 200, f"HTTP {status} {str(answer)[:200]}")

    def nobody():
        return c.json("GET", f"/api/devices/{device_id}/shell")[1].get("nobody_signed_in") is True

    def ask():
        """What the server refuses files (1) and a terminal (5) with"""
        done = subprocess.run([sys.executable, str(HERE.parent / "bridge_ask.py"), e.CONSOLE, ROLE, str(file), device_id, "1", "5"], capture_output=True, text=True, timeout=90)
        try:
            return json.loads(done.stdout)
        except ValueError:
            return {"failed": done.stderr[-600:]}

    def turns(to, seconds):
        t0 = time.time()
        return bool(e.wait_for(lambda: nobody() is to, seconds, 1)), round(time.time() - t0, 1)
    asked = ask()
    said(e, "while somebody is signed in the files are refused and the terminal isn't", "shell account" in asked.get("1", "") and asked.get("5") == "" and not nobody(), asked)
    if not sign_out(e):
        return
    came, after = turns(True, 120)
    said(e, "the server hears that the last one left", came, {"seconds": after, "service": mac_root.root_says(e, "root channel")[-5:]})
    e.wait_for(lambda: sh(AT_WINDOW, root=True)[1] and e.online(device_id, 10), 120, 3)
    came, after = turns(True, 60)
    asked = ask()
    said(e, "the files are open at the login window", came and asked.get("1") == "" and asked.get("5") == "", asked)
    both = Terminal(e, device_id, "r1-files", "files", seconds=120, user=ROLE, password_file=file)
    listed = e.wait_for(lambda: "nd-e2e-file-of-ops" in both.state().get("text", ""), 70, 2)
    said(e, "the account sees the shell account's files", bool(listed), {"state": both.state(), "helper": of_ops()})
    # Nobody can sign in on a runner. The console's owner is what the app goes
    # by, so the person gets it back without a session
    sh("chown $(id -u runner) /dev/console", root=True)
    came, after = turns(False, 60)
    asked = ask()
    said(e, "the server hears that somebody has the screen", came, {"seconds": after})
    said(e, "the files are refused again", "shell account" in asked.get("1", ""), asked)
    said(e, "the open session ended", bool(e.wait_for(lambda: both.state().get("over"), 20, 1)), both.close())
    sh("chown root /dev/console", root=True)
    came, after = turns(True, 60)
    said(e, "and that the screen is free again", came, {"seconds": after})
    said(e, "what the app and the service wrote", None, log_lines(e) + mac_root.root_says(e, "root channel")[-20:])


def desktop_of(name):
    """What a signed-in person has: the desktop's programs, launchd's helpers
    that didn't end well, and crash reports."""
    uid = sh(f"id -u {name}")[1]
    programs = {}
    for line in sh(f"ps -axo pid=,ruser=,ucomm= | awk '$2 == \"{name}\"'")[1].splitlines():
        pid, _, program = line.split(None, 2)
        programs.setdefault(program.strip(), []).append(int(pid))
    helpers = {}
    for domain_ in ("gui", "user"):
        listed = sh(f"launchctl print {domain_}/{uid}", root=True)[1]
        helpers[domain_] = [" ".join(m) for m in re.findall(r"^\s+(\d+)\s+(-?\d+|\(\w+\))\s+(\S+)$", listed, re.M) if m[1] not in ("0", "-")][:80]
    reports = sh(f"ls -t /Library/Logs/DiagnosticReports /Users/{name}/Library/Logs/DiagnosticReports 2>/dev/null", root=True)[1].splitlines()
    return {"desktop": {p: programs.get(p) for p in ("Finder", "Dock", "SystemUIServer", "WindowManager", "ControlCenter", "cfprefsd", "distnoted", "lsd", "trustd", "secd")},
            "programs": len(programs), "helpers that ended with an error": helpers, "crash reports": reports[:60]}


def signed_in_as(name):
    return sh("stat -f %Su /dev/console")[1] == name


def quiet_first_sign_in(name):
    """A new account's first sign-in would ask its questions first."""
    keys = "DidSeeCloudSetup DidSeeAppearanceSetup DidSeePrivacy DidSeeSiriSetup DidSeeScreenTime DidSeeTouchIDSetup DidSeeAccessibility DidSeeiCloudLoginForStorageServices DidSeeTermsOfAddress DidSeeLockdownMode DidSeeIntelligence".split()
    sh(f"v=$(sw_vers -productVersion); b=$(sw_vers -buildVersion); for k in {' '.join(keys)}; do sudo -u {name} -H defaults write com.apple.SetupAssistant $k -bool true; done; "
       f"for k in LastSeenCloudProductVersion LastSeenDiagnosticsProductVersion LastSeenSiriProductVersion LastPrivacyBundleVersion; do sudo -u {name} -H defaults write com.apple.SetupAssistant $k $v; done; "
       f"sudo -u {name} -H defaults write com.apple.SetupAssistant LastSeenBuddyBuildVersion $b", 60, root=True)


def sign_in_again(e, name, password):
    """Somebody at the login window: typed there, or by automatic login.
    A runner has no person, so what works here isn't known before."""
    allow(e, f"{SHARED}/typist", 1)
    near = sh(AT_WINDOW, root=True)[1]
    # In the login window's session, and each answering for itself: the
    # permission is the typist's, not of what started this
    allow(e, f"{SHARED}/plain", 1)
    picture = lambda file: sh(f"launchctl bsexec {near} {SHARED}/probe own {SHARED}/plain run /usr/sbin/screencapture -x {SHARED}/out/{file}.png", 30, root=True)  # noqa: E731
    tried = [["picture", *picture("login-window")], ["typed", *sh(f"launchctl bsexec {near} {SHARED}/probe own {SHARED}/typist {name} '{password}'", 60, root=True)]]
    if not e.wait_for(lambda: signed_in_as(name), 40, 0.5):
        tried.append(["picture", *picture("login-window-after")])
        key = [125, 137, 82, 35, 210, 188, 221, 234, 163, 185, 31]
        text = password.encode() + b"\0" * (12 - len(password) % 12)
        (e.WORK / "kc").write_bytes(bytes(b ^ key[i % 11] for i, b in enumerate(text)))
        sh(f"cp '{e.WORK}/kc' /etc/kcpassword; chown root:wheel /etc/kcpassword; chmod 600 /etc/kcpassword; "
           f"defaults write /Library/Preferences/com.apple.loginwindow autoLoginUser {name}", root=True)
        tried.append(["automatic login", *sh("pkill -9 -x loginwindow", root=True)])
        e.wait_for(lambda: signed_in_as(name), 60, 0.5)
    worked = signed_in_as(name)
    said(e, "somebody signs in", worked, {"tried": tried, "state": console_state()})
    return tried[-1][0] if worked else ""


def finish(e):
    """Everything of the run in one sealed file, and nothing beside it but the
    log's own lines."""
    kept = sh(f"mkdir -p '{e.OUT}/shared' && cp -R {SHARED}/out/. '{e.OUT}/shared/'; ls -la {SHARED}/out; chown -R {os.getuid()} '{e.OUT}'", 60, root=True)
    said(e, "the files of the run", kept[0] == 0, kept[1])
    seal.write(e.OUT, FOUND, everything=True)
    for path in list(e.OUT.iterdir()):
        if path.name not in ("results.txt", "results.sealed"):
            shutil.rmtree(path) if path.is_dir() and not path.is_symlink() else path.unlink()
    known = [f for f in FOUND if f["ok"] is not None]
    e.info("looked at", f"{len(FOUND)} places, results sealed" if known else "nothing")
