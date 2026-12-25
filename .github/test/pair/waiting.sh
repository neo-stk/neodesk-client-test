# waiting: the Linux computer (1.6.0, which takes every clipboard it is sent)
# calls Windows without a password. Until the person there allows it nothing
# they copy reaches the caller, whatever switches they touch in the window that
# asks (neo-stk/neodesk#1143). With 1.6.0 on Windows the checks after a switch
# have to see the opposite, which shows that they can tell the difference.
A='NeoDesk Desktop'
guard(){ # $1 what the caller has, $2 what the person copied, $3 the check
 if [ "$WINDOWS_IS" = old ]; then [ "$1" = "$2" ] && rec "PASS $3: not in the version before" || rec "FAIL $3: not in the version before: got [$1]"; else eq "$1" own "$3"; fi; }
# the window is 380 wide; places are from its corner, as on Linux
at(){ rec "INFO $(ui -Action clickat -Title "$A" -X "$1" -Y "$2" | head -1)"; sleep 1.5; }
lput own; w nd password $P >/dev/null
bgl "neodesk --connect $WID"; sleep 16; win_in waiting
ui -Action dump -Title "$A" > $O/waiting-window.txt; rec "INFO $(head -1 $O/waiting-window.txt)"; shot waiting-asks
eq "$(lget)" own "waiting: the caller's own clipboard is untouched"
wput one; sleep 4; eq "$(lget)" own "waiting: what the person copies stays here"
at 341 472; shot waiting-clipboard-off; at 341 472; wput two; sleep 4; guard "$(lget)" two "waiting: also after the clipboard switch was turned off and on"
at 341 434; at 341 434; wput three; sleep 4; guard "$(lget)" three "waiting: also after the keyboard switch was turned off and on"
shot waiting-before-allow; at 276 545; sleep 8; wput four; sleep 5; eq "$(lget)" four "waiting: once allowed the caller gets what the person copies"
shot waiting-allowed; lend
