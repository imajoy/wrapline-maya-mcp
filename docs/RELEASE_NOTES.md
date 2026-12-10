# Wrapline MCP for Maya 1.3.1

Lets Claude (and ChatGPT) read and control the Maya running on your computer. Unofficial, free, no data collected by Wrapline.

## What's new in 1.3.1
- The Mac version is final, no longer labelled beta.
- **Setup finds where Claude really lives.** The one-click setup now looks in every place Claude can keep its data (classic install, Microsoft Store build, Local\Claude-Data), picks the folder that holds Claude's own profile files, installs the extension there and tells you which folder it used. Fixes the case where the tool was installed but Claude never showed it.
- **Checks its own work.** After installing, it confirms the extension in each Claude folder and the entry in ChatGPT (it follows ChatGPT's CODEX_HOME setting), and warns in yellow if something could not be confirmed.
- **Remove works properly on Windows.** It stops the tool's background helper, shows each step, and cleans every old location. Remove from Maya also clears the start-up line.
- **Windows setup shows progress** (moving indicator, "keep this window open").
- **Smarter Claude.** Claude detects Wrapline / Wrapline Pro tools, other tools such as aTools, and the rig in the scene, and uses a matching tool only when the rig fits (for example AdvancedSkeleton Mocap Retarget). With several mocap skeletons it uses the selected one or asks which.
- **Review > Fix all** no longer fails with "Cannot move keys".

## Download
- `Wrapline_MCP_for_Maya_Windows.zip` - Windows one-click setup (Claude and ChatGPT desktop apps)
- `Wrapline_MCP_for_Maya_Mac.zip` - macOS

## How to install
1. Unzip, then double-click `1_START_HERE_Windows.bat` (Mac: `1_START_HERE_Mac.command`) and keep the window open until it says finished.
2. Quit Claude and ChatGPT completely and reopen them. Restart Maya.
3. In Maya choose Claude > Start bridge (green dot), then say "check Maya".

Update: download the new zip and run the setup again. Remove: run `Remove_Windows.bat` (Mac: `Remove_Mac.command`); your scenes and backups stay.

Needs Maya 2022 or newer. Not made or endorsed by Autodesk, Anthropic or OpenAI.
