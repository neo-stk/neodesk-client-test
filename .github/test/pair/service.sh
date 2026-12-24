# NeoDesk Headless on Windows, called from the Linux computer through the server: terminal and files over https and http
apt-get install -y -qq --no-install-recommends tesseract-ocr openssl ca-certificates >/dev/null 2>&1
cd /srv/nd; openssl req -x509 -newkey rsa:2048 -nodes -days 2 -keyout ca.key -out ca.crt -subj "/CN=pair CA" >/dev/null 2>&1; openssl req -newkey rsa:2048 -nodes -keyout front.key -out front.csr -subj "/CN=console.lab" >/dev/null 2>&1
printf 'subjectAltName=DNS:console.lab\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n' > ext; openssl x509 -req -in front.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 2 -extfile ext -out front.crt >/dev/null 2>&1
cp ca.crt /usr/local/share/ca-certificates/pair.crt; update-ca-certificates >/dev/null 2>&1; echo "127.0.0.1 console.lab" >> /etc/hosts; cp ca.crt $T/ca.crt; (setsid nohup python3 -u $T/wl/front.py >/tmp/front.log 2>&1 &); f=$(w trust-front $IP | tail -1); echo "$f" >> $O/opts.txt; [[ $f =~ [1-5][0-9][0-9]$ ]] || { rec "FAIL Windows does not reach the https address [$f]"; cat /tmp/front.log; return; }
# The options go to the service that runs, so it starts first
bgl 'neodesk --server >/tmp/server.log 2>&1'; for _ in $(seq 30); do [[ "$(nd --get-id)" =~ ^[0-9]{6,}$ ]] && break; sleep 1; done
for o in "custom-rendezvous-server $IP" "relay-server $IP" "key $K" "api-server https://console.lab" "allow-auto-update N"; do nd --option $o; got=$(nd --option ${o%% *}); echo "linux ${o%% *}=$got" >> $O/opts.txt; [ "$got" = "${o#* }" ] || { rec "FAIL the caller's ${o%% *} is [$got]"; return; }; done; sleep 6; LID=$(nd --get-id)
python3 $T/wl/api.py login $LID "$(ls -d /home/lab/.config/*eo[dD]esk* | head -1)/NeoDesk Desktop_local.toml"; chown -R lab:lab /home/lab/.config
python3 $T/wl/api.py token > $T/token.txt; w service-join 'C:\t\token.txt' $IP "$K" "http://$IP:21114" | tee -a $O/opts.txt; rm -f $T/token.txt; sleep 10; WID=$(w service-id); rec "INFO Linux $LID, Windows $WID, $(w service-version)"
[[ $WID =~ ^[0-9]{6,}$ ]] && rec "PASS the service is installed and has joined" || { rec "FAIL the service has no ID"; return; }
sees(){ x 'convert /tmp/s.png -colorspace Gray -resize 300% -threshold 60% /tmp/b.png; tesseract /tmp/b.png - --psm 11 2>/dev/null; convert /tmp/s.png -colorspace Gray -normalize -resize 250% /tmp/b.png; tesseract /tmp/b.png - --psm 11 2>/dev/null' | tr '\n' ' ' | grep -qiE "$1"; }; snap(){ x 'import -window root /tmp/s.png'; cp /tmp/s.png "$O/service-$1.png"; }
# call <name> <in or refused> [password]
call(){ local pw=; [ -z "$3" ] || pw="--password $3"; lend; rm -f $T/proof.txt; bgl "neodesk --terminal $WID --relay $pw"; sleep 13; snap "$1-terminal"
 x "printf 'whoami > C:\\\\t\\\\proof.txt' | xclip -selection clipboard; w=\$(xdotool search --onlyvisible --name $WID | tail -1); xdotool windowactivate \$w; xdotool mousemove 500 400 click 1; sleep .4; xdotool key ctrl+shift+v; sleep .8; xdotool key Return" >/dev/null 2>&1; sleep 3
 local who; who=$(tr -d '\000\r\n\377\376' < $T/proof.txt 2>/dev/null)
 if [ $2 = in ]; then case "$who" in *runneradmin) rec "PASS $1: the terminal runs as the account it was joined with";; *) rec "FAIL $1: no terminal: [$who]"; ok=;; esac
 else [ -z "$who" ] && sees 'a shell here.{1,4}the server is not reached' && rec "PASS $1: no terminal, and the caller reads why" || rec "FAIL $1: the terminal [$who]"; fi
 lend; bgl "neodesk --file-transfer $WID --relay $pw"; sleep 13; snap "$1-files"
 if [ $2 = in ]; then sees 'Users|signed in on the other' && rec "PASS $1: the files open" || rec "FAIL $1: no files"
 else sees 'the files here.{1,4}the server is not reached' && ! sees 'Users|signed in on the other' && rec "PASS $1: no files, and the caller reads why" || rec "FAIL $1: the files"; fi; lend; }
w service-password $P >/dev/null; sleep 3; call "http without a password" refused; call "http with the password" in $P
python3 $T/wl/api.py token > $T/token.txt; a=$(w service-rejoin 'C:\t\token.txt' $IP "$K" https://console.lab); rm -f $T/token.txt; echo "$a" >> $O/opts.txt; [[ $a == *"service api: https://console.lab"* ]] && rec "PASS joined again, the service uses the https address" || { rec "FAIL the service does not use the https address: $(echo "$a" | tail -1)"; return; }; sleep 8
# The server vouches once it has a signed heartbeat of the service
for _ in $(seq 12); do lend; bgl "neodesk --terminal $WID --relay"; sleep 11; x 'import -window root /tmp/s.png'; sees 'know this computer|Sign-in error' || break; lend; sleep 10; done
call "https, signed in" in; call "https with the password" in $P; w service-log | tail -40 > $O/service-log.txt; grep caller /tmp/front.log | sort | uniq -c > $O/answers.txt; cd /
