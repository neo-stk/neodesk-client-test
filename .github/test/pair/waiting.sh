# waiting: the Linux computer (1.6.0, which takes every clipboard it is sent)
# calls Windows without a password. Until the person there allows it nothing
# they copy reaches the caller, whatever switches they touch in the window that
# asks (neo-stk/neodesk#1143). With 1.6.0 on Windows the checks after a switch
# have to see the opposite, which shows that they can tell the difference.
guard(){ # $1 what the caller has, $2 what the person copied, $3 the check
 if [ "$WINDOWS_IS" = old ]; then [ "$1" = "$2" ] && rec "PASS $3: not in the version before" || rec "FAIL $3: not in the version before: got [$1]"; else eq "$1" own "$3"; fi; }
# The window that asks has no title to find it by, but the runner's screen is
# always 1024x768 and the window in its corner. That a place is still right
# shows in the run with 1.6.0 and in the last check
KEYBOARD='977 455' CLIPBOARD='977 490' ALLOW='916 537'
at(){ w press $1 $2; sleep 1.5; }
lput own; w nd password $P >/dev/null
bgl "neodesk --connect $WID"; sleep 16; win_in waiting
shot waiting-asks
eq "$(lget)" own "waiting: the caller's own clipboard is untouched"
wput one; sleep 4; eq "$(lget)" own "waiting: what the person copies stays here"
at $CLIPBOARD; shot waiting-clipboard-off; at $CLIPBOARD; wput two; sleep 4; guard "$(lget)" two "waiting: also after the clipboard switch was turned off and on"
at $KEYBOARD; at $KEYBOARD; wput three; sleep 4; guard "$(lget)" three "waiting: also after the keyboard switch was turned off and on"
shot waiting-before-allow; at $ALLOW; sleep 8; wput four; sleep 5; eq "$(lget)" four "waiting: once allowed the caller gets what the person copies"
shot waiting-allowed; lend
