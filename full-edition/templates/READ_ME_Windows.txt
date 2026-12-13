Wrapline MCP for Maya
Unofficial tool by Wrapline. Not made or endorsed by Autodesk, Anthropic or OpenAI.
Wrapline collects no data. Everything stays on your computer.

It lets the Claude desktop app and the ChatGPT desktop app work inside your Maya.
If one app reaches its usage limit, carry on in the other (use one at a time).

WHAT YOU NEED
  - Autodesk Maya 2022 or newer (Windows)
  - The Claude desktop app and/or the ChatGPT desktop app, installed and opened once
    Claude:   https://claude.ai/download
    ChatGPT:  https://openai.com/chatgpt/download
    (Microsoft Store: choose the app named "ChatGPT", the one with ChatGPT Work and Codex.
     Not "ChatGPT Classic" and not the Beta.)
  Maya can be installed later: the setup tells you, and you run it again after opening Maya once.
  You do NOT need to install Node.js. The setup fetches a small private copy if needed.

SET UP (once, about 2 minutes)
  1. Right-click the zip, choose Extract All, and extract it to any normal folder on any drive
     (not inside the zip, and not on a network or USB drive).
  2. Double-click   1_START_HERE_Windows.bat
  3. Read the list at the end. It tells you exactly what is still to do, for example
     "install the Claude desktop app, then run this setup again".
  4. Quit Claude / ChatGPT completely and open them again. Restart Maya.
  5. When everything is installed, the setup offers to delete this download folder.
     It never asks while something is still to do. You can also delete it yourself.

EVERY TIME YOU USE IT
  1. Open Maya. Click  Claude > Start bridge  (the dot beside the menu blinks green).
  2. In Claude or ChatGPT, say:  check Maya
  To carry on where the other app stopped, say:  Check the Maya plan and continue.

FOLDERS (nothing is spread around)
  This download:
    1_START_HERE_Windows.bat   the setup
    Remove_Windows.bat    removes everything the setup added
    app\                  the files the setup copies (you can delete this folder afterwards)
  After setup:
    %LOCALAPPDATA%\Wrapline\MayaMCP\        the tool and its private runtime
    Documents\maya\<version>\plug-ins\claude_bridge.py
    Your scene backups stay in a  claude_backups  folder beside your scene.

IF CLAUDE DOES NOT SHOW THE TOOL (install it by hand)
  Claude cannot install a .mcpb file by double-clicking it. Do this instead:
  1. In the Claude desktop app open  Settings > Extensions.
  2. Click  Advanced settings,  then  Install Extension...
  3. In the window that opens, choose  app\maya-bridge.mcpb  from this folder.
  4. Click Install.
  Do this only if the setup did not already add it. Having both can show the tools twice.

IF MAYA SHOWS NO "Claude" MENU
  Open Maya's Script Editor, or simply drag  app\install_in_maya.py  into the Maya window.

UPDATE: download the new version and run the setup again. It replaces the old files.
REMOVE: double-click  Remove_Windows.bat (or, if you deleted the download, %LOCALAPPDATA%\Wrapline\Uninstall\Remove_Wrapline_MCP_for_Maya.bat). It also deletes the tool's private Node.js and its small key and plan files. Your scenes and backups stay.

Safety: your joints and skin weights are protected by a safety lock, your scene is backed up before
changes, and Undo works. The tool talks only to Maya on your own computer (127.0.0.1).
Claude and ChatGPT can run Python in Maya, so save your work before you ask for changes.

Support: support@wrapline.in    https://wrapline.in
Includes Node.js (MIT licence, https://nodejs.org), downloaded at setup if needed.
(c) 2026 Ajoy Pal (Wrapline). All rights reserved. See LICENSE.txt.
