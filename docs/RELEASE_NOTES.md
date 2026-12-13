One-click setup for Windows and Mac. It finds Maya, Claude and ChatGPT, adds the tool to each, and lists anything still to do. No Node.js to install.

Download
- Windows: Wrapline_MCP_for_Maya_Windows.zip, then double-click 1_START_HERE_Windows.bat
- Mac: Wrapline_MCP_for_Maya_Mac.zip, then double-click 1_START_HERE_Mac.command

You need
- Autodesk Maya 2022 or newer
- The Claude desktop app and/or the ChatGPT desktop app, installed and opened once (Microsoft Store: the app named ChatGPT, not ChatGPT Classic or Beta)
- Extract the zip first (right-click > Extract All) to any normal folder on any drive; Maya can be installed later and the setup run again

After setup
1. Quit Claude and ChatGPT completely and reopen them. Restart Maya.
2. In Maya choose Claude > Start bridge (the dot blinks green).
3. Say: check Maya

What's new
- Windows: setup keeps its own small copy, so you can delete the extracted folder and the zip right away, even if Maya, Claude or ChatGPT is not installed yet
- Windows: run setup again any time and choose Update or Repair (Repair removes the tool from Maya, Claude and ChatGPT first, then installs it again)
- Windows: a step counter and progress bar show that setup is still working
- Setup offers to delete the download folder and keeps a remover in your user folder
- Clearer start on Windows: it checks the download was fully extracted, works on PCs where PowerShell is not on the PATH, and saves a log file on the Desktop if setup fails
- Setup finds the folder Claude really uses, installs there, checks the result and tells you which folder it used
- Remove works while Claude, ChatGPT and Maya are open, and cleans every old location
- Windows setup shows a moving indicator while it works
- Smarter Claude: it detects your Wrapline tools and the rig in the scene, and uses a matching tool only when the rig fits
- Fix all: fixes pops, flips, half-frame keys and static channels in one undo step; joints and skin stay protected
- ChatGPT desktop app supported: if one app hits its limit, carry on in the other ("Check the Maya plan and continue")
- Old backups are cleaned up when work is finished

If Claude does not show the tool: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick app/maya-bridge.mcpb (it cannot be installed by double-clicking).

Unofficial tool by Wrapline. Not made or endorsed by Autodesk, Anthropic or OpenAI. Wrapline collects no data.
Help: support@wrapline.in
