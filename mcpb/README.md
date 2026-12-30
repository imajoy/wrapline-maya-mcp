# Wrapline MCP for Maya

**Wrapline MCP for Claude: a Model Context Protocol (MCP) server for Autodesk Maya.** Unofficial, free to use.

**Download and setup guide: [wrapline.in/maya-mcp](https://wrapline.in/maya-mcp)**

[![Website: Wrapline MCP for Claude](https://img.shields.io/badge/website-wrapline.in%2Fmaya--mcp-2563EB)](https://wrapline.in/maya-mcp) [![Free](https://img.shields.io/badge/price-free-1FA463)](https://wrapline.in/maya-mcp) ![Maya 2022+](https://img.shields.io/badge/Maya-2022%2B-0E1220) ![Windows and macOS](https://img.shields.io/badge/Windows%20%7C%20macOS-supported-555)

Made by Wrapline (wrapline.in), founded by Ajoy Pal. Lets Claude read and control a Maya running on the same computer.

![Claude making a bouncing cube animation in Maya](docs/demo.gif)

## The Wrapline MCP menu in Maya

![Wrapline MCP menu in Maya with the version, bridge, Safety and update switches](docs/menu.png)

## Why choose this Wrapline MCP

- **Easy to set up:** install the extension in Claude, drag one file into Maya, choose Start bridge
- **Careful with your work:** crash recovery copies, scene backups, and a safety lock for skin weights, the bone hierarchy and deleting bones, nodes or drivers
- **You stay in control:** the bridge is off each time Maya opens, and a dot shows whether it is running
- **Made to save Claude usage:** screenshots only when needed, and long results are shortened
- **Private:** no account needed and no data collected; only the optional sign-in keeps a mail ID
- **Free to use**, with support at [wrapline.in/contact](https://wrapline.in/contact)

## Features

- **Control Maya from Claude:** read the scene, find nodes, run Python and set keyframes
- **Animation help:** read animation keys and flag likely pops, jumps and rotation flips
- **Rig safety:** finds animation controls; a safety lock blocks changes to skin weights and the bone hierarchy, and deleting or rewiring bones, nodes and drivers (bones can still be moved and keyed)
- **Visual checks:** screenshots of the viewport, including several frames to check motion
- **Crash protection:** recovery copies and scene backups kept beside your scene
- **Long jobs:** split into small steps, checked and saved one by one
- **Runs locally:** without the optional sign-in Wrapline collects no data
- **Windows and macOS**, Maya 2022 or newer

## Maya versions

Supports Windows and macOS, with Maya 2022 or newer (Python 3).

## Not an Autodesk product

This is an independent tool by Wrapline. It is not an official Autodesk product and is not made,
endorsed or supported by Autodesk. Autodesk and Maya are trademarks of Autodesk, Inc.

## Privacy Policy

Without the optional sign-in, Wrapline does not collect, store, sell or share any information or data.
There is no tracking, and no account is needed. Only if you use the optional sign-in, Wrapline keeps your mail ID, computer name and last use. Nothing from your scenes is ever sent to Wrapline. The bridge listens only on your own computer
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

The easiest way is the one-click setup from [wrapline.in/maya-mcp](https://wrapline.in/maya-mcp): it sets up Claude and ChatGPT. By hand, for the Claude desktop app:

You also need Node.js 18 or newer. The plugin version runs in Claude desktop tasks on your computer,
not in ordinary chat.

1. Install this plugin in Claude.
2. Download the `maya` folder, then drag `install_in_maya.py` into the Maya viewport. Keep `claude_bridge.py` next to it.
3. A "Wrapline MCP" menu appears in Maya with a red dot. The bridge is off each time Maya opens, and stops after the computer sleeps or hibernates:
   choose **Wrapline MCP > Start bridge** (the dot blinks green), then ask Claude to "check Maya".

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
