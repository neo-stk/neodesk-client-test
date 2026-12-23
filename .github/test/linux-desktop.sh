#!/bin/bash
# A desktop session on a Linux runner (test repo only), for the parts that
# need NeoDesk Desktop as it runs for a person: LightDM on seat0 with Xorg's
# dummy driver signs the test account in by itself, so logind has an active
# graphical session and NeoDesk's service starts --server in it.
#   linux-desktop.sh up <account>        installs it, makes the account, signs it in
#   linux-desktop.sh greeter <account>   shows the login screen next to its session
#   linux-desktop.sh back <account>      goes back to its session
#   linux-desktop.sh sessions            logind's sessions, one per line
set -euo pipefail
trap 'echo "line $LINENO: $BASH_COMMAND: exit $?" >&2' ERR
sessions() {
  for s in $(loginctl --no-legend list-sessions | awk '{print $1}'); do
    loginctl show-session "$s" -p Id -p Name -p Type -p Class -p Active -p Seat -p Display | sort | tr '\n' ' '; echo
  done
}
# The active session of seat0 is of this class and account
wait_active() {
  for _ in $(seq 1 30); do
    if sessions 2>/dev/null | awk -v c="Class=$1 " -v n="Name=$2 " 'index($0, "Seat=seat0 ") && index($0, "Active=yes ") && index($0, c) && index($0, n) { found = 1 } END { exit !found }'; then return 0; fi
    sleep 1
  done
  echo "no active $1 session of $2; logind has:" >&2; sessions >&2; return 1
}
case "$1" in
  up)
    sudo apt-get update -qq >/dev/null
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends lightdm lightdm-gtk-greeter \
      xserver-xorg-core xserver-xorg-video-dummy xserver-xorg-input-libinput openbox x11-xserver-utils dbus-x11 imagemagick >/dev/null
    sudo mkdir -p /etc/X11/xorg.conf.d /etc/lightdm/lightdm.conf.d /var/tmp/ndskel
    sudo tee /etc/X11/xorg.conf.d/10-nd-dummy.conf >/dev/null <<'X'
Section "Device"
  Identifier "dummy"
  Driver "dummy"
  VideoRam 65536
EndSection
Section "Monitor"
  Identifier "monitor"
  HorizSync 5-1000
  VertRefresh 5-200
EndSection
Section "Screen"
  Identifier "screen"
  Device "dummy"
  Monitor "monitor"
  DefaultDepth 24
  SubSection "Display"
    Depth 24
    Modes "1280x800"
    Virtual 1280 800
  EndSubSection
EndSection
X
    sudo tee /etc/lightdm/lightdm.conf.d/50-nd.conf >/dev/null <<X
[LightDM]
logind-check-graphical=false
[Seat:*]
autologin-user=$2
autologin-user-timeout=0
user-session=openbox
greeter-session=lightdm-gtk-greeter
X
    # The runner image names the runner's own settings folder for every
    # account there, which the person can't write
    grep '^XDG_' /etc/environment || true
    sudo sed -i '/^XDG_/d' /etc/environment
    # An empty home: the runner image's /etc/skel is nearly 1 GB of tools
    id "$2" >/dev/null 2>&1 || sudo useradd -m -k /var/tmp/ndskel -s /bin/bash "$2"
    sudo systemctl restart lightdm
    wait_active user "$2"
    # Many colours, so a picture in the Viewer is told from an empty one
    convert -size 1280x800 plasma:fractal /var/tmp/ndroot.png
    # (display paints the root window and exits with 1)
    sudo -u "$2" env DISPLAY=:0 XAUTHORITY="/home/$2/.Xauthority" display -window root /var/tmp/ndroot.png || true
    ;;
  greeter)
    sudo -u "$2" env XDG_SEAT_PATH=/org/freedesktop/DisplayManager/Seat0 dm-tool switch-to-greeter
    wait_active greeter lightdm
    ;;
  back)
    sudo loginctl activate "$(sessions | grep 'Class=user' | grep "Name=$2" | grep -o 'Id=[^ ]*' | cut -d= -f2 | head -n1)"
    wait_active user "$2"
    ;;
  sessions) sessions ;;
esac
