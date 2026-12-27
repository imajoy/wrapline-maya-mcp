#!/bin/bash
FAIL=0; check(){ if eval "$2"; then echo "PASS  $1"; else echo "FAIL  $1"; FAIL=$((FAIL+1)); fi; }
R="$PWD"; mkdir -p dl && (cd dl && unzip -q -o ../full-edition/dist/Wrapline_MCP_for_Maya_Mac.zip); A="$(ls -d dl/*/ | head -1)app"; S="$R/${A#./}/setup.sh"; chmod +x "$S"
export WRAPLINE_APPS_DIR=/tmp/apps WRAPLINE_MAYA_WAIT=3; MP="$HOME/Library/Preferences/Autodesk/maya/2023"; CD="$HOME/Library/Application Support/Claude"
mkdir -p "$MP/scripts" "$CD"; echo '{"mcpServers":{"other":{"command":"x"}},"keep":1}' > "$CD/claude_desktop_config.json"
cat > /tmp/f.c <<'C'
#include <signal.h>
#include <unistd.h>
#include <stdlib.h>
int main(){ if(getenv("FAKE_HARD")) signal(SIGTERM,SIG_IGN); for(;;) sleep(1); }
C
mk(){ mkdir -p "/tmp/apps/$1.app/Contents/$2"; cc -o "/tmp/apps/$1.app/Contents/$2/$3" /tmp/f.c; cat > "/tmp/apps/$1.app/Contents/Info.plist" <<P
<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>CFBundleExecutable</key><string>$3</string><key>CFBundleIdentifier</key><string>test.wl.$1</string><key>CFBundleName</key><string>$1</string><key>CFBundlePackageType</key><string>APPL</string></dict></plist>
P
}
mk Claude MacOS Claude; mk ChatGPT MacOS ChatGPT; mk Maya bin maya; cp /tmp/apps/Claude.app/Contents/MacOS/Claude /tmp/claude
pid(){ pgrep -f "/tmp/apps/$1.app/" | head -1; }
up(){ [ -n "$(pid Claude)" ] || /tmp/apps/Claude.app/Contents/MacOS/Claude & [ -n "$(pid ChatGPT)" ] || FAKE_HARD=1 /tmp/apps/ChatGPT.app/Contents/MacOS/ChatGPT & [ -n "$(pid Maya)" ] || /tmp/apps/Maya.app/Contents/bin/maya & pgrep -x claude >/dev/null || /tmp/claude & sleep 2; }
down(){ pkill -9 -f /tmp/apps/ ; sleep 1; }
run(){ printf "$1" | bash "$S" ${2:-} 2>&1 | tee /tmp/out.txt | grep -E "Open right|Closed|Still open|Opened|not running|Left open|finished|wrong|Could not|line [0-9]+:"; }
has(){ grep -qE "$1" /tmp/out.txt; }
echo "--- 1 first install, nothing open"; run '\n\n'
check "nothing running" "has 'are not running'"; check "setup finished" "has 'Setup finished'"; check "plug-in in Maya" "[ -f '$MP/plug-ins/claude_bridge.py' ]"; check "extension in Claude" "[ -f '$CD/Claude Extensions/maya-bridge/manifest.json' ]"; check "other settings kept" "grep -q '\"keep\": 1' '$CD/claude_desktop_config.json'"; check "no script errors" "! has 'line [0-9]+:'"
echo "--- 2 update, all open, Maya never closes"; up; C0=$(pid Claude); G0=$(pid ChatGPT); M0=$(pid Maya); check "stand-ins running" "[ -n '$C0' ] && [ -n '$G0' ] && [ -n '$M0' ]"
run '\ns\n\n'
check "names all three" "has 'Open right now: Maya, Claude and ChatGPT'"; check "old Claude really ended" "! kill -0 $C0 2>/dev/null"; check "old ChatGPT ended even when it resists" "! kill -0 $G0 2>/dev/null"; check "Maya NOT forced" "kill -0 $M0 2>/dev/null"; check "says Maya still open" "has 'Still open: Maya'"; check "says what closed" "has 'Closed: Claude and ChatGPT'"; check "opened again" "has 'Opened again' && sleep 3 && [ -n \"\$(pid Claude)\" ]"; check "other claude untouched" "pgrep -x claude >/dev/null"; check "no script errors" "! has 'line [0-9]+:'"
echo "--- 3 Maya closes by itself while waiting"; down; up; M0=$(pid Maya); ( sleep 5; kill $M0 ) & run '\n\n\n\n'; check "Maya reported closed" "has 'Closed: Maya'"
echo "--- 4 leave open"; down; up; C0=$(pid Claude); run 's\n\n'; check "nothing closed" "kill -0 $C0 2>/dev/null"; check "tells to quit Claude" "has 'press Cmd'"
echo "--- 5 server"; N="$HOME/Library/Application Support/Wrapline/MayaMCP"; O="$("$N/node/bin/node" qc/ask.js "$N/server/index.js")"; echo "$O"; check "server lists its tools" "echo \"\$O\" | grep -q 'tools 37'"; check "craft page" "echo \"\$O\" | grep -q 'modeling true'"
echo "--- 6 remove"; down; run '' --remove; check "removed" "[ ! -f '$MP/plug-ins/claude_bridge.py' ] && [ ! -d '$N' ]"
pkill -9 -x claude; [ $FAIL = 0 ] && echo "ALL PASSED" || { echo "$FAIL FAILED"; exit 1; }
