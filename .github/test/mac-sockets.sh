#!/bin/bash
# Who gets an answer at the sockets of NeoDesk Desktop on a Mac (test repo
# only, neo-stk/neodesk#1143), installed with --install-service.
# MODE new: the build of desktop_run. MODE old: the released 1.6.0, where the
# check that tells the two apart has to see the opposite.
# Env: DMG, MODE, OUT, HERE.
set -u
mkdir -p "$OUT"; RESULTS="$OUT/results.txt"; : > "$RESULTS"
record() { printf '%s\t%s\t%s\n' "$1" "$2" "${3:-}" | tee -a "$RESULTS"; }
check() { if [ "$2" = "$3" ]; then record PASS "$1" "$2"; else record FAIL "$1" "$2, not $3"; fi; }
APP="/Applications/NeoDesk Desktop.app"; BIN="$APP/Contents/MacOS/NeoDesk Desktop"; ME="$(id -un)"
MAIN="/tmp/neodesk-$(id -u)/ipc"; SERVICE=/tmp/neodesk-service/ipc_service
mnt="$(mktemp -d)"; hdiutil attach -nobrowse -readonly -mountpoint "$mnt" "$DMG" >/dev/null
sudo ditto "$mnt/NeoDesk Desktop.app" "$APP"; hdiutil detach "$mnt" -force >/dev/null; sudo xattr -cr "$APP"
sudo "$BIN" --install-service > "$OUT/install.log" 2>&1; record INFO "install" "exit $? $("$BIN" --version | tail -n1)"
for _ in $(seq 60); do [ -S "$MAIN" ] && [ -S "$SERVICE" ] && break; sleep 2; done; sleep 8
record INFO "sockets" "$(ls -l "$MAIN" "$SERVICE" 2>&1 | tr '\n' ' ')"
# Readable for every account, which the runner's own folders aren't
place="$(mktemp -d /tmp/ndprobe.XXXXXX)"; cp "$HERE/ipc_probe.py" "$place/"; chmod -R a+rX "$place"
probe() { sudo -u "$1" /usr/bin/python3 "$place/ipc_probe.py" "$2" 2>/dev/null; }
rejected() { sudo sh -c "cat '$HOME/Library/Logs/NeoDesk Desktop'/*.log '$HOME/Library/Logs/NeoDesk Desktop'/*/*.log '/var/root/Library/Logs/NeoDesk Desktop'/*.log '/var/root/Library/Logs/NeoDesk Desktop'/*/*.log 2>/dev/null" | grep -cE 'Rejected .*(IPC|ipc|socket)'; }
# Root's question to the person's app is answered: it is understood
check "root is answered at the person's socket" "$(probe root "$MAIN")" answered
got="$(probe "$ME" "$MAIN")"
if [ "$MODE" = old ]; then check "another program of the person is refused there: not in the version before" "$got" answered
else check "another program of the person is refused there" "$got" refused; fi
check "another account can't open it" "$(probe nobody "$MAIN")" denied
before="$(rejected)"
check "another program of the person is refused at the service's socket" "$(probe "$ME" "$SERVICE")" refused
check "and one of another account" "$(probe nobody "$SERVICE")" refused
sleep 2; after="$(rejected)"
# The refusals are the app's own decision, not a socket that answers nobody
[ "$after" -gt "$before" ] && record PASS "the service says that it turned them away" "$before, then $after" || record FAIL "the service says that it turned them away" "$before, then $after"
"$BIN" --get-id | tail -n1 | grep -qE '^[0-9]{6,}$' && record PASS "the app itself is answered" || record FAIL "the app itself is answered"
rm -rf "$place"
! grep -q '^FAIL' "$RESULTS"
