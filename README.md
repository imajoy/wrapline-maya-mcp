# Wrapline MCP for Maya

**Wrapline MCP for Claude: a Model Context Protocol (MCP) server for Autodesk Maya.** Unofficial, free to use.

**Download and setup guide: [wrapline.in/maya-mcp](https://wrapline.in/maya-mcp)**

[![Website: Wrapline MCP for Claude](https://img.shields.io/badge/website-wrapline.in%2Fmaya--mcp-2563EB)](https://wrapline.in/maya-mcp) [![Free](https://img.shields.io/badge/price-free-1FA463)](https://wrapline.in/maya-mcp) ![Maya 2022+](https://img.shields.io/badge/Maya-2022%2B-0E1220) ![Windows and macOS](https://img.shields.io/badge/Windows%20%7C%20macOS-supported-555)

Made by Wrapline (wrapline.in), founded by Ajoy Pal. Lets Claude read and control a Maya running on the same computer.

![Claude making a bouncing cube animation in Maya](docs/demo.gif)

## The Wrapline MCP menu in Maya

![Wrapline MCP menu with Start bridge, Stop bridge and Safety lock](docs/menu.png)

## Why choose this Wrapline MCP

- **Easy to set up:** install the extension in Claude, drag one file into Maya, choose Start bridge
- **Careful with your work:** crash recovery copies, scene backups, and a safety lock for skin weights, the bone hierarchy and deleting bones, nodes or drivers
- **You stay in control:** the bridge is off each time Maya opens, and a dot shows whether it is running
- **Made to save Claude usage:** screenshots only when needed, and long results are shortened
- **Private:** no account, no Wrapline server, no data collected by Wrapline
- **Free to use**, with support at [wrapline.in/contact](https://wrapline.in/contact)

## Features

- **Control Maya from Claude:** read the scene, find nodes, run Python and set keyframes
- **Animation help:** read animation keys, flag likely pops, jumps and rotation flips, and fix them in one undo step (Wrapline MCP menu > Review animation > Fix all)
- **Senior animator guidance:** built-in notes on animation principles, rigs, mocap and Maya workflow, and short suggestions after each piece of work
- **Knows your tools:** knows every Wrapline tool, free and Pro (what it does, how it is used, what it needs), detects the ones installed in your Maya, and runs them from their own window like a person would (it asks you for the settings first), plus other useful tools (such as aTools) and the rig in the scene, and uses a matching tool only when the rig fits (for example AdvancedSkeleton Mocap Retarget); otherwise it works the plain way on controllers. This happens in the background, with no extra menu.
- **Rig safety:** finds animation controls; a safety lock blocks changes to skin weights and the bone hierarchy, and deleting or rewiring bones, nodes and drivers (bones can still be moved and keyed)
- **Visual checks:** screenshots of the viewport, including several frames to check motion
- **Crash protection:** recovery copies and scene backups kept beside your scene
- **Long jobs:** split into small steps, checked and saved one by one
- **Learns from corrections:** when you say a step was wrong, the AI saves a short lesson in a file on your computer (`.wrapline` folder in your user folder) and does not repeat the mistake, in Claude or ChatGPT
- **Runs locally:** Wrapline collects no data. Once a day Maya reads one public version file from GitHub to tell you about updates (menu: Check for updates, can be switched off)
- **Windows and macOS**, Maya 2022 or newer

## Maya versions

Supports Windows and macOS, with Maya 2022 or newer (Python 3).

## Not an Autodesk product

This is an independent tool by Wrapline. It is not an official Autodesk product and is not made,
endorsed or supported by Autodesk. Autodesk and Maya are trademarks of Autodesk, Inc.

## Privacy Policy

Wrapline does not collect, store, sell or share any information or data. There is no tracking,
no account and no Wrapline server. The bridge listens only on your own computer
(127.0.0.1, port 7007) and uses a secret token kept in your user folder.
When you ask Claude to work in Maya, the scene details, script output and screenshots it asks for
go to Claude as part of your conversation, under Anthropic's privacy terms. Scene backups stay
on your computer, in a claude_backups folder beside your scene.
The update notice only downloads a small public version file from GitHub and sends nothing about you. Switch it off in the Wrapline MCP menu.
Contact: support@wrapline.in

## What it can do

- Read scene info, run a scene health check, find nodes, read attributes and animation keys
- Set many keyframes in one step, and undo its own changes
- Take screenshots, including several frames to check motion
- Run any Python inside Maya, and save or back up the scene
- Fix flips, one-frame pops, half-frame keys, linear tangents and static channels on animation controls, as one undo step
- When the open file is a backup copy, the first change saves it as the next version beside your main file (for example Shot_V001 to Shot_V002) and work continues there
- Crash protection: before a change, saves a recovery copy that includes unsaved work (at most every
  5 minutes, only the newest is kept) in claude_backups. After a crash, Start bridge shows where it is.
- Saves your scene after each finished, checked piece of work. Tell Claude "don't save" to stop that.
- Saves space: recovery copies are deleted when the scene is saved; the copy from before the work
  is deleted when the plan completes or you choose Stop bridge. Backups you ask for stay.
- All copies go in one claude_backups folder beside your scene. The folder is removed when it has no
  files left.
- Back up your last saved scene file automatically before its first change in a Maya session

Claude can run **any** Python in Maya, including code that changes or deletes files. Save your work first.
The backup is a copy of the last saved file, so it does not include unsaved changes.

## Low usage

Screenshots are taken only when needed, and long results are shortened.

## When Maya is busy

If Maya does not respond within 10 seconds, nothing is run. If a command takes over a minute,
Claude is told it is still working and stops to tell you. The bridge does nothing while you are not using it.

## Running light

A small green dot blinks beside the **Claude** menu while the bridge is on, and a steady red dot
shows when it is off. The green dot stops blinking while Maya is busy. It runs inside Maya and uses no Claude usage.

## Long work

Claude splits long jobs into small steps, checks each one, and saves the progress for each scene
in a file on your computer, so work can continue in a later chat.

## Rig safety and checks

- **Safety lock** (on by default): blocks Claude from changing skin weights or the bone hierarchy, and from deleting or rewiring bones, nodes and drivers. Bones can still be selected, moved and keyed. Switch it in
  the Wrapline MCP menu. It covers normal Maya commands; keep your backups.
- Finds the rig's animation controls.
- Flags likely pops, sudden jumps and rotation flips.

## Ownership and license

© 2026 Ajoy Pal (Wrapline). All rights reserved. The Wrapline™ name and this logo are trademarks of
Wrapline. The tool is free to use, but you may not modify, resell or redistribute the tool or the logo
without written permission. See [LICENSE](LICENSE.md). Permission: support@wrapline.in

The user interface design is protected by copyright. You may not copy it or make a similar one without written permission. Wrapline may take legal action against violations.

## Setup

**Easiest way: the one-click setup.** It works in the Claude desktop app and the ChatGPT desktop app, and needs no Node.js install.

1. Download the zip for your computer from the [latest release](https://github.com/imajoy/wrapline-maya-mcp/releases/latest) and unzip it:
   `Wrapline_MCP_for_Maya_Windows.zip` or `Wrapline_MCP_for_Maya_Mac.zip`.
2. Double-click `1_START_HERE_Windows.bat` (Mac: `1_START_HERE_Mac.command`). It finds Maya 2022 or newer, Claude and ChatGPT (including where each really keeps its settings), adds the tool to each, checks the result,
   and ends with a list of anything still to do (for example "install the Claude desktop app, then run this setup again").
3. Quit Claude and ChatGPT completely and reopen them. Restart Maya.
4. In Maya choose **Wrapline MCP > Start bridge** (the dot blinks green), then say "check Maya".

On Windows the setup keeps a small copy of itself in `%LOCALAPPDATA%\Wrapline\Setup`, so the extracted folder and the zip are not needed afterwards (the setup deletes them for you when it finishes). If Maya, Claude or ChatGPT is not installed yet, install it later and double-click `Update_or_Repair_Wrapline_MCP_for_Maya.bat` in that folder.

Running the setup again when the tool is already installed asks you to choose **Update** (install this version over the old one) or **Repair** (remove it from Maya, Claude and ChatGPT first, then install it again from scratch). To get a newer version, download the new zip and run it.

To remove, run `Remove_Windows.bat` (Mac: `Remove_Mac.command`); your scenes and backups stay.
The setup is built from [`full-edition/`](full-edition/) in this repo.

## Repository layout

| Path | What it is |
| --- | --- |
| `maya/`, `server/`, `mcpb/`, `.claude-plugin/`, `skills/` | The plugin itself: Maya plug-in, MCP server, extension manifest, skill |
| `full-edition/` | The one-click setup for Windows and Mac: `templates/` (setup scripts, read-me files) and `build.py` |
| `version.json` | Current version, download links and "what's new"; the website reads it, and changing it starts the release robot |
| `.github/workflows/release.yml` | The release robot: builds both zips and publishes the GitHub release |
| `docs/` | Release notes (used as the release description) and images |
| `SECURITY.md` | How to report a problem |

The zip files are not stored in the repo; they are built and attached to each [release](https://github.com/imajoy/wrapline-maya-mcp/releases).

## Changes

- **1.5.4:** `maya_status` and `maya_check_scene` now start with one plain line, `wrapline_version`, that says which version you have, whether the chat side and the Maya side match (it warns if only one half was updated), and whether a newer version is out. The AI says it once early in each chat, so Claude and ChatGPT show the same version information that the Maya menu does.
- **1.5.3:** Every window the MCP opens is closed again: tool windows read by `maya_tool_window` close themselves, windows opened by `maya_run_tool_window` close when the job ends, and windows a script opens are reported and closed with the new `maya_close_windows` tool, which can also remove Agora's leftover `AGORA_COMMUNITY` group. The crash screen now looks at the real code, not at words inside text or comments, so a safe script that only mentions a risky word is no longer refused (real calls such as `flushUndo`, threads and `time.sleep` are still blocked). The tool-window reader finds a label above a field when none is on its row and marks fields without a readable name (`unclear_settings`) so the AI asks instead of guessing. The daily update check no longer uses a Python thread: it asks the system `curl` program and checks the answer with a Qt timer on Maya's main thread. New `maya_run_animo` tool runs the tested Animo tools (step, linear and auto tangents, reset pose) from the person's own Animo install on the selected controls, with undo and the safety lock watching. The AI now picks tools in one order (Wrapline tool, then Animo, then plain Maya) and works big jobs in small checked steps, stopping and reporting when a guard says STOP.
- **1.5.2:** The separate Claude-only edition (the `claude-only/` folder and its build script) is removed. There is one download for Windows and one for Mac; it sets up Claude and ChatGPT. The extension file inside the zip (`app/maya-bridge.mcpb`) stays as a fallback for Claude.
- **1.5.1:** ChatGPT and Codex now work in the full edition even when the app does not pass its setting to the tool: the full edition recognises them by their own name.
- **1.5.0:** The Maya menu is now **Wrapline MCP** (it works with Claude and ChatGPT). New update notice (a daily check, an Update available menu item and a pop-up; switch it off with Check for updates). Maya's own autosave is turned on (3 minutes) if it was off, auto-save is always on, backup copies are removed once the finished work is saved, and scripts that could crash Maya are refused. The AI keeps lessons from your corrections, decides the right tool itself and uses your own hotkey commands. New guide topics: graph cleanup on any rig or one channel, Maya's own tools, Animo, Agora Community Motion Trail, Pinterest references and using a skill, video, PDF or page.
- **1.4.9:** Studio Library saves now capture the preview with the controllers hidden (a picture sequence for an animation, one picture for a pose). Auto-save waits until Maya is idle, and the scene is saved before each step that changes it. For look-based work such as finger poses the AI reads the character and, when Pinterest is connected in Claude or ChatGPT, gathers references first.
- **1.4.8:** Studio Library: new `maya_studio_library` (read only: library folder, subfolders, saved items) and `maya_studio_library_save` (saves a pose or animation by name; animations are saved as Maya binary; an existing name is only replaced after a yes and the old copy is kept). Tools run from their window now select the nodes first and open the window afterwards, which fixes the Retarget failing with "Window already deleted". The AI always asks for a tool's options before running it, and screen control is a last resort for one click the bridge cannot do.
- **1.4.7:** When a tool is run from its window, the nodes are selected first, the MCP waits about a second so the tool notices them, checks the selection and only then presses the button. Before, the press came in the same instant and the Retarget stopped after a few frames. The guide now says screen control is a last resort, used for one click the bridge cannot do and then given back.
- **1.4.6:** The aTools "Animation Crash Recovery" pop-up is answered with "Maybe Later" automatically (it never presses Load). The check runs every 1.5 seconds from the moment the plug-in loads, whether or not the bridge is on, and only looks for that one pop-up.
- **1.4.5:** Action tools (Revert to Last Saved) work through `maya_run_tool_window`: their confirm pop-up is found and its button pressed by the MCP, after the person said yes in chat. Before, the pop-up waited for a click and Maya looked stuck.
- **1.4.4:** Fix for running a tool from its window: the window can rebuild itself after the settings are set, which made the Retarget press fail with "Internal C++ object already deleted". The window, settings and button are now found again right before the press.
- **1.4.3:** Wrapline tools now run from their own window. New tools `maya_tool_window` (opens a tool's window and reads its settings, options and buttons) and `maya_run_tool_window` (sets them and presses the button, with a backup first; `maya_status` shows `tool_run` while it runs). The AI asks you for the settings with options first, in Claude (multiple-choice question) or ChatGPT (numbered list). This replaces the chunked retarget of 1.4.0, which the crash guard still stopped, because the retarget tool does heavy work even for one frame. `maya_detect_tools` now reads both the free `wrapline` and the Pro `ajoy_tools` packages, lists how each tool is used, and lists `known_not_installed` Wrapline tools so the AI knows all 15 tools. The safety lock and crash guard do not watch a tool run from its window; the run is Wrapline's own code, `maya_undo` reverts it.
- **1.4.2:** The safety lock now matches how animators work: bones can be selected, moved, rotated, scaled, keyed and retargeted. Still blocked, and undone with a message: any change to a skin cluster, changing a bone's parent, deleting a bone or skin, and connecting or disconnecting a bone to anything other than animation curves (constraints, expressions, drivers). Menu label: Safety lock (skin, hierarchy, deleting).
- **1.4.1:** Works without Wrapline Pro. `maya_detect_tools` also reads the person's Maya shelves (names and commands only, nothing is run) and lists other retarget, IK/FK and bake tools as `shelf_tools`. The retarget route is now: the Wrapline tool, then a shelf tool that can be run safely, then the built-in constraint bake, which needs no tool. The same order applies to other jobs.
- **1.4.0:** The Wrapline retarget tool now runs in chunks of about 10 frames (the route from `maya_detect_tools` lists the chunks). Before, one long run hit the crash guard and the guide told the AI to give up on the tool; now a stopped chunk is undone and retried in smaller halves, and the AI checks the chunk boundaries at the end.
- **1.3.9:** The Windows setup only cleans up a normal download (a folder inside Downloads, Desktop or Temp). It never deletes a folder that has a `KEEP_THIS_FOLDER.txt` file in it or in any folder above it, or that sits inside a `.git` project, and it says so when it leaves a folder in place.
- **1.3.8:** The hidden cleanup helper now closes itself as soon as the folder is gone (and gives up after about 3 minutes instead of 20), so nothing keeps running after setup.
- **1.3.7:** Fixes the empty folder that could stay behind after setup: the cleanup helper started inside the folder it was deleting and kept it open itself. It now starts outside, so the extracted folder, its empty folders and the zip are removed. The same fix is applied to Remove.
- **1.3.6:** The Windows setup now removes the extracted download, its empty folders and the zip right after you press a key to close the setup window, using a cleanup that runs once nothing is using the folder, so nothing is left behind.
- **1.3.5:** The Windows setup now deletes the extracted download and the zip by default (no question), including the extra folder Windows makes when you use Extract All, and keeps trying until this window is closed so nothing is left behind. It keeps its own copy in `%LOCALAPPDATA%\Wrapline\Setup`, even when Maya, Claude or ChatGPT is not installed yet.
- **1.3.4:** The Windows setup keeps a small copy of itself (in `%LOCALAPPDATA%\Wrapline\Setup`), so the extracted download and the zip can be deleted at once, even when Maya, Claude or ChatGPT is not installed yet; install it later and double-click `Update_or_Repair_Wrapline_MCP_for_Maya.bat`. Running the setup again on a computer where the tool is already installed now asks: **Update** (install over the old one) or **Repair** (remove it from Maya, Claude and ChatGPT first, then install again from scratch). The window shows a step counter and a progress bar so it is always clear that it is working.
- **1.3.3:** When everything is installed and nothing is left to do, the Windows setup offers to delete the extracted download (and the zip beside it); it keeps a remover in `%LOCALAPPDATA%\Wrapline\Uninstall`. Notes added on which ChatGPT app to use and where to extract.
- **1.3.2:** The Windows start files now check that the "app" folder is there (and tell you to extract the zip if not), still work when PowerShell is not on the PATH, and a failed setup saves a log file on the Desktop to send to support.
- **1.3.1:** The Mac download is no longer labelled beta.
- **1.3.0:** Setup finds the folder the Claude app really uses (by looking for Claude's own profile files), installs there, saves the path it found and tells you which folder it used. Remove cleans every old location.
- **1.2.9:** Setup looks in every place Claude can keep its data (classic install, Store build, `Local\Claude-Data`), follows ChatGPT's `CODEX_HOME` setting, and checks each install afterwards.
- **1.2.8:** Setup also finds Claude's data folder in newer Store builds.
- **1.2.7:** Windows Remove works while Claude, ChatGPT and Maya are open: it stops the tool's background helper and shows each step. Remove from Maya also clears the start-up line the setup added.
- **1.2.6:** Windows setup shows a moving indicator and a "keep this window open" note.
- **1.2.5:** One-click setup installs Wrapline into Claude as a real extension (unpack, register, enable), so the tools show after one restart.
- **1.2.4:** Setup always adds Wrapline to Claude, even when an older Wrapline extension is already installed.
- **1.2.3:** Fix all handles crowded half-frame keys in the best order.
- **1.2.2:** Review > Fix all no longer fails with "Cannot move keys": each curve is handled on its own, and keys Maya cannot move are left as they are and reported.
- **1.2.1:** Fixed picking the selected mocap skeleton.
- **1.2.0:** With several mocap skeletons in the scene, Claude uses the selected one or asks which.
- **1.1.9:** Smarter: Claude checks which Wrapline tools and which rig are in the scene and uses the matching tool only when the rig fits. The crash guard stays on for every script.
- **1.1.8:** Remove also deletes the tool's small key and plan files.
- **1.1.7:** The repo holds the plugin and, in `full-edition/`, the build for the one-click setup (Windows and Mac).
- **1.1.5:** Undo works even after harmless selection steps (a screenshot or check) came after the change; the fix message says how many joint channels the safety lock skipped.
- **1.1.3 and earlier:** Fix all, versioned backups cleaned up when work is finished, undo fixes.

## Links

- [Wrapline MCP for Maya: download and install guide](https://wrapline.in/maya-mcp) (Wrapline MCP for Claude, free)
- [Wrapline: tools for 3D artists](https://wrapline.in)
- [Wrapline Free tools for Maya](https://wrapline.in/wrapline-free)
- [Support and contact](https://wrapline.in/contact)
- [Licence and permissions](https://wrapline.in/license)

## Report a problem

- In Maya: Wrapline MCP menu, then Report a problem
- Contact page: https://wrapline.in/contact
- GitHub: https://github.com/imajoy/wrapline-maya-mcp/issues

Say what you did, what happened, and your Maya version. Leave out private project files and names.
We receive only what you choose to send, and use it to answer you and fix the problem.

## Turn off or remove

- Maya: Wrapline MCP menu, then Stop bridge.
- To remove from Maya: **Wrapline MCP menu > Remove from Maya...**, then **Remove**. Your scenes and backups stay.
- To remove from Claude: uninstall the extension or plugin in the Claude desktop app.
