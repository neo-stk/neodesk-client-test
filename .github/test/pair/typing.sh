# which way of typing reaches the password field of the tunnel window on Windows
printf "port_forwards = [[18080, \"\", 8080]]\n[info]\nplatform = 'Linux'\n" > $T/pf.toml; w peer $LID 'C:\t\pf.toml'; w receiver-end; cd $T
wbg start2 port-forward $LID; sleep 14; (timeout 70 curl.exe -s -m 60 http://127.0.0.1:18080/ </dev/null >/dev/null 2>&1 &); sleep 8
w probe $LID abc123XYZ | while read -r l; do rec "INFO $l"; done
t=$(w field $LID | tail -1); ui -Action dump -Title "$t" > $O/dump-typing.txt; rec "INFO the field: $(grep -P '^42\t' $O/dump-typing.txt | tr '\t\n' ' |' | cut -c1-300)"; wend; cd /
