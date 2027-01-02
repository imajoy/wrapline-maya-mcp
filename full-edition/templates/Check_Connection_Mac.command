#!/bin/bash
# Wrapline MCP for Maya - connection check (macOS). Reads only; changes nothing and sends nothing.
INSTALL="$HOME/Library/Application Support/Wrapline/MayaMCP"
PREFS="$HOME/Library/Preferences/Autodesk/maya"
CLAUDE="$HOME/Library/Application Support/Claude"
CFG="${CODEX_HOME:-$HOME/.codex}/config.toml"
OUT="$HOME/Desktop/Wrapline_Check_Result.txt"
FIX=()
: > "$OUT" 2>/dev/null || { OUT="${TMPDIR:-/tmp}/Wrapline_Check_Result.txt"; : > "$OUT"; }
line() { printf '%s\n' "$1" | tee -a "$OUT"; }
ok() { line "  [OK]       $1"; }
info() { line "  [info]     $1"; }
bad() { line "  [PROBLEM]  $1"; FIX+=("$2"); }
line "Wrapline MCP for Maya - connection check"
line "Date: $(date '+%Y-%m-%d %H:%M')"
line "macOS $(sw_vers -productVersion 2>/dev/null), computer: $(hostname -s 2>/dev/null)"
line "Send this file to Wrapline support. It contains no passwords and no scene or project data."
line ""; line "1. The Wrapline tool on this computer"
SERVER="$INSTALL/server/index.js"; NODE="$INSTALL/node/bin/node"; SV=""
if [ -f "$SERVER" ]; then SV="$(sed -n 's/.*version: "\([0-9.]*\)" }.*/\1/p' "$SERVER" | head -1)"; ok "Tool folder found, chat side version: ${SV:-unknown}"
else bad "The Wrapline tool folder is missing on THIS computer." "Run 1_START_HERE_Mac.command from the download on this computer."; fi
[ -x "$NODE" ] || NODE="$(command -v node)"
if [ -n "$NODE" ]; then ok "Node.js found ($("$NODE" --version))"; else bad "The small helper program is missing." "Run 1_START_HERE_Mac.command again."; fi
line ""; line "2. ChatGPT"
if [ -d /Applications/ChatGPT.app ]; then
  ok "ChatGPT desktop app is installed, version $(defaults read /Applications/ChatGPT.app/Contents/Info CFBundleShortVersionString 2>/dev/null)."
  if grep -q 'mcp_servers\.wrapline_maya' "$CFG" 2>/dev/null; then ok "ChatGPT settings file has the Wrapline entry."
  else bad "ChatGPT has no Wrapline entry on this computer." "Run 1_START_HERE_Mac.command on this computer, then quit ChatGPT completely and open it again."; fi
else info "ChatGPT desktop app not found. Ignore this if this person only uses Claude."; fi
line ""; line "3. Claude"
if [ -d "$CLAUDE" ]; then
  if [ -f "$CLAUDE/Claude Extensions/maya-bridge/manifest.json" ] || grep -q wrapline "$CLAUDE/claude_desktop_config.json" 2>/dev/null; then ok "Claude has the Wrapline tool."
  else bad "Claude is installed but has no Wrapline tool." "Run 1_START_HERE_Mac.command, then quit Claude completely and open it again."; fi
else info "Claude desktop app not found. Ignore this if this person only uses ChatGPT."; fi
AG="$HOME/.gemini/config/mcp_config.json"; AGOLD="$HOME/.gemini/antigravity"
if [ -f "$AG" ] || [ -d "$AGOLD" ] || [ -d /Applications/Antigravity.app ]; then
  line ""; line "Antigravity"
  if grep -q '"wrapline_maya"' "$AG" "$AGOLD/mcp_config.json" 2>/dev/null; then ok "Antigravity has the Wrapline entry."
  else bad "Antigravity is installed but has no Wrapline entry." "Run 1_START_HERE_Mac.command, then quit Antigravity and open it again."; fi
fi
if [ -d "${DSH_HOME:-$HOME/.dsh}" ] || [ -d "/Applications/DeepSeek Harness.app" ]; then
  line ""; line "DeepSeek"
  if grep -q 'wrapline-maya' "${DSH_HOME:-$HOME/.dsh}/cordis.patch.yml" 2>/dev/null; then ok "DeepSeek has the Wrapline entry."
  else bad "DeepSeek is installed but has no Wrapline entry." "Run 1_START_HERE_Mac.command, then start a new chat in DeepSeek."; fi
fi
if [ -d "$HOME/.config/opencode" ] || [ -d /Applications/OpenCode.app ]; then
  line ""; line "OpenCode"
  if grep -q '"wrapline_maya"' "$HOME/.config/opencode/opencode.json" "$HOME/.config/opencode/opencode.jsonc" 2>/dev/null; then ok "OpenCode has the Wrapline entry."
  else bad "OpenCode is installed but has no Wrapline entry." "Run 1_START_HERE_Mac.command, then start a new chat in OpenCode."; fi
fi
line ""; line "4. Maya and the bridge"
MV=""
for f in "$PREFS"/20[0-9][0-9]/plug-ins/claude_bridge.py; do
  [ -f "$f" ] || continue
  MV="$(sed -n 's/^VERSION = "\([0-9.]*\)".*/\1/p' "$f" | head -1)"; ok "Maya plug-in installed in $(basename "$(dirname "$(dirname "$f")")"), version $MV"
done
[ -n "$MV" ] || bad "The Wrapline plug-in is not installed in Maya." "Run 1_START_HERE_Mac.command."
[ -n "$SV" ] && [ -n "$MV" ] && [ "$SV" != "$MV" ] && bad "Chat side is $SV but Maya side is $MV." "Run 1_START_HERE_Mac.command again, then restart Maya and the chat app."
if pgrep -xi maya >/dev/null || pgrep -f 'Maya.app' >/dev/null; then ok "Maya is open."; else bad "Maya is not open." "Open Maya."; fi
if lsof -nP -iTCP:7007-7016 -sTCP:LISTEN >/dev/null 2>&1; then ok "The bridge is ON."; else bad "The bridge is OFF." "In Maya choose Wrapline MCP > Start bridge (the dot turns green)."; fi
line ""; line "5. Test the whole chain (acts like ChatGPT)"
if [ -f "$SERVER" ] && [ -n "$NODE" ]; then
  RES="$( { printf '%s\n%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"codex-mcp-client","version":"1"}}}' '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"maya_status","arguments":{}}}'; sleep 6; } | env -u WRAPLINE_CLIENT "$NODE" "$SERVER" 2>&1 )"
  case "$RES" in
    *bridge_version*) ok "The tool answered from Maya. ChatGPT and Claude CAN reach Maya from this computer." ;;
    *ECONNREFUSED*) bad "The tool works but Maya does not answer." "Open Maya and click Wrapline MCP > Start bridge." ;;
    *) bad "The tool gave no usable answer." "Run 1_START_HERE_Mac.command again and send this file to support." ;;
  esac
else info "Skipped, because something above is missing."; fi
line ""; line "RESULT"
if [ ${#FIX[@]} -eq 0 ]; then
  line "  Everything on this computer is correct."
  line "  If ChatGPT still says \"not connected\": use the desktop app (not the website), look in Settings > Plugins for wrapline_maya"
  line "  (missing or off means that account or workspace may not allow local tools), then start a new chat and say: check Maya."
else line "  Do these, in this order:"; n=1; for x in "${FIX[@]}"; do line "  $n. $x"; n=$((n+1)); done; fi
echo; echo "  REPORT SAVED: $OUT"; open -R "$OUT" 2>/dev/null
[ -t 0 ] && read -n 1 -s -r -p "Press any key to close."
exit 0
