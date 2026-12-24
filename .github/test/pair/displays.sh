# virtual displays: from Linux, with and without the keyboard permission
# menu <more x> <height of Display>: opens More, Display, Virtual display; its row then has - at 785 and + at 834, moved like More
menu(){ MOREX=$1; more $2 hover; sleep 1.5; x 'xdotool mousemove_relative 260 0; sleep .3; xdotool mousemove_relative 0 '${3:-240}'; sleep 1.5'; }
vclick(){ x "eval \$(xdotool getmouselocation --shell); xdotool mousemove $(($1+MOREX-812)) \$Y; sleep .4; xdotool click 1"; }
n(){ w screens | wc -w; }
vin(){ for _ in 1 2 3; do bgl "neodesk --connect $WID --password $P"; sleep 13; [ -n "$(x 'xdotool search --onlyvisible --name "Remote control"' 2>/dev/null)" ] && break; lend; sleep 4; done; win_in "virtual display $1"; }
n0=$(n); vin allowed; menu 812 299; shot vd-allowed; vclick 834; sleep 9; n1=$(n)
[ $n1 = $((n0+1)) ] && rec "PASS virtual display with the permission: + adds one, $(w screens)" || rec "FAIL virtual display with the permission: $n0 screens, then $n1"
menu 852 299; shot vd-minus; vclick 785; sleep 9; n2=$(n); shot vd-after
[ $n2 = $n0 ] && rec "PASS virtual display with the permission: - takes it away" || rec "FAIL virtual display with the permission: still $n2 screens after -"
lend; sleep 5; w opt enable-keyboard N; n0=$(n); vin refused; M=$([ $n0 -gt 1 ] && echo 787 || echo 747); n1=$n0
# without the permission there is no Resolution entry; the + is at 740 then
for at in 740; do menu $M 267 208; shot vd-refused-$at; x "eval \$(xdotool getmouselocation --shell); xdotool mousemove $at \$Y; sleep .4; xdotool click 1"; sleep 8; n1=$(n); shot vd-refused-$at-after; [ $n1 = $n0 ] || break; x 'xdotool key Escape Escape'; sleep 1; done
[ $n1 = $n0 ] && rec "PASS virtual display without the permission: $n0 screens before and after" || rec "FAIL virtual display without the permission: $n0 screens, then $n1"
lend; w opt enable-keyboard Y
