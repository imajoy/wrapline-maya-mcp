# Wrapline MCP for Maya

**Maya MCP for Claude: a Model Context Protocol (MCP) server for Autodesk Maya.** Unofficial, free to use.

**Download and setup guide: [wrapline.in/maya-mcp](https://wrapline.in/maya-mcp)**

[![Website: Maya MCP for Claude](https://img.shields.io/badge/website-wrapline.in%2Fmaya--mcp-2563EB)](https://wrapline.in/maya-mcp) [![Free](https://img.shields.io/badge/price-free-1FA463)](https://wrapline.in/maya-mcp) ![Maya 2022+](https://img.shields.io/badge/Maya-2022%2B-0E1220) ![Windows and macOS](https://img.shields.io/badge/Windows%20%7C%20macOS-supported-555)

Made by Wrapline (wrapline.in), founded by Ajoy Pal. Lets Claude read and control a Maya running on the same computer.

![Claude making a bouncing cube animation in Maya](docs/demo.gif)

## The Claude menu in Maya

![Claude menu with Start bridge, Stop bridge and Safety lock](docs/menu.png)

## Why choose this Maya MCP

- **Easy to set up:** run the one-click setup (it finds Maya, Claude and ChatGPT for you), then choose Start bridge in Maya
- **Careful with your work:** crash recovery copies, scene backups, and a safety lock for joints and skin weights
- **You stay in control:** the bridge is off each time Maya opens, and a dot shows whether it is running
- **Made to save Claude usage:** screenshots only when needed, and long results are shortened
- **Private:** no account, no Wrapline server, no data collected by Wrapline
- **Free to use**, with support at [wrapline.in/contact](https://wrapline.in/contact)

## Features

- **Control Maya from Claude:** read the scene, find nodes, run Python and set keyframes
- **Animation help:** read animation keys, flag likely pops, jumps and rotation flips, and fix them in one undo step (Claude menu > Review animation > Fix all)
- **Senior animator guidance:** built-in notes on animation principles, rigs, mocap and Maya workflow, and short suggestions after each piece of work
- **Rig safety:** finds animation controls; a safety lock blocks changes to joints and skin weights
- **Visual checks:** screenshots of the viewport, including several frames to check motion
- **Crash protection:** recovery copies and scene backups kept beside your scene
- **Long jobs:** split into small steps, checked and saved one by one
- **Runs locally:** Wrapline collects no data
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

- **Safety lock** (on by default): blocks Claude from changing joints and skin weights. Switch it in
  the Claude menu. It covers normal Maya commands; keep your backups.
- Finds the rig's animation controls.
- Flags likely pops, sudden jumps and rotation flips.

## Ownership and license

© 2026 Ajoy Pal (Wrapline). All rights reserved. The Wrapline™ name and this logo are trademarks of
Wrapline. The tool is free to use, but you may not modify, resell or redistribute the tool or the logo
without written permission. See [LICENSE](LICENSE.md). Permission: support@wrapline.in

The user interface design is protected by copyright. You may not copy it or make a similar one without written permission. Wrapline may take legal action against violations.

## Setup

Works with the Claude desktop app and the ChatGPT desktop app. Other apps, including Claude Code in a terminal, are refused.

1. Download `Wrapline_MCP_for_Maya.zip` from the latest release and unzip it.
2. Windows: double-click `1_START_HERE_Windows.bat`. Mac: double-click `1_START_HERE_Mac.command`.
   The setup finds Maya, Claude and ChatGPT, adds the tool to each, fetches a small private Node.js if needed (nothing to install by hand), and lists anything still to do (for example "install the Claude desktop app, then run this again").
3. Quit Claude / ChatGPT completely and reopen them. Restart Maya.
4. In Maya choose **Claude > Start bridge** (the dot blinks green), then say "check Maya".

A `.mcpb` file cannot be installed by double-clicking. If the setup did not add it to Claude, install by hand: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick `app/maya-bridge.mcpb`.

## Links

- [Wrapline MCP for Maya: download and install guide](https://wrapline.in/maya-mcp) (Maya MCP for Claude, free)
- [Wrapline: tools for 3D artists](https://wrapline.in)
- [Wrapline Free tools for Maya](https://wrapline.in/wrapline-free)
- [Support and contact](https://wrapline.in/contact)
- [Licence and permissions](https://wrapline.in/license)

## Report a problem

- In Maya: Claude menu, then Report a problem
- Contact page: https://wrapline.in/contact
- GitHub: https://github.com/imajoy/wrapline-maya-mcp/issues

Say what you did, what happened, and your Maya version. Leave out private project files and names.
We receive only what you choose to send, and use it to answer you and fix the problem.

## Turn off or remove

- Maya: Claude menu, then Stop bridge.
- To remove from Maya: **Claude menu > Remove from Maya...**, then **Remove**. Your scenes and backups stay.
- To remove from Claude: uninstall the extension or plugin in the Claude desktop app.
