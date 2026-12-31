#!/bin/bash
# Optional, for invited people who work without Maya. In Maya: Wrapline MCP > About > Sign in.
NODE="$HOME/Library/Application Support/Wrapline/MayaMCP/node/bin/node"
[ -x "$NODE" ] || NODE="$(command -v node)"
[ -n "$NODE" ] || { echo "Please run 1_START_HERE_Mac.command first."; exit 1; }
echo "A small Wrapline window opens. Type your mail ID there."
"$NODE" "$(cd "$(dirname "$0")" && pwd)/app/sign_in.js"
