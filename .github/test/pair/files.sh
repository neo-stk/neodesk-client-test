# file transfer past files that can't be opened, and with hidden ones (neodesk-client#400, #401)
# recv <n>: as the Linux caller, takes the entry in row n of the Windows folder; send <n> the other way round
fopen(){ bgl "neodesk --file-transfer $WID --password $P"; sleep 11; }
# at <x> <y>: a click in the file window, counted from its corner
at(){ x "w=\$(xdotool search --onlyvisible --name 'File transfer' | tail -1); eval \$(xdotool getwindowgeometry --shell \$w); xdotool mousemove \$((X+$1)) \$((Y+$2)); sleep .3; xdotool click 1"; }
recv(){ at 680 $((266+30*($1-1))); sleep .8; at 555 204; }
send(){ at 200 $((266+30*($1-1))); sleep .8; at 428 204; }
# Linux runs the file transfer here (fopen), so its app decides whether the
# hidden files come along.
H=/mnt/c/Users/runneradmin; lnew=; [ "$LINUX_IS" = new ] && lnew=1
rm -rf "$H/!in" "/home/lab/!in" "$H/!dl" "/home/lab/!dl"; files "$H/!in"; rm "$H/!in/  führend.txt"; echo offen > "$H/!in/offen.txt"; echo zu > "$H/!in/gesperrt.txt"
want=$(ltree "$H/!in"); wbg hold 'C:\Users\runneradmin\!in\gesperrt.txt' 45; sleep 5
fopen; recv 1; sleep 12; shot files-locked; got=$(ltree "/home/lab/!in"); lend
if [ -n "$lnew" ]; then eq "$got" "$(echo "$want" | grep -v gesperrt)" "a folder with a locked file arrives without that file, hidden files included"
else rec "INFO with an old Linux app a folder with a locked file gives: $(echo "$got" | tr '\n' ' ' | cut -c1-300)"; fi
find "/home/lab/!in" -name '*.download' | grep -q . && rec "FAIL half a file is left over" || rec "PASS no half file is left over"
sleep 25; rm -rf "/home/lab/!in"; fopen; recv 1; sleep 12; shot files-open; got=$(ltree "/home/lab/!in"); lend
if [ -n "$lnew" ]; then eq "$got" "$want" "the same folder arrives complete once the file is free"; else eq "$(echo "$got" | grep -v '/\.')" "$(echo "$want" | grep -v '/\.')" "the same folder arrives once the file is free"; fi
# an upload over a file that is in use: an error, and the old file stays
rm -rf "$H/!up.txt" "/home/lab/!in"; echo alt > "$H/!up.txt"; echo neu > "/home/lab/!up.txt"; chown lab:lab "/home/lab/!up.txt"; wbg hold 'C:\Users\runneradmin\!up.txt' 60; sleep 5
n=$(ls -A1p /home/lab | grep -v '^\.' | grep -c '/$'); fopen; send $((n+1)); sleep 8; shot upload-in-use-asked; x 'xdotool key Return'; sleep 8; shot upload-in-use; lend; sleep 45
eq "$(cat "$H/!up.txt")" alt "an upload over a file in use leaves the old file"
ls -A "$H" | grep -F '!up.txt.' | grep -q . && rec "FAIL the upload leaves its temporary file: $(ls -A "$H" | grep -F '!up.txt.')" || rec "PASS the upload leaves no temporary file"
rm -f "$H/!up.txt" "/home/lab/!up.txt"; rm -rf "$H/!in"
