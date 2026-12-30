#!/bin/bash
# linux-repo.sh <new version> <old version>...: NeoDesk Desktop from
# pkg.neode.sk, set up as the docs say, in containers of four systems: the old
# version, then the system's normal update to the new one. SYSTEM (ubuntu,
# debian, fedora or opensuse) runs one of them alone. Each step says when it
# began and has a limit, so one that hangs is named.
set -u
NEW="$1"; shift; out="$(mktemp -d)"; failed=0; pass=0
deb='export DEBIAN_FRONTEND=noninteractive; apt-get update -qq; apt-get install -y -qq curl ca-certificates; install -d -m 0755 /etc/apt/keyrings; curl -fsSLo /etc/apt/keyrings/neodesk.gpg https://pkg.neode.sk/neodesk.gpg; echo "deb [signed-by=/etc/apt/keyrings/neodesk.gpg] https://pkg.neode.sk/deb stable main" > /etc/apt/sources.list.d/neodesk.list; apt-get update -qq; first() { apt-get install -y -qq "neodesk=$1"; }; update() { apt-get update -qq; apt-get install -y -qq --only-upgrade neodesk; }; have() { dpkg-query -W -f "\${Version}" neodesk; }'
dnf='curl -fsSLo /etc/yum.repos.d/neodesk.repo https://pkg.neode.sk/rpm/neodesk.repo; first() { dnf install -y -q "neodesk-$1"; }; update() { dnf upgrade -y -q --refresh neodesk; }; have() { rpm -q --qf "%{VERSION}" neodesk; }'
# zypper's parallel downloader stalled for 25 minutes on an ARM runner, so it is
# off here. Its own words and a few download speeds are kept, should it again
suse='zypper -n -q install curl; for u in http://cdn.opensuse.org/distribution/leap/15.6/repo/oss/repodata/repomd.xml http://download.opensuse.org/distribution/leap/15.6/repo/oss/repodata/repomd.xml https://pkg.neode.sk/suse/stable/repodata/repomd.xml; do curl -sL -m 20 -o /dev/null -w "speed %{http_code} %{time_total}s %{remote_ip} $u\n" $u; done; zypper -n -q addrepo https://pkg.neode.sk/suse/neodesk.repo; zypper -n -q --gpg-auto-import-keys refresh; first() { zypper -n install --no-recommends "neodesk=$1"; }; update() { zypper -n -q refresh; zypper -n update --no-recommends neodesk; }; have() { rpm -q --qf "%{VERSION}" neodesk; }'
one() { # system, old version, setup
  local n; n="$(tr ':/' '__' <<<"$1")-$2"; local log="$out/$n" c="repo-${n//[^A-Za-z0-9]/-}"
  # Functions don't reach timeout, so the steps run in shells that read them from a file
  printf '%s\n' "$3" > "$out/$n.setup"; grep -oE '(first|update|have)\(\) \{[^}]*(\{[^}]*\}[^}]*)*\}' "$out/$n.setup" > "$out/$n.functions"
  sed -E 's/(first|update|have)\(\) \{[^}]*(\{[^}]*\}[^}]*)*\};?//g' "$out/$n.setup" > "$out/$n.prepare"
  cat > "$out/$n.sh" <<IN
step() { local w="\$1"; shift; echo "\$(date -u +%T) step \$w" >&2; timeout -k 5 \${LIMIT:-420} bash -c ". /t/$n.functions; \$*"; local e=\$?; [ \$e != 124 ] && [ \$e != 137 ] || echo "HUNG: \$w (exit \$e)" >&2; return \$e; }
step prepare '. /t/$n.prepare'
LIMIT=600 step first-install 'first $2'; echo "old=\$(step old-version have)"
step set-option 'neodesk --option rename-test-marker kept'; echo "old_id=\$(step old-id 'neodesk --get-id 2>/dev/null' | tail -n1)"
step update update; echo "update_exit=\$?"; echo "new=\$(step new-version have)"; echo "program=\$(step program 'neodesk --version 2>/dev/null' | tail -n1)"
echo "new_id=\$(step new-id 'neodesk --get-id 2>/dev/null' | tail -n1)"; echo "marker=\$(step read-option 'neodesk --option rename-test-marker 2>/dev/null' | tail -n1)"
echo "\$(date -u +%T) step end" >&2
IN
  timeout -k 10 2700 docker run --rm --name "$c" -e DEBIAN_FRONTEND=noninteractive -e ZYPP_MULTICURL=0 -v "$out:/t:ro" "$1" bash "/t/$n.sh" > "$log" 2>&1; docker rm -f "$c" >/dev/null 2>&1
  grep -E ' step |^HUNG|^speed ' "$log" | sed "s/^/$n  /"
  if grep -q '^HUNG' "$log"; then echo "--- $n, before it hung"; tr '\r' '\n' < "$log" | grep -B 14 -m 1 '^HUNG' | cut -c1-240; fi
}
get() { sed -n "s/^$2=//p" "$1" | tail -n 1; }
want() { [ -z "${SYSTEM:-}" ] || [ "$SYSTEM" = "$1" ]; }
for old in "$@"; do want ubuntu && one ubuntu:24.04 "$old" "$deb" & want debian && one debian:12 "$old" "$deb" & want fedora && one fedora:41 "$old" "$dnf" & done; wait
for old in "$@"; do want opensuse && one opensuse/leap:15.6 "$old" "$suse"; done
check() { if [ "$2" = "$3" ] && [ -n "$2" ]; then pass=$((pass+1)); printf 'PASS\t%s\t%s\n' "$1" "$2"; else failed=$((failed+1)); printf 'FAIL\t%s\t%s, expected %s\n' "$1" "$2" "$3"; fi; }
for old in "$@"; do for s in ubuntu_24.04 debian_12 fedora_41 opensuse_leap_15.6; do want "${s%%_*}" || continue
  f="$out/$s-$old" before=$failed; w="$s $(uname -m) from $old"
  check "$w: the old version comes from the repository" "$(get "$f" old)" "$old"; check "$w: the update ends without an error" "$(get "$f" update_exit)" 0
  check "$w: the new package is installed" "$(get "$f" new)" "$NEW"; check "$w: the program is the new version" "$(get "$f" program)" "$NEW"
  check "$w: the same ID" "$(get "$f" new_id)" "$(get "$f" old_id)"; check "$w: a setting is kept" "$(get "$f" marker)" kept
  [ $failed = $before ] || { echo "--- $s $old"; tail -n 25 "$f" | cut -c1-300; }
done; done
echo "$pass passed, $failed failed"; [ $failed = 0 ]
