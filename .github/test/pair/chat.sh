# Typing in the bar's chat on the controlled Windows computer
# (neo-stk/neodesk-client#517). Linux calls, so Windows is the controlled
# side and shows the session bar. Its Chat tab must take typed text and
# send it to the caller; a second, off-screen copy of the chat field used
# to hold the keyboard, so the bar's own field took nothing.
bgl "neodesk --connect $WID --password $P"; sleep 14; win_in "chat: Linux to Windows"; shot chat-session
# the connection window's title, among the neodesk windows on Windows
powershell.exe -NoProfile -Command "Get-Process neodesk | ForEach-Object MainWindowTitle" </dev/null 2>/dev/null | tr -d '\r' | grep -v '^$' > $O/chat-titles.txt
t=$(head -n1 $O/chat-titles.txt); rec "INFO chat: windows [$(paste -sd'|' $O/chat-titles.txt)]"
m="ndchat$RANDOM$RANDOM"
ui -Action dump -Title "$t" > $O/chat-dump-bar.txt
# open the Chat tab on the bar
ui -Action click -Title "$t" -Name 'Chat*' | tee -a $O/chat-ui.txt; sleep 2; shot chat-open
ui -Action dump -Title "$t" > $O/chat-dump-open.txt
# click into the field and type the marker; fall back to a point in the row
if ui -Action type -Title "$t" -Name 'Write a message*' -Text "$m" | tee -a $O/chat-ui.txt | grep -q '^TYPED'; then :; else
  ui -Action clickat -Title "$t" -X 0.5 -Y 430 | tee -a $O/chat-ui.txt; sleep 1
  ui -Action text -Title "$t" -Text "$m" | tee -a $O/chat-ui.txt
fi
sleep 1; shot chat-typed
# send it, then read the window back: the typed text is in the chat only if
# the field took it
ui -Action click -Title "$t" -Name 'Send' | tee -a $O/chat-ui.txt; sleep 2; shot chat-sent
ui -Action dump -Title "$t" > $O/chat-dump-sent.txt
if grep -qF "$m" $O/chat-dump-sent.txt; then rec "PASS chat: the bar's chat on Windows takes typed text and sends it"; else rec "FAIL chat: the bar's chat on Windows took no typed text"; sed -n '1,80p' $O/chat-dump-sent.txt >> $O/results.txt; fi
lend
