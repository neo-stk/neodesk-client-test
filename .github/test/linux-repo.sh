#!/bin/bash
# linux-repo.sh <new version> <old version>...: NeoDesk Desktop from
# pkg.neode.sk, set up as the docs say, in containers of four systems: the old
# version, then the system's normal update to the new one.
set -u
NEW="$1"; shift; out="$(mktemp -d)"; failed=0; pass=0
deb='export DEBIAN_FRONTEND=noninteractive; apt-get update -qq; apt-get install -y -qq curl ca-certificates; install -d -m 0755 /etc/apt/keyrings; curl -fsSLo /etc/apt/keyrings/neodesk.gpg https://pkg.neode.sk/neodesk.gpg; echo "deb [signed-by=/etc/apt/keyrings/neodesk.gpg] https://pkg.neode.sk/deb stable main" > /etc/apt/sources.list.d/neodesk.list; apt-get update -qq; first() { apt-get install -y -qq "neodesk=$1"; }; update() { apt-get update -qq; apt-get install -y -qq --only-upgrade neodesk; }; have() { dpkg-query -W -f "\${Version}" neodesk; }'
dnf='curl -fsSLo /etc/yum.repos.d/neodesk.repo https://pkg.neode.sk/rpm/neodesk.repo; first() { dnf install -y -q "neodesk-$1"; }; update() { dnf upgrade -y -q --refresh neodesk; }; have() { rpm -q --qf "%{VERSION}" neodesk; }'
suse='zypper -n -q install curl; zypper -n -q addrepo https://pkg.neode.sk/suse/neodesk.repo; zypper -n -q --gpg-auto-import-keys refresh; first() { zypper -n -q install "neodesk=$1"; }; update() { zypper -n -q refresh; zypper -n -q update neodesk; }; have() { rpm -q --qf "%{VERSION}" neodesk; }'
one() { # system, old version, setup
  local log="$out/$(tr ':/' '__' <<<"$1")-$2"
  timeout 900 docker run --rm "$1" bash -c "($3
    first $2; echo \"old=\$(have)\"; neodesk --option rename-test-marker kept; echo \"old_id=\$(neodesk --get-id 2>/dev/null | tail -n1)\"
    update; echo \"update_exit=\$?\"; echo \"new=\$(have)\"; echo \"program=\$(neodesk --version 2>/dev/null | tail -n1)\"; echo \"new_id=\$(neodesk --get-id 2>/dev/null | tail -n1)\"; echo \"marker=\$(neodesk --option rename-test-marker 2>/dev/null | tail -n1)\") 2>&1" > "$log" 2>&1
}
get() { sed -n "s/^$2=//p" "$1" | tail -n 1; }
for old in "$@"; do one ubuntu:24.04 "$old" "$deb" & one debian:12 "$old" "$deb" & one fedora:41 "$old" "$dnf" & one opensuse/leap:15.6 "$old" "$suse" & done; wait
check() { if [ "$2" = "$3" ] && [ -n "$2" ]; then pass=$((pass+1)); printf 'PASS\t%s\t%s\n' "$1" "$2"; else failed=$((failed+1)); printf 'FAIL\t%s\t%s, expected %s\n' "$1" "$2" "$3"; fi; }
for old in "$@"; do for s in ubuntu_24.04 debian_12 fedora_41 opensuse_leap_15.6; do
  f="$out/$s-$old" before=$failed; w="$s $(uname -m) from $old"
  check "$w: the old version comes from the repository" "$(get "$f" old)" "$old"; check "$w: the update ends without an error" "$(get "$f" update_exit)" 0
  check "$w: the new package is installed" "$(get "$f" new)" "$NEW"; check "$w: the program is the new version" "$(get "$f" program)" "$NEW"
  check "$w: the same ID" "$(get "$f" new_id)" "$(get "$f" old_id)"; check "$w: a setting is kept" "$(get "$f" marker)" kept
  [ $failed = $before ] || { echo "--- $s $old"; tail -n 25 "$f" | cut -c1-300; }
done; done
echo "$pass passed, $failed failed"; [ $failed = 0 ]
