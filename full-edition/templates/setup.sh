#!/bin/bash
# Wrapline MCP for Maya - one-click setup (macOS)
HERE="$(cd "$(dirname "$0")" && pwd)"
INSTALL="${WRAPLINE_INSTALL_DIR:-$HOME/Library/Application Support/Wrapline/MayaMCP}"
MAYA_PREFS="${WRAPLINE_MAYA_PREFS:-$HOME/Library/Preferences/Autodesk/maya}"
CLAUDE_DIR="${WRAPLINE_CLAUDE_DIR:-$HOME/Library/Application Support/Claude}"
CODEX_DIR="${WRAPLINE_CODEX_DIR:-${CODEX_HOME:-$HOME/.codex}}"
APPS="${WRAPLINE_APPS_DIR:-/Applications}"
NODE_VERSION="v22.24.0"
NODE="$INSTALL/node/bin/node"
SERVER="$INSTALL/server/index.js"
MARK_A='# >>> Wrapline MCP for Maya (do not edit) >>>'
MARK_B='# <<< Wrapline MCP for Maya <<<'
TODO=(); NOTES=()

say() { printf '%s\n' "$1"; }
fail() { echo; echo "Something went wrong: $1"; [ ${#WASOPEN[@]} -gt 0 ] && reopen_apps; echo "Write to support@wrapline.in with this message and we will help."; echo; [ -t 0 ] && read -n 1 -s -r -p "Press any key to close."; exit 1; }
prove() { cp "$1" "$2" && cmp -s "$1" "$2" || fail "This file could not be written completely: $2. Run this setup again."; }
# The apps that hold the old version in memory. Names and folders can be set for testing.
app_pids() { # $1 = Claude | ChatGPT | Maya | Cascadeur
  case "$1" in
    Cascadeur) pgrep -f "/Cascadeur[^/]*\.app/Contents/MacOS/" 2>/dev/null ;;
    Claude)  pgrep -f "$APPS/Claude\.app/Contents/MacOS/" 2>/dev/null ;;
    ChatGPT) pgrep -f "$APPS/(ChatGPT|Codex)\.app/Contents/MacOS/" 2>/dev/null ;;
    Maya)    pgrep -f "/maya20(2[2-9]|[3-9][0-9])/Maya\.app/Contents/(bin/maya|MacOS/)" 2>/dev/null ;;  # older ones never get the tool
  esac; }
is_open() { [ -n "$(app_pids "$1")" ]; }
wait_closed() { local n=0; while [ $n -lt "$2" ]; do is_open "$1" || return 0; sleep 1; n=$((n+1)); done; ! is_open "$1"; }
join_names() { local r=""; while [ $# -gt 0 ]; do if [ -z "$r" ]; then r="$1"; elif [ $# -eq 1 ]; then r="$r and $1"; else r="$r, $1"; fi; shift; done; printf '%s' "$r"; }
WASOPEN=(); STILLOPEN=(); CLOSED=(); MAYAS=()
was_open() { local x; for x in "${WASOPEN[@]}"; do [ "$x" = "$1" ] && return 0; done; return 1; }
still_open() { local x; for x in "${STILLOPEN[@]}"; do [ "$x" = "$1" ] && return 0; done; return 1; }
note_mayas() { # every open Maya: its app and, when the bridge was on there, the scene it holds
  local all pid cmd app f scene; all=" $(app_pids Maya | tr '\n' ' ')"; MAYAS=()
  for pid in $all; do
    case "$all" in *" $(ps -p "$pid" -o ppid= 2>/dev/null | tr -d ' ') "*) continue ;; esac  # a helper of a Maya that is in the list already
    cmd="$(ps -p "$pid" -o command= 2>/dev/null)"; app="${cmd%%/Contents/*}"; [ -d "$app" ] || continue
    scene=""
    for f in "$HOME"/.claude_maya_70??.json; do
      [ -f "$f" ] && [ -x "$NODE" ] && grep -q "\"pid\": ${pid}[,}]" "$f" && scene="$(F="$f" "$NODE" -e 'process.stdout.write(String(JSON.parse(require("fs").readFileSync(process.env.F,"utf8")).path||""))' 2>/dev/null)"
    done
    MAYAS+=("$pid|$app|$scene")
  done; }
quit_maya() { # asks like Cmd+Q, never forces: it may hold unsaved work. The Mac may ask once whether Terminal may do this
  local end=$(( $(date +%s) + ${WRAPLINE_MAYA_WAIT:-300} )) out job="" next=0 told=0 m
  out="$(mktemp)"
  say "  Maya is closing. If it asks to save your scene, answer there. If the Mac asks whether Terminal may control Maya, click OK."
  say "  The setup then goes on by itself."
  while is_open Maya && [ "$(date +%s)" -lt $end ]; do
    if { [ -z "$job" ] || ! kill -0 "$job" 2>/dev/null; } && [ "$(date +%s)" -ge $next ] && [ $told = 0 ]; then
      if [ -n "$job" ] && grep -q -e '-1743' "$out" 2>/dev/null; then
        told=1; say "  The Mac did not allow it. Please close Maya yourself (Cmd+Q in Maya). The setup waits and goes on by itself."; continue
      fi
      ( for m in "${MAYAS[@]}"; do kill -0 "${m%%|*}" 2>/dev/null && m="${m#*|}" && osascript -e "tell application \"${m%%|*}\" to quit"; done ) >"$out" 2>&1 & job=$!
      next=$(( $(date +%s) + ${WRAPLINE_ASK_AGAIN:-20} ))
    fi
    sleep 1
  done
  rm -f "$out"; }
CASCS=()
note_cascs() { # every open Cascadeur and, when its script server is on, the scene in front
  local pid cmd app; CASCS=()
  for pid in $(app_pids Cascadeur); do
    cmd="$(ps -p "$pid" -o command= 2>/dev/null)"; app="${cmd%%/Contents/*}"; [ -d "$app" ] || continue
    CASCS+=("$pid|$app|$([ -x "$NODE" ] && P="$pid" "$NODE" -e 'const http=require("http");let left=10;const end=()=>{if(!--left)process.exit(0)};for(let p=8765;p<8775;p++)http.get({host:"127.0.0.1",port:p,path:"/health",timeout:3000},r=>{let b="";r.on("data",x=>b+=x);r.on("end",()=>{try{const h=JSON.parse(b);if(String(h.pid)===process.env.P){const s=(h.scenes||[]).find(x=>x.current&&x.path);if(s)process.stdout.write(s.path)}}catch(e){}end()})}).on("error",end).on("timeout",function(){this.destroy()})' 2>/dev/null)")
  done; }
quit_cascadeur() { # asked once like Cmd+Q, never forced
  local c job; say "  Cascadeur is closing. If it asks to save your scene, answer there. The setup then goes on by itself."
  ( for c in "${CASCS[@]}"; do c="${c#*|}"; osascript -e "tell application \"${c%%|*}\" to quit"; done ) >/dev/null 2>&1 & job=$!
  wait_closed Cascadeur "${WRAPLINE_MAYA_WAIT:-300}"; kill "$job" 2>/dev/null; return 0; }
close_apps() { # really closes them and says so only after looking again
  for a in Maya Cascadeur Claude ChatGPT; do is_open "$a" && WASOPEN+=("$a"); done
  if [ ${#WASOPEN[@]} -eq 0 ]; then say "  Maya, Cascadeur, Claude and ChatGPT are not running. Good."; return; fi
  echo; say "  Open right now: $(join_names "${WASOPEN[@]}")"; say "  They keep the old version until they are closed."
  say "  Closing them now. No key is needed."
  note_mayas; note_cascs
  for a in Claude ChatGPT; do # they hold no unsaved work: a normal end signal, no question from the Mac
    was_open "$a" || continue
    kill $(app_pids "$a") 2>/dev/null
    wait_closed "$a" 8 || { kill -9 $(app_pids "$a") 2>/dev/null; wait_closed "$a" 3; }
  done
  was_open Maya && quit_maya
  was_open Cascadeur && quit_cascadeur
  for a in "${WASOPEN[@]}"; do if is_open "$a"; then STILLOPEN+=("$a"); else CLOSED+=("$a"); fi; done
  [ ${#CLOSED[@]} -gt 0 ] && say "  Closed: $(join_names "${CLOSED[@]}")"
  [ ${#STILLOPEN[@]} -gt 0 ] && say "  Still open: $(join_names "${STILLOPEN[@]}"). Close it yourself and open it again when the setup is finished."
  return 0; }
reopen_apps() { # what the setup closed comes back by itself
  BACK=(); MINE=()
  for a in Claude ChatGPT; do
    was_open "$a" && ! still_open "$a" || continue
    app="$APPS/$a.app"; [ -d "$app" ] || app="$APPS/Codex.app"
    if open "$app" >/dev/null 2>&1; then BACK+=("$a"); else MINE+=("$a"); fi
  done
  if was_open Maya; then # each Maya comes back, with its scene when it is known, one after the other
    local m app scene n=0 gone=0
    for m in "${MAYAS[@]}"; do
      kill -0 "${m%%|*}" 2>/dev/null && continue # this one never closed
      gone=$((gone+1)); m="${m#*|}"; app="${m%%|*}"; scene="${m#*|}"; [ $n -gt 0 ] && sleep "${WRAPLINE_BETWEEN:-20}"
      if [ -n "$scene" ] && [ -f "$scene" ]; then open -n -a "$app" "$scene" >/dev/null 2>&1 && n=$((n+1))
      else open -n -a "$app" >/dev/null 2>&1 && n=$((n+1)); fi
    done
    if [ $n -gt 0 ]; then BACK+=("Maya"); elif [ $gone -gt 0 ]; then MINE+=("Maya"); fi
  fi
  if was_open Cascadeur; then
    local k kapp kscene kn=0 kgone=0
    for k in "${CASCS[@]}"; do
      kill -0 "${k%%|*}" 2>/dev/null && continue
      kgone=$((kgone+1)); k="${k#*|}"; kapp="${k%%|*}"; kscene="${k#*|}"; [ $kn -gt 0 ] && sleep 5
      if [ -n "$kscene" ] && [ -f "$kscene" ]; then open -n -a "$kapp" "$kscene" >/dev/null 2>&1 && kn=$((kn+1))
      else open -n -a "$kapp" >/dev/null 2>&1 && kn=$((kn+1)); fi
    done
    if [ $kn -gt 0 ]; then BACK+=("Cascadeur"); elif [ $kgone -gt 0 ]; then MINE+=("Cascadeur"); fi
  fi
  [ ${#BACK[@]} -gt 0 ] && say "  Opened again: $(join_names "${BACK[@]}")"
  [ ${#MINE[@]} -gt 0 ] && NOTES+=("Open $(join_names "${MINE[@]}") again.")
  return 0; }
restart_antigravity() { # asked once like Cmd+Q, never forced: it may hold unsaved files or a running job
  local pid app job n=0; pid="$(pgrep -f "/Antigravity[^/]*\.app/Contents/MacOS/" 2>/dev/null | head -1)"; [ -n "$pid" ] || return 0
  app="$(ps -p "$pid" -o command= 2>/dev/null)"; app="${app%%.app/*}.app"
  if [ -d "$app" ]; then
    osascript -e "tell application \"$app\" to quit" >/dev/null 2>&1 & job=$!
    while [ $n -lt 15 ] && pgrep -f "$app/Contents/MacOS/" >/dev/null 2>&1; do sleep 1; n=$((n+1)); done; kill "$job" 2>/dev/null
    if ! pgrep -f "$app/Contents/MacOS/" >/dev/null 2>&1 && open "$app" >/dev/null 2>&1; then say "      Antigravity was closed and opened again."; return 0; fi
  fi
  NOTES+=('Antigravity: save your work there, close it (Cmd+Q) and open it again.'); return 0; }
maya_versions() { [ -d "$MAYA_PREFS" ] && for d in "$MAYA_PREFS"/20[0-9][0-9]; do [ -d "$d" ] && [ "$(basename "$d")" -ge 2022 ] && echo "$d"; done; }
strip_autoload() { f="$1"; [ -f "$f" ] || return 0; awk -v a="$MARK_A" -v b="$MARK_B" '$0==a{s=1;next} $0==b{s=0;next} !s{print}' "$f" > "$f.tmp" && mv "$f.tmp" "$f"; }
strip_codex() { # $1 = all: also the parts ChatGPT added itself
  f="$CODEX_DIR/config.toml"; [ -f "$f" ] || return 0; awk -v all="$1" 'BEGIN{s=0} /^\[mcp_servers\.wrapline_maya(\.env)?\]/{s=1;next} all!="" && /^\[mcp_servers\.wrapline_maya\./{s=1;next} /^\[/{s=0} !s{print}' "$f" > "$f.tmp" && mv "$f.tmp" "$f"; }
claude_json() { # $1 = add|remove
  [ -f "$NODE" ] || NODE="$(command -v node)"; [ -n "$NODE" ] || return 1
  F="$CLAUDE_DIR/claude_desktop_config.json" MODE="$1" N="$NODE" S="$SERVER" "$NODE" -e '
    const fs=require("fs");const f=process.env.F;let o={};
    if(fs.existsSync(f)){const raw=fs.readFileSync(f,"utf8");if(raw.trim()){try{o=JSON.parse(raw)}catch(e){process.exit(3)}fs.copyFileSync(f,f+".wrapline-backup")}}
    o.mcpServers=o.mcpServers||{};for(const n of Object.keys(o.mcpServers)){const s=o.mcpServers[n]||{};if(n==="wrapline_maya"||/Wrapline[\\/]+MayaMCP[\\/]/.test([].concat(s.args||[]).join("|")))delete o.mcpServers[n]}
    if(process.env.MODE==="add")o.mcpServers.wrapline_maya={command:process.env.N,args:[process.env.S],env:{WRAPLINE_CLIENT:"claude"}};
    fs.mkdirSync(require("path").dirname(f),{recursive:true});fs.writeFileSync(f,JSON.stringify(o,null,2)+"\n");'
}

claude_ext() { # $1 = add|remove ; installs the extension the way Claude's own "Install Extension" does
  [ -f "$NODE" ] || NODE="$(command -v node)"; [ -n "$NODE" ] || return 1
  EXT="$CLAUDE_DIR/Claude Extensions/maya-bridge"; rm -rf "$EXT"
  if [ "$1" = add ]; then
    T="$(mktemp -d)" || return 1
    unzip -q -o "$HERE/maya-bridge.mcpb" -d "$T/ex" || { rm -rf "$T"; return 1; }
    mkdir -p "$CLAUDE_DIR/Claude Extensions" && cp -R "$T/ex" "$EXT" || { rm -rf "$T"; return 1; }
    rm -rf "$T"
  fi
  WL_DIR="$CLAUDE_DIR" WL_MODE="$1" WL_PKG="$HERE/maya-bridge.mcpb" "$NODE" -e '
    const fs=require("fs"),path=require("path"),crypto=require("crypto");
    const dir=process.env.WL_DIR,id="maya-bridge",mode=process.env.WL_MODE;
    const reg=path.join(dir,"extensions-installations.json");
    let o={};
    if(fs.existsSync(reg)){const raw=fs.readFileSync(reg,"utf8");if(raw.trim()){try{o=JSON.parse(raw)}catch(e){process.exit(3)}fs.copyFileSync(reg,reg+".wrapline-backup")}}
    if(!o.extensions||typeof o.extensions!=="object")o.extensions={};
    // every copy of this tool, whatever name Claude gave it (installed by hand it gets another one); never one of another maker
    const ours=m=>{if(!m||typeof m!=="object")return false;const by=String((m.author&&m.author.name)||m.author||""),t=m.name+" "+(m.display_name||"");return /wrapline|ajoy/i.test(by)&&(m.name==="maya-bridge"||(/maya/i.test(t)&&/mcp|bridge/i.test(t)))};
    const all=path.join(dir,"Claude Extensions"),old=new Set([id]);
    for(const n of fs.existsSync(all)?fs.readdirSync(all):[]){try{if(ours(JSON.parse(fs.readFileSync(path.join(all,n,"manifest.json"),"utf8"))))old.add(n)}catch(e){}}
    for(const n of Object.keys(o.extensions))if(ours(o.extensions[n]&&o.extensions[n].manifest))old.add(n);
    for(const n of old){delete o.extensions[n];if(n===id||path.basename(n)!==n||n==="."||n==="..")continue;
      try{fs.rmSync(path.join(all,n),{recursive:true,force:true,maxRetries:4,retryDelay:300})}catch(e){}
      try{fs.unlinkSync(path.join(dir,"Claude Extensions Settings",n+".json"))}catch(e){}
      console.log("      Removed an older copy from Claude.")}
    const sf=path.join(dir,"Claude Extensions Settings",id+".json");
    if(mode==="add"){
      const manifest=JSON.parse(fs.readFileSync(path.join(dir,"Claude Extensions",id,"manifest.json"),"utf8"));
      const hash=crypto.createHash("sha256").update(fs.readFileSync(process.env.WL_PKG)).digest("hex");
      o.extensions[id]={id:id,version:manifest.version,hash:hash,installedAt:new Date().toISOString(),manifest:manifest,signatureInfo:{status:"unsigned"},source:"local"};
      fs.mkdirSync(path.dirname(sf),{recursive:true});
      fs.writeFileSync(sf,JSON.stringify({isEnabled:true,userConfig:{}},null,2)+"\n");
    }else{try{fs.unlinkSync(sf)}catch(e){}}
    fs.writeFileSync(reg,JSON.stringify(o,null,2)+"\n");'
}

echo; say "  Wrapline MCP for Maya - setup"; say "  Unofficial. Not made or endorsed by Autodesk, Anthropic, OpenAI, Google, DeepSeek or OpenCode. Nothing is sent to Wrapline."; echo

UNDO="$(dirname "$INSTALL")/Uninstall"; UNAPP="${WRAPLINE_USER_APPS:-$HOME/Applications}/Uninstall Wrapline MCP for Maya.command"
if [ "$1" = "--remove" ]; then
  if [ "$2" = "--ask" ]; then
    osascript -e 'display dialog "Uninstall Wrapline MCP for Maya? It is taken out of Maya, Cascadeur, Claude, ChatGPT, Antigravity, DeepSeek and OpenCode. Your scenes and backups stay." buttons {"Cancel", "Uninstall"} default button "Cancel" with title "Wrapline MCP for Maya"' >/dev/null 2>&1 || { say "Nothing was changed."; exit 0; }
  fi
  while IFS= read -r v; do [ -n "$v" ] || continue; strip_autoload "$v/scripts/userSetup.py"; rm -f "$v/plug-ins/claude_bridge.py"; p="$v/prefs/pluginPrefs.mel"; if [ -f "$p" ] && grep -q claude_bridge "$p"; then grep -v claude_bridge "$p" > "$p.tmp"; mv "$p.tmp" "$p"; fi; done <<< "$(maya_versions)"
  claude_json remove; claude_ext remove; strip_codex all
  { [ -x "$NODE" ] || NODE="$(command -v node)"; [ -n "$NODE" ] && [ -f "$HERE/cascadeur_setup.js" ] && "$NODE" "$HERE/cascadeur_setup.js" remove; } >/dev/null 2>&1
  { [ -x "$NODE" ] || NODE="$(command -v node)"; [ -n "$NODE" ] && [ -f "$HERE/antigravity_setup.js" ] && "$NODE" "$HERE/antigravity_setup.js" remove; } 2>/dev/null
  { [ -x "$NODE" ] || NODE="$(command -v node)"; [ -n "$NODE" ] && [ -f "$HERE/deepseek_setup.js" ] && "$NODE" "$HERE/deepseek_setup.js" remove; } 2>/dev/null
  { [ -x "$NODE" ] || NODE="$(command -v node)"; [ -n "$NODE" ] && [ -f "$HERE/opencode_setup.js" ] && "$NODE" "$HERE/opencode_setup.js" remove; } 2>/dev/null
  rm -rf "$INSTALL"
  rm -f "$HOME"/.wrapline_wish_* "$HOME/.claude_maya_token" "$HOME/.claude_maya_plans.json" "$HOME"/.claude_maya_working*.json "$HOME"/.claude_maya_70??.json "$HOME/.claude_maya_back_on.json" "$HOME/.claude_maya_seen.json" "$HOME/.claude_maya_updating.json" "$HOME/.claude_maya_turn.json" "$HOME/.wrapline_pro.json"
  KEPT=0; REC="$HOME/claude_maya_recovery"
  if [ -d "$REC" ]; then if [ -n "$(find "$REC" -type f 2>/dev/null | head -1)" ]; then KEPT=1; else rm -rf "$REC"; fi; fi
  rm -f "$UNAPP"; rmdir "$(dirname "$UNAPP")" 2>/dev/null; rm -rf "$UNDO"
  say "Removed from Maya, Claude, ChatGPT, Antigravity, DeepSeek and OpenCode, including the tool folder, its private Node.js and its small files. Restart those apps. Your scenes and backups were not touched."
  [ $KEPT = 1 ] && say "One folder was kept because it still holds recovery copies of your scenes: $REC  Delete it yourself once you do not need them."
  exit 0
fi

[ -f "$HERE/server/index.js" ] || fail 'The "app" folder is incomplete. Unzip the whole download first, then run this again.'

close_apps
echo
say "[1/5] Putting the tool in its own folder..."
mkdir -p "$INSTALL/server" "$INSTALL/maya" || fail "Could not create $INSTALL"
prove "$HERE/server/index.js" "$SERVER"; prove "$HERE/maya/claude_bridge.py" "$INSTALL/maya/claude_bridge.py"
[ -f "$HERE/maya-bridge.mcpb" ] && cp "$HERE/maya-bridge.mcpb" "$INSTALL/maya-bridge.mcpb"
EXTFILE="$INSTALL/maya-bridge.mcpb"
say "      $INSTALL"

# The uninstaller stays on this Mac, so nobody has to look for the download again
mkdir -p "$UNDO" "$(dirname "$UNAPP")" 2>/dev/null
if cp "$HERE/setup.sh" "$HERE/cascadeur_setup.js" "$HERE/antigravity_setup.js" "$HERE/deepseek_setup.js" "$HERE/opencode_setup.js" "$HERE/connect_apps.js" "$UNDO/" 2>/dev/null; then
  printf '#!/bin/bash\nexec bash "%s/setup.sh" --remove\n' "$UNDO" > "$UNDO/Uninstall Wrapline MCP.command"
  printf '#!/bin/bash\nexec bash "%s/setup.sh" --remove --ask\n' "$UNDO" > "$UNDO/Uninstall Wrapline MCP (asks first).command"
  chmod +x "$UNDO"/*.command; cp "$UNDO/Uninstall Wrapline MCP (asks first).command" "$UNAPP" 2>/dev/null && chmod +x "$UNAPP"
fi

say "[2/5] Adding the tool to Maya..."
FOUND=0
while IFS= read -r v; do
  [ -n "$v" ] || continue; FOUND=1; mkdir -p "$v/plug-ins" "$v/scripts"
  prove "$HERE/maya/claude_bridge.py" "$v/plug-ins/claude_bridge.py"
  strip_autoload "$v/scripts/userSetup.py"
  { echo "$MARK_A"; echo "import maya.cmds as _c, maya.utils as _u"; echo "_u.executeDeferred(lambda: _c.loadPlugin('claude_bridge.py', quiet=True))"; echo "$MARK_B"; } >> "$v/scripts/userSetup.py"
  say "      Maya $(basename "$v"): ready"
done <<< "$(maya_versions)"
if [ $FOUND = 1 ]; then { still_open Maya && NOTES+=('Restart Maya. It connects by itself when it opens.') || NOTES+=('Maya connects by itself when it opens.'); }
else MAYATODO=('Maya was not found. Open Maya once, close it, then run this setup again. (Or drag app/install_in_maya.py into the Maya window.)'); say "      Maya (2022 or newer) was not found."; fi

say "[3/5] Getting the small helper program the tool runs on..."
if ! "$NODE" --version >/dev/null 2>&1; then # missing, damaged or made for the other kind of Mac
  ARCH="x64"; [ "$(uname -m)" = "arm64" ] && ARCH="arm64"
  NAME="node-$NODE_VERSION-darwin-$ARCH"; BASE="${WRAPLINE_NODE_BASE:-https://nodejs.org/dist/$NODE_VERSION}"; TMP="$(mktemp -d)"
  say "      Downloading about 40 MB (one time)..."
  if curl -fsSL --retry 3 "$BASE/$NAME.tar.gz" -o "$TMP/$NAME.tar.gz" && curl -fsSL --retry 3 "$BASE/SHASUMS256.txt" -o "$TMP/sums.txt"; then
    EXPECTED="$(grep " $NAME.tar.gz\$" "$TMP/sums.txt" | awk '{print $1}')"; ACTUAL="$(shasum -a 256 "$TMP/$NAME.tar.gz" | awk '{print $1}')"
    [ -n "$EXPECTED" ] && [ "$EXPECTED" = "$ACTUAL" ] || fail "The download did not match its checksum, so it was not used."
    tar -xzf "$TMP/$NAME.tar.gz" -C "$TMP" "$NAME/bin/node" || fail "Could not unpack the helper program."
    mkdir -p "$INSTALL/node/bin"; rm -f "$NODE"; cp "$TMP/$NAME/bin/node" "$NODE" && chmod +x "$NODE"
  elif command -v node >/dev/null 2>&1; then NODE="$(command -v node)"; say "      Download failed; using Node.js already on this computer."
  else fail "Could not download the helper program. Check your internet connection and run this again."; fi
  rm -rf "$TMP"
fi
say "      Ready ($("$NODE" --version))"
"$NODE" "$HERE/cascadeur_setup.js" add; CASC=$?
if [ $CASC = 0 ]; then say "      Cascadeur: ready. It connects by itself each time it opens."; still_open Cascadeur && NOTES+=('Restart Cascadeur, so that it connects by itself.')
elif [ $CASC != 3 ]; then TODO+=('Cascadeur is not connected yet: close Cascadeur, restart the Mac, then run this setup again. Everything else is ready.'); fi
BLENDER=0; [ -d "$HOME/Library/Application Support/Blender" ] && BLENDER=1
CHECK=Maya
if [ $FOUND = 0 ]; then
  if [ $CASC = 0 ] || [ $BLENDER = 1 ]; then
    if [ $CASC = 0 ]; then CHECK=Cascadeur; else CHECK=Blender; fi
    say "      Without Maya it works in Cascadeur and Blender. Nothing is missing."; NOTES+=('If you install Maya later: open it once, close it, then run this setup again.')
  else TODO=("${MAYATODO[@]}" "${TODO[@]}"); fi
fi

say "[4/5] Connecting the Claude desktop app..."
if [ -d "$CLAUDE_DIR" ]; then
  if claude_ext add; then
    claude_json remove  # no second copy in the settings file
    say "      Installed in Claude as an extension."
    still_open Claude && NOTES+=('Claude: quit Claude completely (press Cmd+Q in Claude), then open it again.')
    ls "$CLAUDE_DIR/Claude Extensions" 2>/dev/null | grep -i maya | grep -qi wrapline && NOTES+=('Claude: if the tools show twice, open Claude > Settings > Extensions and remove the older Wrapline / Maya extension.')
  else
    claude_json add; rc=$?
    if [ $rc = 0 ]; then say "      Could not install it as a Claude extension, so it was added to Claude another way."; still_open Claude && NOTES+=('Claude: quit Claude completely (press Cmd+Q in Claude), then open it again.'); NOTES+=('Claude: if it does not show the tool, install it by hand: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick '"$EXTFILE")
    else TODO+=("Claude's settings file could not be read, so it was left alone. Install by hand: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick $EXTFILE"); fi
  fi
elif [ -d "$APPS/Claude.app" ]; then say "      Claude is installed but has never been opened."; TODO+=('Open the Claude desktop app once, sign in, quit it, then run this setup again.')
else say "      The Claude desktop app was not found."; TODO+=('To use Claude: install the Claude desktop app from https://claude.ai/download, open it once and sign in, then run this setup again.'); fi

say "[5/5] Connecting ChatGPT, Antigravity, DeepSeek and OpenCode..."
if [ -d "$APPS/ChatGPT.app" ] || [ -d "$CODEX_DIR" ]; then
  mkdir -p "$CODEX_DIR"; touch "$CODEX_DIR/config.toml"; strip_codex
  { [ -s "$CODEX_DIR/config.toml" ] && echo; echo "[mcp_servers.wrapline_maya]"; echo "command = \"$NODE\""; echo "args = [\"$SERVER\"]"; echo 'env = { WRAPLINE_CLIENT = "chatgpt" }'; echo "startup_timeout_sec = 30"; echo "tool_timeout_sec = 120"; } >> "$CODEX_DIR/config.toml"
  say "      Added to ChatGPT."; still_open ChatGPT && NOTES+=('ChatGPT: quit it completely and open it again.')
else say "      The ChatGPT desktop app was not found."; TODO+=('To use ChatGPT too (handy when one app hits its limit): install the ChatGPT desktop app from https://openai.com/chatgpt/download, open it once and sign in, then run this setup again.'); fi
"$NODE" "$HERE/antigravity_setup.js" add "$NODE" "$SERVER"; ANTI=$?
if [ $ANTI = 0 ]; then say "      Added to Antigravity."; restart_antigravity
elif [ $ANTI = 3 ]; then say "      Antigravity was not found. It is not needed; if you install it later, run this setup again."
else TODO+=('Antigravity: its list of MCP servers could not be changed. Close Antigravity, then run this setup again. Everything else is ready.'); fi
"$NODE" "$HERE/deepseek_setup.js" add "$NODE" "$SERVER"; DEEP=$?
if [ $DEEP = 0 ]; then say "      Added to DeepSeek."; NOTES+=('DeepSeek: start a new chat there. Its AI needs a balance in your DeepSeek account. If the tool is not listed, quit DeepSeek (Cmd+Q) and open it again.')
elif [ $DEEP = 3 ]; then say "      DeepSeek was not found. It is not needed; if you install it later, run this setup again."
else TODO+=('DeepSeek: its settings could not be changed. Close DeepSeek, then run this setup again. Everything else is ready.'); fi
"$NODE" "$HERE/opencode_setup.js" add "$NODE" "$SERVER"; OPENC=$?
if [ $OPENC = 0 ]; then say "      Added to OpenCode."; NOTES+=('OpenCode: start a new chat there. If the tool is not listed, quit OpenCode (Cmd+Q) and open it again.')
elif [ $OPENC = 3 ]; then say "      OpenCode was not found. It is not needed; if you install it later, run this setup again."
else TODO+=('OpenCode: its settings could not be changed. Close OpenCode, then run this setup again. Everything else is ready.'); fi

echo; say "  Setup finished."
reopen_apps
if [ ${#TODO[@]} -gt 0 ]; then echo; say "  STILL TO DO:"; i=1; for t in "${TODO[@]}"; do say "   $i. $t"; i=$((i+1)); done; fi
echo; say "  NEXT:"; i=1; for t in "${NOTES[@]}"; do say "   $i. $t"; i=$((i+1)); done; say "   $i. In your chat, say:  check $CHECK"
echo; say "  If Claude does not show the tool, install it by hand: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick $EXTFILE"
[ -x "$UNAPP" ] && say "  To uninstall later: Uninstall Wrapline MCP for Maya in the Applications folder of your home folder, or in Maya: Wrapline MCP > Uninstall."
tidy_download() { # only our own folder and zip, only straight on the Desktop or in Downloads, only when all went well
  [ ${#TODO[@]} -eq 0 ] && [ ${#STILLOPEN[@]} -eq 0 ] || return 0
  local root outer what place bin="$HOME/.Trash"
  root="$(dirname "$HERE")"; [ "$(basename "$root")" = Wrapline_MCP_for_Maya ] || return 0
  outer="$(dirname "$root")"; what="$root"
  case "$(basename "$outer")" in Wrapline_MCP_for_Maya_[0-9]*|Wrapline_MCP_for_Maya_Mac) what="$outer" ;; esac
  place="$(dirname "$what")"
  [ "$place" = "$HOME/Desktop" ] || [ "$place" = "$HOME/Downloads" ] || return 0
  [ -e "$what/KEEP_THIS_FOLDER.txt" ] && return 0
  mv "$what" "$bin/$(basename "$what") $(date +%H%M%S)" 2>/dev/null || { say "  You can put the downloaded folder in the Trash now."; return 0; }
  [ -f "$place/Wrapline_MCP_for_Maya_Mac.zip" ] && mv "$place/Wrapline_MCP_for_Maya_Mac.zip" "$bin/Wrapline_MCP_for_Maya_Mac $(date +%H%M%S).zip" 2>/dev/null
  say "  The download is in the Trash now. Everything needed was copied."; }
tidy_download
echo; [ -t 0 ] && read -t 5 -n 1 -s -r -p "Finished."
exit 0
