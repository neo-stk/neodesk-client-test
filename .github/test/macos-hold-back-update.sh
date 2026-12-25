#!/bin/bash
# Makes the update of an app fail after the swap (test repo only): while the
# update's transaction runs, which is while the old app waits beside it, the
# new app can't be started. Its readiness check then fails and the update has
# to put the old app back.
#   sudo macos-hold-back-update.sh <app bundle> <stop file> <seen file>
# Runs until the stop file is there; <seen file> gets a line for the new app
# and one per process of it that ran already.
app="$1" stop="$2" seen="$3"
name="$(basename "$app" .app)" program="$app/Contents/MacOS/$(basename "$app" .app)"
# The root service puts the old app at <app>.bak, the update with a password
# at <app>.old.<pid>
swapped() { { [ -d "$app.bak" ] || ls -d "$app".old.* >/dev/null 2>&1; } && [ -e "$program" ]; }
held=0
while [ ! -e "$stop" ]; do
  if swapped; then
    # Once only: the app there is the old one again after the way back. The
    # signature doesn't cover the right to start
    if [ "$held" = 0 ] && chmod a-x "$program"; then
      held=1
      echo "$(date +%T) held back" >> "$seen"
    fi
    for pid in $(pgrep -f "^$app/Contents/MacOS/$name --server"); do
      kill -KILL "$pid" 2>/dev/null && echo "$(date +%T) $pid" >> "$seen"
    done
  fi
  sleep 0.2
done
