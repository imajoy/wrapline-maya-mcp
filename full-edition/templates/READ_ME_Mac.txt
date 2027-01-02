Wrapline MCP for Maya
Unofficial tool by Wrapline. Not made or endorsed by Autodesk, Anthropic, OpenAI, Google, DeepSeek or OpenCode.
Without the optional sign-in Wrapline collects no data. If you sign in,
Wrapline keeps your mail ID, computer name and last use. Your scenes are never sent to Wrapline.

It lets the Claude desktop app and the ChatGPT desktop app work inside your Maya.
Google Antigravity, DeepSeek Harness and OpenCode can use it too. If one app reaches its usage limit, carry on in another (use one at a time).

WHAT YOU NEED
  - Autodesk Maya 2022 or newer (Mac), or Cascadeur 2026.2 or newer, or Blender with its own connector
  - The Claude desktop app and/or the ChatGPT desktop app, installed and opened once
    Claude:   https://claude.ai/download
    ChatGPT:  https://openai.com/chatgpt/download
    Google Antigravity works too, if you have it: the setup finds it, connects it and opens it again by itself.
    DeepSeek Harness (the DeepSeek desktop app) and OpenCode too: start a new chat there after the setup.
    The AI inside DeepSeek needs a balance in your DeepSeek account; OpenCode has free models.
    Installed another AI app later? Open it once, then in Maya: Wrapline MCP > Connect a new AI app.
  You do NOT need to install Node.js. The setup fetches a small private copy if needed.

SET UP (once, about 2 minutes)
  1. Unzip this whole folder anywhere.
  2. Double-click   1_START_HERE_Mac.command
     (if the Mac refuses: right-click it > Open > Open)
  3. Read the list at the end. It tells you exactly what is still to do, for example
     "install the Claude desktop app, then run this setup again".
  4. The setup closes Maya, Cascadeur, Claude and ChatGPT and opens them again. No key is needed. If a scene is not saved, they ask first.
     The Mac may ask once whether Terminal may control Maya: click OK, so the setup can close it for you.

EVERY TIME YOU USE IT
  1. Open Maya or Cascadeur. They connect by themselves (in Maya the dot beside  Wrapline MCP  blinks green).
     Off for now: in Maya  Wrapline MCP > Stop bridge.  Cascadeur: Scripts > Wrapline MCP.
     Invited people sign in once: in Maya  Wrapline MCP > About > Sign in.  Without Maya: double-click  Sign_in_Mac.command
     or in Cascadeur  Scripts > Wrapline MCP.  Everything else works without it.
  2. In Claude or ChatGPT, say:  check Maya
  To carry on where the other app stopped, say:  Check the Maya plan and continue.

FOLDERS (nothing is spread around)
  This download:
    1_START_HERE_Mac.command   the setup
    app/                  the files the setup copies (you can delete this folder afterwards)
  After setup:
    ~/Library/Application Support/Wrapline/MayaMCP/   the tool and its private runtime
    ~/Library/Preferences/Autodesk/maya/<version>/plug-ins/claude_bridge.py
    Your scene backups stay in a  claude_backups  folder beside your scene.

IF CLAUDE OR CHATGPT CANNOT REACH MAYA
  Double-click  Check_Connection_Mac.command . It checks this computer in about 20 seconds, says what is missing,
  and saves  Wrapline_Check_Result.txt  on the Desktop. Send that file to support if you need help. It changes nothing.
  Each person needs the setup on their own computer. ChatGPT must be the desktop app, on an account or workspace that allows local tools.

IF CLAUDE DOES NOT SHOW THE TOOL (install it by hand)
  Claude cannot install a .mcpb file by double-clicking it. Do this instead:
  1. In the Claude desktop app open  Settings > Extensions.
  2. Click  Advanced settings,  then  Install Extension...
  3. In the window that opens, choose  app/maya-bridge.mcpb  from this folder.
  4. Click Install.
  Do this only if the setup did not already add it. Having both can show the tools twice.

IF MAYA SHOWS NO "Wrapline MCP" MENU
  Open Maya's Script Editor, or simply drag  app/install_in_maya.py  into the Maya window.

UPDATE: download the new version and run the setup again. It replaces the old files.
UNINSTALL with one click, whichever you like: Uninstall Wrapline MCP for Maya in the Applications folder of your home folder,
  or in Maya  Wrapline MCP > Uninstall > Everywhere, or in Cascadeur  Scripts > Wrapline MCP > Uninstall. It also deletes the tool's private Node.js and its small key and plan files. Your scenes and backups stay.

Safety is on each time Maya opens: bones can be selected but not changed, and skin weights are protected. To rig, untick
Safety in the Wrapline MCP menu. Files on your computer are only deleted after you press Delete in a pop-up in Maya.
Your scene is backed up before changes, and Undo works. The tool talks only to Maya on your own computer (127.0.0.1).
Claude and ChatGPT can run Python in Maya, so save your work before you ask for changes.

Support: support@wrapline.in    https://wrapline.in
Includes Node.js (MIT licence, https://nodejs.org), downloaded at setup if needed.
(c) 2026 Ajoy Pal (Wrapline). All rights reserved. See LICENSE.txt.
