Wrapline MCP for Maya
Unofficial tool by Wrapline. Not made or endorsed by Autodesk, Anthropic, OpenAI, Google, DeepSeek or OpenCode.
Without the optional sign-in Wrapline collects no data. If you sign in,
Wrapline keeps your mail ID, computer name and last use. Your scenes are never sent to Wrapline.

It lets the Claude desktop app and the ChatGPT desktop app work inside your Maya.
Google Antigravity, DeepSeek Harness and OpenCode can use it too. If one app reaches its usage limit, carry on in another (use one at a time).

WHAT YOU NEED
  - Autodesk Maya 2022 or newer (Windows), or Cascadeur 2026.2 or newer, or Blender with its own connector
  - The Claude desktop app and/or the ChatGPT desktop app, installed and opened once
    Claude:   https://claude.ai/download
    ChatGPT:  https://openai.com/chatgpt/download
    (Microsoft Store: choose the app named "ChatGPT", the one with ChatGPT Work and Codex.
     Not "ChatGPT Classic" and not the Beta.)
    Google Antigravity works too, if you have it: the setup finds it, connects it and opens it again by itself.
    DeepSeek Harness (the DeepSeek desktop app) and OpenCode too: start a new chat there after the setup.
    The AI inside DeepSeek needs a balance in your DeepSeek account; OpenCode has free models.
    Installed another AI app later? Open it once, then in Maya: Wrapline MCP > Connect a new AI app.
  Maya can be installed later: the setup tells you. After you install Maya and open it once, double-click
  %LOCALAPPDATA%\Wrapline\Setup\Update_or_Repair_Wrapline_MCP_for_Maya.bat  (the download is not needed for this).
  You do NOT need to install Node.js. The setup fetches a small private copy if needed.

SET UP (once, about 2 minutes)
  1. Right-click the zip, choose Extract All, and extract it to any normal folder on any drive
     (not inside the zip, and not on a network or USB drive).
  2. Double-click   1_START_HERE_Windows.bat
  3. Read the list at the end. It tells you exactly what is still to do, for example
     "install the Claude desktop app, then run this setup again".
  4. The setup closes Claude, ChatGPT, Maya and Cascadeur by itself. No key is needed. If a scene is not saved, they ask first: click Save.
     Then Maya (with the same scene), Claude and ChatGPT open again by themselves.
  5. At the end the setup deletes this download folder and the zip by itself when its window closes.
     It only does this for a normal download (a folder inside Downloads, Desktop or Temp). To keep a folder for sure,
     put an empty file named KEEP_THIS_FOLDER.txt in it or in any folder above it: the setup then never deletes anything there.
     It keeps its own small copy in %LOCALAPPDATA%\Wrapline\Setup, so nothing is lost, even if Maya, Claude
     or ChatGPT is not installed yet.
  A step counter and a progress bar show that it is working. Keep the window open until it says finished.

EVERY TIME YOU USE IT
  1. Open Maya or Cascadeur. They connect by themselves (in Maya the dot beside  Wrapline MCP  blinks green).
     Off for now: in Maya  Wrapline MCP > Stop bridge.  Cascadeur: Scripts > Wrapline MCP.
     Invited people sign in once: in Maya  Wrapline MCP > About > Sign in.  Without Maya: double-click  Sign_in_Windows.bat
     or in Cascadeur  Scripts > Wrapline MCP.  Everything else works without it.
  2. In Claude or ChatGPT, say:  check Maya  (or: check Cascadeur)
  To carry on where the other app stopped, say:  Check the Maya plan and continue.

FOLDERS (nothing is spread around)
  This download:
    1_START_HERE_Windows.bat   the setup
    app\                  the files the setup copies (you can delete this folder afterwards)
  After setup:
    %LOCALAPPDATA%\Wrapline\MayaMCP\        the tool and its private runtime
    Documents\maya\<version>\plug-ins\claude_bridge.py
    Your scene backups stay in a  claude_backups  folder beside your scene.

IF CLAUDE OR CHATGPT CANNOT REACH MAYA
  Double-click  Check_Connection_Windows.bat . It checks this computer in about 20 seconds, says what is missing,
  and saves  Wrapline_Check_Result.txt  on the Desktop. Send that file to support if you need help. It changes nothing.
  Each person needs the setup on their own computer. ChatGPT must be the desktop app, on an account or workspace that allows local tools.

IF CLAUDE DOES NOT SHOW THE TOOL (install it by hand)
  Claude cannot install a .mcpb file by double-clicking it. Do this instead:
  1. In the Claude desktop app open  Settings > Extensions.
  2. Click  Advanced settings,  then  Install Extension...
  3. In the window that opens, choose  maya-bridge.mcpb  from  %LOCALAPPDATA%\Wrapline\Setup\app  (or from the app folder of the download).
  4. Click Install.
  Do this only if the setup did not already add it. Having both can show the tools twice.

IF MAYA SHOWS NO "Wrapline MCP" MENU
  Open Maya's Script Editor, or simply drag  app\install_in_maya.py  into the Maya window.

RUN IT AGAIN (UPDATE OR REPAIR): double-click  1_START_HERE_Windows.bat  (or, after you deleted the download,
  %LOCALAPPDATA%\Wrapline\Setup\Update_or_Repair_Wrapline_MCP_for_Maya.bat).
  When the tool is already installed it asks:
    1 Update - installs this version over the old one (quick, nothing removed first)
    2 Repair - removes it from Maya, Claude, ChatGPT, Antigravity, DeepSeek and OpenCode first, then installs it again from scratch
    3 Cancel
  To update to a newer version, download the new zip and run its 1_START_HERE_Windows.bat.
UNINSTALL with one click, whichever you like: Windows Settings > Apps > Wrapline MCP for Maya, or Start menu > Wrapline MCP for Maya,
  or in Maya  Wrapline MCP > Uninstall > Everywhere, or in Cascadeur  Scripts > Wrapline MCP > Uninstall. It also deletes the tool's private Node.js and its small key and plan files. Your scenes and backups stay.

Safety is on each time Maya opens: bones can be selected but not changed, and skin weights are protected. To rig, untick
Safety in the Wrapline MCP menu. Files on your computer are only deleted after you press Delete in a pop-up.
Your scene is backed up before changes, and Undo works. The tool talks only to Maya on your own computer (127.0.0.1).
Claude and ChatGPT can run Python in Maya, so save your work before you ask for changes.

Support: support@wrapline.in    https://wrapline.in
Includes Node.js (MIT licence, https://nodejs.org), downloaded at setup if needed.
(c) 2026 Ajoy Pal (Wrapline). All rights reserved. See LICENSE.txt.
