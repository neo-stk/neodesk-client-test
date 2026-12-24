#!/bin/bash
# Makes the root service's update of an app fail after the swap (test repo
# only): while the update's transaction runs, which is while the old app
# waits beside it, no --server of the new app stays up. Its readiness
# check then fails and the update has to put the old app back.
#   sudo macos-hold-back-update.sh <app bundle> <stop file> <seen file>
# Runs until the stop file is there; <seen file> gets a line per process
# it ended.
app="$1" stop="$2" seen="$3"
name="$(basename "$app" .app)"
while [ ! -e "$stop" ]; do
  # The root service puts the old app at <app>.bak, the update with a
  # password at <app>.old.<pid>
  if [ -d "$app.bak" ] || ls -d "$app".old.* >/dev/null 2>&1; then
    for pid in $(pgrep -f "^$app/Contents/MacOS/$name --server"); do
      kill -KILL "$pid" 2>/dev/null && echo "$(date +%T) $pid" >> "$seen"
    done
  fi
  sleep 0.3
done
