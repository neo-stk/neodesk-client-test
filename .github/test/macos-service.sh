#!/bin/bash
# The macOS background service (launchd jobs) through the apps' own install
# script, run as root (the runner has passwordless sudo; the app asks for the
# administrator password at this point instead). Steps:
#   1. The old Desktop alone (1.5.0's NeoDesk Client or a release candidate
#      of NeoDesk Desktop): its install.scpt and plists as it fills them.
#   2. NeoDesk Desktop alone (from $NEW_SRC, the commit of the build), and
#      who may talk to its sockets.
#   3. The update: the old Desktop with its jobs, then NeoDesk Desktop's
#      install with the cleanup of a renamed old bundle, as the install
#      button runs it.
# The old app's name comes from the bundle in OLD_DMG, its version from the
# dmg's file name.
# Env: OLD_DMG, NEW_DMG, OLD_SRC, NEW_SRC (source checkouts), OUT, HERE.
set -u
mkdir -p "$OUT"
RESULTS="$OUT/results.txt"
: > "$RESULTS"
record() { printf '%s\t%s\t%s\n' "$1" "$2" "${3:-}" | tee -a "$RESULTS"; }
check() { local name="$1"; shift; if "$@" >/dev/null 2>&1; then record PASS "$name"; else record FAIL "$name"; fi; }
info() { record INFO "$1" "${2:-}"; }
# The notarised build (MAC_NOTARISED yes, or auto when the build is Developer
# ID signed): the app left in /Applications must still be the Developer ID
# signed, notarised and stapled one of the build's team.
notarised() { # name, installed app or dmg, the build it came from
  local name="$1" target="$2" build="$3" team log
  team="$(bash "$HERE/macos-notarised.sh" team "$build")"
  if [ -z "$team" ]; then
    if [ "${MAC_NOTARISED:-auto}" = yes ]; then
      record FAIL "$name: the new build is Developer ID signed" "$(basename "$build")"
    else
      info "$name: the new build is not Developer ID signed, notarisation not checked" "$(basename "$build")"
    fi
    return 0
  fi
  log="$OUT/notarised-$(printf '%s' "$name" | tr -c 'A-Za-z0-9' '-').txt"
  if bash "$HERE/macos-notarised.sh" check "$target" "$team" > "$log" 2>&1; then
    record PASS "$name: notarised and stapled, team $team"
  else
    record FAIL "$name: notarised and stapled, team $team" "$(grep FAIL "$log" | tr '\n' ' ')"
  fi
}
DAEMON=/Library/LaunchDaemons/sk.neode.neodesk_service.plist
AGENT=/Library/LaunchAgents/sk.neode.neodesk_server.plist
USER_NAME="$(id -un)"
UID_N="$(id -u)"

install_app() { # dmg, bundle name: replaces a bundle of that name, as the Finder does
  local mnt; mnt="$(mktemp -d)"
  hdiutil attach -nobrowse -readonly -mountpoint "$mnt" "$1" >/dev/null
  sudo rm -rf "/Applications/$2.app"
  ditto "$mnt/$2.app" "/Applications/$2.app"
  hdiutil detach "$mnt" -force >/dev/null
  xattr -cr "/Applications/$2.app" || true
}
# What correct_app_name does to the embedded scripts (src/platform/macos.rs).
filled() { # file, app name
  python3 - "$1" "$2" <<'PY'
import sys
s = open(sys.argv[1], encoding="utf-8").read()
s = s.replace("com.carriez.rustdesk", "sk.neode.neodesk").replace("rustdesk", sys.argv[2].lower()).replace("RustDesk", sys.argv[2])
sys.stdout.write(s)
PY
}
# The app's install: osascript with the filled script and plists, then the
# agent loaded for the person (is_installed_daemon(prompt: true)).
run_install() { # source dir, app name, cleanup text or "-" for a 3-argument script
  local src="$1" app="$2" cleanup="$3" scripts="$1/src/platform/privileges_scripts"
  local script daemon agent
  script="$(filled "$scripts/install.scpt" "$app")"
  daemon="$(filled "$scripts/daemon.plist" "$app")"
  agent="$(filled "$scripts/agent.plist" "$app")"
  local n args=("$USER_NAME")
  n="$(sed -n 's/^on run {\(.*\)}.*/\1/p' "$scripts/install.scpt" | tr ',' '\n' | wc -l | tr -d ' ')"
  if [ "$cleanup" != "-" ]; then
    args+=("$cleanup")
  elif [ "$n" -ge 4 ]; then
    args+=("")
  fi
  # A newer script also takes the person's settings folder, as the app
  # passes it (sk.neode.NeoDesk-Desktop for NeoDesk Desktop)
  if [ "$n" -ge 5 ]; then
    args+=("$HOME/Library/Preferences/sk.neode.${app// /-}")
  fi
  sudo osascript -e "$script" "$daemon" "$agent" "${args[@]}" > "$OUT/install-$app.log" 2>&1
  info "install script of $app exit" "$? $(tr '\n' ' ' < "$OUT/install-$app.log" | head -c 300)"
  launchctl bootout "gui/$UID_N/sk.neode.neodesk_server" >/dev/null 2>&1 || true
  launchctl load -w "$AGENT" >/dev/null 2>&1 || true
  sleep 15
}
state() { # name
  info "$1: daemon plist program" "$(/usr/libexec/PlistBuddy -c 'Print :ProgramArguments' "$DAEMON" 2>&1 | tr '\n' ' ')"
  info "$1: launchctl service" "$(sudo launchctl print system/sk.neode.neodesk_service 2>&1 | grep -E 'state =|pid =|last exit code|program|runs =' | tr -s ' \n' ' ')"
  info "$1: processes" "$(pgrep -fl 'NeoDesk [A-Za-z]*[.]app/Contents/MacOS/' | tr '\n' ';')"
  for log in /var/log/*service.err; do
    [ -f "$log" ] && info "$1: $(basename "$log")" "$(sudo tail -n 5 "$log" | tr '\n' ' ')"
  done
}
uninstall_jobs() {
  sudo launchctl bootout system/sk.neode.neodesk_service >/dev/null 2>&1 || true
  launchctl bootout "gui/$UID_N/sk.neode.neodesk_server" >/dev/null 2>&1 || true
  sudo rm -f "$DAEMON" "$AGENT" /var/log/*service.err /var/log/*service.out
  sudo pkill -f 'NeoDesk [A-Za-z]*[.]app/Contents/MacOS/' 2>/dev/null || true
  sudo rm -rf "/Applications/$OLD_NAME.app" "/Applications/NeoDesk Desktop.app"
  sleep 3
}
service_runs() { # bundle (old mechanism: the service runs from /Applications)
  pgrep -fl "$1/Contents/MacOS/service" | grep -q .
}
# Since 1.7.1 the service runs from a root-owned copy under /Library/
# Application Support, started by the app's own --install-service, so the
# robust check is launchctl's own state (as mac_release_update.py uses).
service_running() { sudo launchctl print system/sk.neode.neodesk_service 2>/dev/null | grep -Eq '^[[:space:]]*state = running'; }
agent_running() { launchctl print "gui/$UID_N/sk.neode.neodesk_server" 2>/dev/null | grep -Eq '^[[:space:]]*state = running'; }
install_new() { # installed app binary: installs the service as the install button does
  sudo "$1" --install-service > "$OUT/install-new.log" 2>&1
  info "install --install-service exit" "$? $(tr '\n' ' ' < "$OUT/install-new.log" | head -c 300)"
  for _ in $(seq 1 30); do service_running && break; sleep 2; done
  sleep 5
}

mnt="$(mktemp -d)"
hdiutil attach -nobrowse -readonly -mountpoint "$mnt" "$OLD_DMG" >/dev/null
OLD_NAME="$(basename "$(ls -d "$mnt"/*.app | head -n1)" .app)"
hdiutil detach "$mnt" -force >/dev/null
OLD_VERSION="$(basename "$OLD_DMG" | sed -E 's/^neodesk-(.*)-macos-[^-]*[.]dmg$/\1/')"
RENAMED=no; [ "$OLD_NAME" = "NeoDesk Desktop" ] || RENAMED=yes
info "old Desktop" "$OLD_NAME $OLD_VERSION (renamed by the update: $RENAMED)"

# 1. The old Desktop alone
install_app "$OLD_DMG" "$OLD_NAME"
run_install "$OLD_SRC" "$OLD_NAME" -
state "$OLD_VERSION"
# 1.5.0's daemon plist starts the service through sh -c with the path
# unquoted, so sh stops at the space in "NeoDesk Client.app". That is a bug
# of the release, fixed since; the update below is what counts.
if service_runs "/Applications/$OLD_NAME.app"; then
  record PASS "$OLD_VERSION: the service runs"
elif sudo grep -q '<string>/bin/sh</string>' "$DAEMON"; then
  info "$OLD_VERSION: the service doesn't run" "its plist starts it through sh -c with the unquoted path (bug of 1.5.0)"
else
  record FAIL "$OLD_VERSION: the service runs"
fi
check "$OLD_VERSION: the agent (--server) runs" sh -c "pgrep -fl '$OLD_NAME.app/Contents/MacOS/$OLD_NAME --server' | grep -q ."
uninstall_jobs

# 2. NeoDesk Desktop alone
install_app "$NEW_DMG" "NeoDesk Desktop"
install_new "/Applications/NeoDesk Desktop.app/Contents/MacOS/NeoDesk Desktop"
state "NeoDesk Desktop"
check "NeoDesk Desktop: the service runs" service_running
check "NeoDesk Desktop: the agent runs" agent_running
# Who may talk to the app's sockets (neodeskapp/neodesk#1143): root may ask
# the person's --server for its settings, which shows that the question is
# understood; another program of the same account and another account may not,
# and nobody but the app may talk to the root service
MAIN_SOCKET="/tmp/neodesk-$UID_N/ipc" SERVICE_SOCKET=/tmp/neodesk-service/ipc_service
probe() { local as="$1"; shift; sudo -u "$as" "$PYTHON" "$PROBE/ipc_probe.py" "$1" 2>/dev/null; }
# Readable for every account, which the runner's own folders aren't
PROBE="$(mktemp -d /tmp/ndprobe.XXXXXX)"; cp "$HERE/ipc_probe.py" "$PROBE/"; chmod -R a+rX "$PROBE"
PYTHON=/usr/bin/python3
info "sockets" "$(ls -leO@ "$MAIN_SOCKET" "$SERVICE_SOCKET" 2>&1 | tr '\n' ' ')"
for want in "answered root $MAIN_SOCKET" "refused $USER_NAME $MAIN_SOCKET" "denied nobody $MAIN_SOCKET" \
            "refused $USER_NAME $SERVICE_SOCKET" "refused nobody $SERVICE_SOCKET"; do
  read -r expected account path <<< "$want"
  got="$(probe "$account" "$path")"
  name="sockets: another program as $account at $path is $expected"
  if [ "$got" = "$expected" ]; then record PASS "$name"; else record FAIL "$name" "$got"; fi
done
info "sockets: what the app logged" "$(sudo grep -rhE 'Rejected .*(IPC|ipc)' "$HOME/Library/Logs/NeoDesk Desktop" "/var/root/Library/Logs/NeoDesk Desktop" 2>/dev/null | cut -c1-260 | tail -n 6 | tr '\n' ' ')"
check "sockets: the app itself still reads its settings" sh -c "'/Applications/NeoDesk Desktop.app/Contents/MacOS/NeoDesk Desktop' --get-id | grep -qE '^[0-9]{6,}$'"
rm -rf "$PROBE"
# Each settings command right after a restart of the service, and one with
# only the root service running (neodeskapp/neodesk#1251)
"$PYTHON" "$HERE/settings_commands.py" --app sudo --app "/Applications/NeoDesk Desktop.app/Contents/MacOS/NeoDesk Desktop" \
  --restart "sudo launchctl kickstart -k system/sk.neode.neodesk_service" --restart "launchctl kickstart -k gui/$UID_N/sk.neode.neodesk_server" \
  --without-server "launchctl bootout gui/$UID_N/sk.neode.neodesk_server" --with-server "launchctl load -w $AGENT" \
  --sudo --settings '/var/root/Library/Preferences/*/*2.toml' --out "$RESULTS"
[ $? -le 1 ] || record FAIL "settings commands: the script ran"
uninstall_jobs

# 3. The update: the old Desktop with its jobs, then NeoDesk Desktop's
#    install with the cleanup text renamed_bundle.rs makes for this case
#    (none when the name stays).
install_app "$OLD_DMG" "$OLD_NAME"
run_install "$OLD_SRC" "$OLD_NAME" -
install_app "$NEW_DMG" "NeoDesk Desktop"
# The install button's own command does the renamed-bundle cleanup itself
# (install_daemon reads the old daemon plist to find what to remove).
install_new "/Applications/NeoDesk Desktop.app/Contents/MacOS/NeoDesk Desktop"
state "update"
check "update: the plists start NeoDesk Desktop.app" sh -c "grep -q 'NeoDesk Desktop.app' '$DAEMON' && grep -q 'NeoDesk Desktop.app' '$AGENT'"
if [ "$RENAMED" = yes ]; then
  check "update: the plists don't start $OLD_NAME.app" sh -c "! grep -q '$OLD_NAME.app' '$DAEMON' '$AGENT'"
  check "update: the old bundle is removed" test ! -e "/Applications/$OLD_NAME.app"
  check "update: no process of the old bundle runs" sh -c "! pgrep -fl '$OLD_NAME.app/Contents/MacOS/' | grep -q ."
fi
check "update: the service runs" service_running
check "update: the agent runs" agent_running
notarised "update: NeoDesk Desktop.app" "/Applications/NeoDesk Desktop.app" "$NEW_DMG"
uninstall_jobs

echo "== results"; cat "$RESULTS"
grep -q '^FAIL' "$RESULTS" && exit 1
exit 0
