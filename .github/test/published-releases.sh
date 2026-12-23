#!/bin/bash
# The apps and the server look for newer published releases on GitHub by
# themselves, and an installed app would replace the build under test in the
# middle of a job (neodesk#1254). This keeps them out of reach: no setting to
# race with the app's start, also for released apps and for the Companion,
# whose updates the server fetches there.
#   published-releases.sh block   after the job has fetched its files
#   published-releases.sh allow   puts the hosts file back
set -euo pipefail
hosts=/etc/hosts root=sudo
if [ "$RUNNER_OS" = Windows ]; then hosts=/c/Windows/System32/drivers/etc/hosts root=; fi
case "$1" in
  block)
    printf '\n127.0.0.1 github.com api.github.com # neodesk-no-releases\n' | $root tee -a "$hosts" >/dev/null
    if [ "$RUNNER_OS" = Windows ]; then ipconfig //flushdns >/dev/null; fi
    if [ "$RUNNER_OS" = macOS ]; then sudo dscacheutil -flushcache; sudo killall -HUP mDNSResponder || true; fi
    for _ in $(seq 1 10); do
      curl -s -o /dev/null --max-time 5 https://github.com || { echo "GitHub is out of reach"; exit 0; }
      sleep 1
    done
    echo "::error::GitHub still answers: an installed app could update itself"; exit 1 ;;
  allow)
    if [ "$RUNNER_OS" = macOS ]; then sudo sed -i '' '/neodesk-no-releases/d' "$hosts"
    else $root sed -i '/neodesk-no-releases/d' "$hosts"; fi ;;
esac
