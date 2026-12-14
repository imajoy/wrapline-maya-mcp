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
2. In Maya choose Wrapline MCP > Start bridge (the dot blinks green).
3. Say: check Maya

What's new
- Studio Library previews: a saved animation gets a picture sequence and a saved pose gets a picture, both taken with the controllers hidden (your viewport is put back afterwards)
- Auto-save now waits until Maya is idle (no step or tool running, not playing, left alone for 5 seconds), and your work is saved before each step that changes the scene, so a crash loses at most one step
- When a job depends on how something should look (finger poses, expressions), the AI reads the character first and, if Pinterest is connected in Claude or ChatGPT, collects references before building the pose

If Claude does not show the tool: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick app/maya-bridge.mcpb (it cannot be installed by double-clicking).

Unofficial tool by Wrapline. Not made or endorsed by Autodesk, Anthropic or OpenAI. Wrapline collects no data.
Help: support@wrapline.in
