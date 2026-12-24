#!/bin/bash
# the Linux computer: packages, the app, a screen, the server
export DEBIAN_FRONTEND=noninteractive; T=/mnt/c/t
apt-get update -qq >/dev/null; apt-get install -y -qq --no-install-recommends xvfb openbox xdotool xclip dbus-x11 imagemagick x11-utils x11-xserver-utils xterm fuse3 python3 curl iproute2 file desktop-file-utils >/dev/null 2>&1
apt-get install -y -qq --no-install-recommends $T/linux.deb >/tmp/deb.log 2>&1 || tail -5 /tmp/deb.log; dpkg-query -W neodesk
# Lowercase and digits: typed with Shift, a character gets lost now and then on a slow machine
head -c 40 /dev/urandom | base64 | tr -dc a-z0-9 | head -c 16 > $T/pass
id lab >/dev/null 2>&1 || useradd -m -u 1001 -s /bin/bash lab
cp $T/wl/loginctl /usr/bin/loginctl 2>/dev/null; chmod 755 /usr/bin/loginctl
install -d -o lab -m 700 /run/user/1001; mkdir -p /srv/nd; cp $T/server /srv/nd/server; chmod 755 /srv/nd/server
IP=$(ip -4 -o addr show eth0 scope global | grep -oE 'inet [0-9.]+' | head -1 | cut -d' ' -f2); echo "$IP" > $T/ip
cd /srv/nd; (umask 077; echo "$(head -c 12 /dev/urandom | base64 | tr -dc A-Za-z0-9)-a1" > admin); TRUST_PROXY=on HOST=0.0.0.0 ENROLLMENT_MODE=open setsid nohup ./server -init-admin-pass "$(cat admin)" -db db.sqlite3 -key-file id_ed25519 -relay-servers $IP > $T/out/server.log 2>&1 &
setsid nohup Xvfb :0 -screen 0 1280x800x24 >/tmp/xvfb.log 2>&1 &
sleep 2; su lab -c 'export DISPLAY=:0 XDG_RUNTIME_DIR=/run/user/1001; cd; dbus-launch --sh-syntax > ~/bus; . ~/bus; setsid nohup openbox >/tmp/ob.log 2>&1 & sleep 1; DISPLAY=:0 xsetroot -solid "#335577"'
sleep 5; find /srv/nd -name id_ed25519.pub | head -1 | xargs cat > $T/key; ls /srv/nd
mkdir -p /run/user/0; su lab -c 'DISPLAY=:0 xhost +local:' >/dev/null
