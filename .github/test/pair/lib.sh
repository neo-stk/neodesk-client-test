# x: root on the Linux computer's screen; xl: its person; w: Windows
T=/mnt/c/t O=/mnt/c/t/out P=$(cat /mnt/c/t/pass) IP=$(cat /mnt/c/t/ip); mkdir -p $O
LAB='export DISPLAY=:0 HOME=/home/lab XDG_RUNTIME_DIR=/run/user/1001 LIBGL_ALWAYS_SOFTWARE=1; cd; . ~/bus; export DBUS_SESSION_BUS_ADDRESS'
xl(){ timeout 60 su lab -c "$LAB; $*"; }
bgl(){ su lab -c "$LAB; setsid nohup bash -c '$(printf %s "$*" | sed "s/'/'\\\\''/g")' >/tmp/bg.log 2>&1 &"; }
x(){ xl "$@"; }
w(){ (cd /mnt/c/t; timeout 75 powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'C:\t\wl\w.ps1' "$@" </dev/null 2>&1 | tr -d '\r'); }
wbg(){ (cd /mnt/c/t; setsid nohup powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'C:\t\wl\w.ps1' "$@" </dev/null >/dev/null 2>&1 &); }
ui(){ (cd /mnt/c/t; timeout 60 powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'C:\t\ui.ps1' "$@" </dev/null 2>&1 | tr -d '\r'); }
nd(){ timeout 25 env DISPLAY=:0 LIBGL_ALWAYS_SOFTWARE=1 HOME=/root XDG_RUNTIME_DIR=/run/user/0 neodesk "$@" 2>/dev/null | tail -1; }
rec(){ echo "$*" | tee -a $O/results.txt; }
eq(){ [ "$1" = "$2" ] && rec "PASS $3" || rec "FAIL $3: got [$(echo "$1" | head -c 900)] expected [$(echo "$2" | head -c 900)]"; }
shot(){ x 'import -window root /tmp/s.png'; cp /tmp/s.png $O/$1-linux.png; w shot "C:\\t\\out\\$1-windows.png"; }
click(){ x "xdotool mousemove $1 $2; sleep .2; xdotool click 1"; }
# mainat <x> <y>: a click in the main app window, counted from its corner, so
# it lands wherever the window manager put the window (like at() in files.sh)
mainat(){ x "w=\$(xdotool search --onlyvisible --name '^NeoDesk Desktop\$' | tail -1); eval \$(xdotool getwindowgeometry --shell \$w); xdotool mousemove \$((X+$1)) \$((Y+$2)); sleep .3; xdotool click 1"; }
lput(){ printf %s "$1" >/tmp/clip.txt; chmod 644 /tmp/clip.txt; bgl 'xclip -selection clipboard -i /tmp/clip.txt'; }
lget(){ xl 'timeout 4 xclip -o -selection clipboard' 2>/dev/null; }
wput(){ printf %s "$1" >$T/c.txt; w clip-set 'C:\t\c.txt'; }
wget_(){ rm -f $T/g.txt; w clip-get 'C:\t\g.txt'; cat $T/g.txt; }
pic(){ convert "$1" -alpha off -depth 8 rgb:- 2>/dev/null | md5sum | cut -c1-32; }
ltree(){ (cd "$1" && find . -mindepth 1 | LC_ALL=C sort | while IFS= read -r f; do [ -d "$f" ] && echo "${f#.}/" || echo "${f#.} $(md5sum < "$f" | cut -c1-32)"; done) | LC_ALL=C sort; }
wtree(){ w tree "$1" 'C:\t\tree.txt' >/dev/null; sed 's/^\xef\xbb\xbf//; s/\r$//' $T/tree.txt | LC_ALL=C sort; }
files(){ mkdir -p "$1/leer" "$1/leer 2/noch einer leer" "$1/.versteckt" "$1/ü ö/tief"; echo eins >"$1/ü ö.txt"; echo zwei >"$1/  führend.txt"; echo drei >"$1/.punkt"; echo vier >"$1/.versteckt/.ä b"; echo fünf >"$1/ü ö/tief/..zwei punkte"; head -c 1500000 /dev/urandom >"$1/bild 1.bin"; : >"$1/leer.txt"; }
more(){ x "MOREX=$MOREX; w=\$(xdotool search --onlyvisible --name 'Remote control' | tail -1); xdotool windowraise \$w; eval \$(xdotool getwindowgeometry --shell \$w); o=\$((45-Y)); [ \$HEIGHT -ge 795 ] && o=86; xdotool mousemove 660 400; sleep .3; xdotool mousemove 670 \$((97-o)); sleep .4; xdotool click 1; sleep 1.2; xdotool mousemove \${MOREX:-812} \$((119-o)); sleep .3; xdotool click 1; sleep 1.2; xdotool mousemove \$((\${MOREX:-812}+17)) \$(($1-o)); sleep .4; [ -n '$2' ] || xdotool click 1"; }
# the called side runs its session window only while somebody is in
lin_in(){ for _ in $(seq 20); do pgrep -f -- 'neodesk.* --cm' >/dev/null && { rec "PASS $1: the session is open on Linux"; return; }; sleep 1; done; rec "FAIL $1: no session on Linux"; }
win_in(){ for _ in $(seq 6); do w procs | grep -q -- '--cm' && { rec "PASS $1: the session is open on Windows"; return; }; sleep 2; done; rec "FAIL $1: no session on Windows"; }
