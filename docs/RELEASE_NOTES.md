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
- Retargeting with the Wrapline AdvancedSkeleton Mocap Retarget tool now runs in small chunks of frames, so Maya's crash guard no longer stops it on a long clip and the AI keeps using your tool instead of switching to another method
- If the guard stops a chunk, that chunk is undone and run again as two smaller halves; the AI checks the frames at each chunk boundary when it is done

If Claude does not show the tool: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick app/maya-bridge.mcpb (it cannot be installed by double-clicking).

Unofficial tool by Wrapline. Not made or endorsed by Autodesk, Anthropic or OpenAI. Wrapline collects no data.
Help: support@wrapline.in
