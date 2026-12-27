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
fail() { echo; echo "Something went wrong: $1"; echo "Write to support@wrapline.in with this message and we will help."; echo; read -n 1 -s -r -p "Press any key to close."; exit 1; }
# The apps that hold the old version in memory. Names and folders can be set for testing.
app_pids() { # $1 = Claude | ChatGPT | Maya
  case "$1" in
    Claude)  pgrep -f "$APPS/Claude\.app/Contents/MacOS/" 2>/dev/null ;;
    ChatGPT) pgrep -f "$APPS/(ChatGPT|Codex)\.app/Contents/MacOS/" 2>/dev/null ;;
    Maya)    pgrep -f "/Maya\.app/Contents/bin/maya|/Maya\.app/Contents/MacOS/" 2>/dev/null ;;
  esac; }
is_open() { [ -n "$(app_pids "$1")" ]; }
wait_closed() { local n=0; while [ $n -lt "$2" ]; do is_open "$1" || return 0; sleep 1; n=$((n+1)); done; ! is_open "$1"; }
join_names() { local r=""; while [ $# -gt 0 ]; do if [ -z "$r" ]; then r="$1"; elif [ $# -eq 1 ]; then r="$r and $1"; else r="$r, $1"; fi; shift; done; printf '%s' "$r"; }
WASOPEN=(); STILLOPEN=(); CLOSED=()
was_open() { local x; for x in "${WASOPEN[@]}"; do [ "$x" = "$1" ] && return 0; done; return 1; }
still_open() { local x; for x in "${STILLOPEN[@]}"; do [ "$x" = "$1" ] && return 0; done; return 1; }
ask_quit() { # asks politely, like Cmd+Q; without waiting for an answer
  local a # keeps the caller's own app name
  case "$1" in ChatGPT) set -- ChatGPT Codex ;; esac
  for a in "$@"; do [ "$a" = Codex ] && [ ! -d "$APPS/Codex.app" ] && continue; ( osascript -e "tell application \"$a\" to quit" >/dev/null 2>&1 & ); done; }
close_apps() { # really closes them and says so only after looking again. Maya is only asked, never forced: it may hold unsaved work
  for a in Maya Claude ChatGPT; do is_open "$a" && WASOPEN+=("$a"); done
  if [ ${#WASOPEN[@]} -eq 0 ]; then say "  Maya, Claude and ChatGPT are not running. Good."; return; fi
  echo; say "  Open right now: $(join_names "${WASOPEN[@]}")"; say "  They keep the old version until they are closed."
  printf '  Save your work first. Then press Enter and this setup closes them. (Type S to leave them open.) '; IFS= read -r a || a=S
  case "$a" in [Ss]*) STILLOPEN=("${WASOPEN[@]}"); say "  Left open. Close them yourself when the setup is finished."; return ;; esac
  for a in Claude ChatGPT; do
    was_open "$a" || continue
    ask_quit "$a"
    if ! wait_closed "$a" 6; then kill $(app_pids "$a") 2>/dev/null; wait_closed "$a" 4 || { kill -9 $(app_pids "$a") 2>/dev/null; wait_closed "$a" 3; }; fi
  done
  while was_open Maya && is_open Maya; do
    ask_quit Maya
    say "  Maya: if it asks whether to save, answer in the Maya window. It is never forced to close."
    wait_closed Maya "${WRAPLINE_MAYA_WAIT:-60}" && break
    printf '  Maya is still open. Close it, then press Enter. (Type S to go on without closing it) '; IFS= read -r a || a=S
    case "$a" in [Ss]*) break ;; esac
  done
  for a in "${WASOPEN[@]}"; do if is_open "$a"; then STILLOPEN+=("$a"); else CLOSED+=("$a"); fi; done
  [ ${#CLOSED[@]} -gt 0 ] && say "  Closed: $(join_names "${CLOSED[@]}")"
  [ ${#STILLOPEN[@]} -gt 0 ] && say "  Still open: $(join_names "${STILLOPEN[@]}"). Close it yourself and open it again when the setup is finished."
  return 0; }
reopen_apps() { # Claude and ChatGPT come back by themselves if the setup closed them
  BACK=(); MINE=()
  for a in Claude ChatGPT; do
    was_open "$a" && ! still_open "$a" || continue
    app="$APPS/$a.app"; [ -d "$app" ] || app="$APPS/Codex.app"
    if open "$app" >/dev/null 2>&1; then BACK+=("$a"); else MINE+=("$a"); fi
  done
  [ ${#BACK[@]} -gt 0 ] && say "  Opened again: $(join_names "${BACK[@]}")"
  [ ${#MINE[@]} -gt 0 ] && NOTES+=("Open $(join_names "${MINE[@]}") again.")
  return 0; }
maya_versions() { [ -d "$MAYA_PREFS" ] && for d in "$MAYA_PREFS"/20[0-9][0-9]; do [ -d "$d" ] && [ "$(basename "$d")" -ge 2022 ] && echo "$d"; done; }
strip_autoload() { f="$1"; [ -f "$f" ] || return 0; awk -v a="$MARK_A" -v b="$MARK_B" '$0==a{s=1;next} $0==b{s=0;next} !s{print}' "$f" > "$f.tmp" && mv "$f.tmp" "$f"; }
strip_codex() { f="$CODEX_DIR/config.toml"; [ -f "$f" ] || return 0; awk 'BEGIN{s=0} /^\[mcp_servers\.wrapline_maya\]/{s=1;next} /^\[/{s=0} !s{print}' "$f" > "$f.tmp" && mv "$f.tmp" "$f"; }
claude_json() { # $1 = add|remove
  [ -f "$NODE" ] || NODE="$(command -v node)"; [ -n "$NODE" ] || return 1
  F="$CLAUDE_DIR/claude_desktop_config.json" MODE="$1" N="$NODE" S="$SERVER" "$NODE" -e '
    const fs=require("fs");const f=process.env.F;let o={};
    if(fs.existsSync(f)){const raw=fs.readFileSync(f,"utf8");if(raw.trim()){try{o=JSON.parse(raw)}catch(e){process.exit(3)}fs.copyFileSync(f,f+".wrapline-backup")}}
    o.mcpServers=o.mcpServers||{};delete o.mcpServers.wrapline_maya;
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
    delete o.extensions[id];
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

echo; say "  Wrapline MCP for Maya - setup"; say "  Unofficial. Not made or endorsed by Autodesk, Anthropic or OpenAI. Nothing is sent to Wrapline."; echo

if [ "$1" = "--remove" ]; then
  for v in $(maya_versions); do strip_autoload "$v/scripts/userSetup.py"; rm -f "$v/plug-ins/claude_bridge.py"; done
  claude_json remove; claude_ext remove; strip_codex; rm -rf "$INSTALL"
  rm -f "$HOME/.claude_maya_token" "$HOME/.claude_maya_plans.json" "$HOME/.claude_maya_working.json"
  KEPT=0; REC="$HOME/claude_maya_recovery"
  if [ -d "$REC" ]; then if [ -n "$(find "$REC" -type f 2>/dev/null | head -1)" ]; then KEPT=1; else rm -rf "$REC"; fi; fi
  say "Removed from Maya, Claude and ChatGPT, including the tool folder, its private Node.js and its small files. Restart those apps. Your scenes and backups were not touched."
  [ $KEPT = 1 ] && say "One folder was kept because it still holds recovery copies of your scenes: $REC  Delete it yourself once you do not need them."
  exit 0
fi

[ -f "$HERE/server/index.js" ] || fail 'The "app" folder is incomplete. Unzip the whole download first, then run this again.'

close_apps
echo
say "[1/5] Putting the tool in its own folder..."
mkdir -p "$INSTALL/server" "$INSTALL/maya" || fail "Could not create $INSTALL"
cp "$HERE/server/index.js" "$SERVER" && cp "$HERE/maya/claude_bridge.py" "$INSTALL/maya/claude_bridge.py" || fail "Could not copy the files."
say "      $INSTALL"

say "[2/5] Adding the tool to Maya..."
FOUND=0
for v in $(maya_versions); do
  FOUND=1; mkdir -p "$v/plug-ins" "$v/scripts"
  cp "$HERE/maya/claude_bridge.py" "$v/plug-ins/claude_bridge.py"
  strip_autoload "$v/scripts/userSetup.py"
  { echo "$MARK_A"; echo "import maya.cmds as _c, maya.utils as _u"; echo "_u.executeDeferred(lambda: _c.loadPlugin('claude_bridge.py', quiet=True))"; echo "$MARK_B"; } >> "$v/scripts/userSetup.py"
  say "      Maya $(basename "$v"): ready"
done
if [ $FOUND = 1 ]; then NOTES+=('Restart Maya if it is open. A "Wrapline MCP" menu appears. Click  Wrapline MCP > Start bridge  each time you open Maya.')
else TODO+=('Maya was not found. Open Maya once, close it, then run this setup again. (Or drag app/install_in_maya.py into the Maya window.)'); say "      Maya (2022 or newer) was not found."; fi

say "[3/5] Getting the small helper program the tool runs on..."
if [ ! -x "$NODE" ]; then
  ARCH="x64"; [ "$(uname -m)" = "arm64" ] && ARCH="arm64"
  NAME="node-$NODE_VERSION-darwin-$ARCH"; BASE="${WRAPLINE_NODE_BASE:-https://nodejs.org/dist/$NODE_VERSION}"; TMP="$(mktemp -d)"
  say "      Downloading about 40 MB (one time)..."
  if curl -fsSL "$BASE/$NAME.tar.gz" -o "$TMP/$NAME.tar.gz" && curl -fsSL "$BASE/SHASUMS256.txt" -o "$TMP/sums.txt"; then
    EXPECTED="$(grep " $NAME.tar.gz\$" "$TMP/sums.txt" | awk '{print $1}')"; ACTUAL="$(shasum -a 256 "$TMP/$NAME.tar.gz" | awk '{print $1}')"
    [ -n "$EXPECTED" ] && [ "$EXPECTED" = "$ACTUAL" ] || fail "The download did not match its checksum, so it was not used."
    tar -xzf "$TMP/$NAME.tar.gz" -C "$TMP" "$NAME/bin/node" || fail "Could not unpack the helper program."
    mkdir -p "$INSTALL/node/bin"; cp "$TMP/$NAME/bin/node" "$NODE" && chmod +x "$NODE"
  elif command -v node >/dev/null 2>&1; then NODE="$(command -v node)"; say "      Download failed; using Node.js already on this computer."
  else fail "Could not download the helper program. Check your internet connection and run this again."; fi
  rm -rf "$TMP"
fi
say "      Ready ($("$NODE" --version))"

say "[4/5] Connecting the Claude desktop app..."
if [ -d "$CLAUDE_DIR" ]; then
  OLDEXT=0; ls "$CLAUDE_DIR/Claude Extensions" 2>/dev/null | grep -i maya | grep -qv '^maya-bridge$' && OLDEXT=1
  if claude_ext add; then
    claude_json remove  # no second copy in the settings file
    say "      Installed in Claude as an extension."
    still_open Claude && NOTES+=('Claude: quit Claude completely (press Cmd+Q in Claude), then open it again.')
    [ $OLDEXT = 1 ] && NOTES+=('Claude: if the tools show twice, open Claude > Settings > Extensions and remove the older Wrapline / Maya extension.')
  else
    claude_json add; rc=$?
    if [ $rc = 0 ]; then say "      Could not install it as a Claude extension, so it was added to Claude another way."; still_open Claude && NOTES+=('Claude: quit Claude completely (press Cmd+Q in Claude), then open it again.'); NOTES+=('Claude: if it does not show the tool, install it by hand: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick app/maya-bridge.mcpb')
    else TODO+=("Claude's settings file could not be read, so it was left alone. Install by hand: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick app/maya-bridge.mcpb"); fi
  fi
elif [ -d "$APPS/Claude.app" ]; then say "      Claude is installed but has never been opened."; TODO+=('Open the Claude desktop app once, sign in, quit it, then run this setup again.')
else say "      The Claude desktop app was not found."; TODO+=('To use Claude: install the Claude desktop app from https://claude.ai/download, open it once and sign in, then run this setup again.'); fi

say "[5/5] Connecting the ChatGPT desktop app..."
if [ -d "$APPS/ChatGPT.app" ] || [ -d "$CODEX_DIR" ]; then
  mkdir -p "$CODEX_DIR"; touch "$CODEX_DIR/config.toml"; strip_codex
  { [ -s "$CODEX_DIR/config.toml" ] && echo; echo "[mcp_servers.wrapline_maya]"; echo "command = '$NODE'"; echo "args = ['$SERVER']"; echo 'env = { WRAPLINE_CLIENT = "chatgpt" }'; echo "tool_timeout_sec = 120"; } >> "$CODEX_DIR/config.toml"
  say "      Added to ChatGPT."; still_open ChatGPT && NOTES+=('ChatGPT: quit it completely and open it again.')
else say "      The ChatGPT desktop app was not found."; TODO+=('To use ChatGPT too (handy when one app hits its limit): install the ChatGPT desktop app from https://openai.com/chatgpt/download, open it once and sign in, then run this setup again.'); fi

echo; say "  Setup finished."
reopen_apps
if [ ${#TODO[@]} -gt 0 ]; then echo; say "  STILL TO DO:"; i=1; for t in "${TODO[@]}"; do say "   $i. $t"; i=$((i+1)); done; fi
echo; say "  NEXT:"; i=1; for t in "${NOTES[@]}"; do say "   $i. $t"; i=$((i+1)); done; say "   $i. In your chat, say:  check Maya"
echo; say "  If Claude does not show the tool, install it by hand: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick app/maya-bridge.mcpb"
echo; [ -t 0 ] && read -n 1 -s -r -p "Press any key to close."
exit 0
