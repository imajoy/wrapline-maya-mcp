# Wrapline MCP for Maya

**Wrapline MCP for Claude: a Model Context Protocol (MCP) server for Autodesk Maya.** Unofficial, free to use.

**Download and setup guide: [wrapline.in/maya-mcp](https://wrapline.in/maya-mcp)**

[![Website: Wrapline MCP for Claude](https://img.shields.io/badge/website-wrapline.in%2Fmaya--mcp-2563EB)](https://wrapline.in/maya-mcp) [![Free](https://img.shields.io/badge/price-free-1FA463)](https://wrapline.in/maya-mcp) ![Maya 2022+](https://img.shields.io/badge/Maya-2022%2B-0E1220) ![Windows and macOS](https://img.shields.io/badge/Windows%20%7C%20macOS-supported-555)

Made by Wrapline (wrapline.in), founded by Ajoy Pal. Lets Claude read and control a Maya running on the same computer.

![Claude making a bouncing cube animation in Maya](docs/demo.gif)

## The Wrapline MCP menu in Maya

<img src="docs/menu.png" width="266" alt="Wrapline MCP menu in Maya: bridge, Safety, updates, Connect a new AI app, About, Report a problem, Uninstall">

## Why choose this Wrapline MCP

- **Easy to set up:** one double-click; Maya and Cascadeur then connect by themselves when they open
- **Careful with your work:** crash recovery copies, scene backups, and Safety that keeps bones and skin from being changed until you unlock it
- **You stay in control:** only you can start or stop the bridge, and a dot in Maya shows whether it is running
- **Made to save Claude usage:** screenshots only when needed, and long results are shortened
- **Private:** no account needed and no data collected; only the optional sign-in for invited people keeps a mail ID
- **Free to use**, with support at [wrapline.in/contact](https://wrapline.in/contact)

## Features

- **Control Maya from Claude:** read the scene, find nodes, run Python and set keyframes
- **Animation help:** read animation keys, flag likely pops, jumps and rotation flips, and fix them in one undo step. Say "review my animation" in the chat: it checks every frame
- **Works with rigs:** finds the animation controls on AdvancedSkeleton and other rigs, and works on one character at a time
- **Knows your tools:** knows every Wrapline tool, free and Pro (what it does, how it is used, what it needs), detects the ones installed in your Maya, and runs them from their own window like a person would (it asks you for the settings first), plus other useful tools (such as aTools) and the rig in the scene, and uses a matching tool only when the rig fits (for example AdvancedSkeleton Mocap Retarget); otherwise it works the plain way on controllers. This happens in the background, with no extra menu.
- **Safety:** bones can be selected but not changed, and skin is protected, until you untick Safety in the menu. Files are only deleted after you press Delete in a pop-up in Maya
- **Visual checks:** screenshots of the viewport, including several frames to check motion
- **Crash protection:** recovery copies and scene backups kept beside your scene
- **Long jobs:** split into small steps, checked and saved one by one
- **Smart features, by invitation:** learns what each control of a rig does, hand poses that fit the rig, checks for body parts that go through each other, a full check from all sides, model, texture and effect checks, craft guides and knowledge pages. Sign in once in Maya: menu Wrapline MCP > About > Sign in. Questions: support@wrapline.in
- **Runs locally:** without the optional sign-in Wrapline collects no data. It only reads a small public version file from GitHub
- **Windows and macOS**, Maya 2022 or newer; also without Maya, for Cascadeur or Blender only

## Maya versions

Works with Maya 2022, Maya 2023, Maya 2024, Maya 2025, Maya 2026 and Maya 2027, on Windows and macOS. One download covers all of them.

See the [Maya MCP versions table and setup guide](https://wrapline.in/maya-mcp).

## Cascadeur, basic support

This is new and a first version: work on a copy of your scene, and write to support@wrapline.in if something does not work. It needs Cascadeur 2026.2 or newer. Maya can stay closed.

1. Open your scene in Cascadeur.
2. It connects by itself when Cascadeur opens. If it does not, choose **Scripts > MCP > Start script server** in Cascadeur.
3. Say: check my Cascadeur scene

It reads the scene, rig controls and keys, finds pops, jumps, flips, sliding and sunken feet, sets keys on the controls you name (one undo step, two when the clip gets longer), takes a picture of the view, and runs short scripts that are checked first. Before you use AutoPhysics it shows which feet and hands hold the body, where it is in the air and where a sliding foot would turn into a jump, and it can set support and keep a pose. It can save a new version beside your file, never over one, and take back its own last step. Opening, importing, exporting, and the AutoPhysics and Snap buttons stay in your hands. The free version of Cascadeur saves only .casc files; FBX export needs a paid plan of Cascadeur. Save your scene before bigger work.

Everything goes only to the Cascadeur on your own computer (127.0.0.1, port 8765), and only the job itself: no account, key, mail ID or notes. Cascadeur also has an MCP of its own. Both use the same script server, so they can be on together, but let only one AI change a file at a time. If another AI or you change the scene, this tool stops and looks again before it writes.

Cascadeur's script server has no password, so choose **Stop script server** there when you are finished.

## Not an Autodesk product

This is an independent tool by Wrapline. It is not an official Autodesk product and is not made,
endorsed or supported by Autodesk. Autodesk and Maya are trademarks of Autodesk, Inc.
It is also not made or endorsed by Nekki, the maker of Cascadeur.

## Privacy Policy

Without the optional sign-in, Wrapline does not collect, store, sell or share any information or data.
There is no tracking, and no account is needed. The bridge listens only on your own computer
(127.0.0.1, port 7007 to 7016, one for each open Maya) and uses a secret token kept in your user folder.
When you ask Claude to work in Maya or Cascadeur, the scene details, script output and screenshots it asks for
go to Claude as part of your conversation, under Anthropic's privacy terms. Scene backups stay
on your computer, in a claude_backups folder beside your scene.
The update notice downloads a small public version file from GitHub. Nothing about you or your scene is sent. Only if you use the optional sign-in for invited people, Wrapline keeps your mail ID, computer name and last use. Nothing from your scenes is ever sent to Wrapline. Knowledge pages stay in memory and are not saved on your computer. On Windows, the button beside Check for updates in the Wrapline MCP menu switches the notice off; Maya then only checks whether this version is still supported. When you are signed in, the smart features and pages come from Wrapline when a job needs them; they stay in memory, and Maya accepts them only if they belong exactly to your version. When you are signed in and a YouTube link is used as a reference, the tool asks YouTube whether that video exists; only the link is sent.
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

A small green dot blinks beside the **Wrapline MCP** menu while the bridge is on, and a steady red dot
shows when it is off. The green dot stops blinking while Maya is busy. It runs inside Maya and uses no Claude usage.

## Long work

Claude splits long jobs into small steps, checks each one, and saves the progress for each scene
in a file on your computer, so work can continue in a later chat.

## Rig safety and checks

- **Safety** (on each time Maya opens): bones can be selected but not moved, keyed, renamed or re-parented, and skin weights cannot change. If something is stopped, a pop-up says so. Untick Safety in the Wrapline MCP menu to rig. It covers work done through the tool; keep your backups.
- **Deleting files:** always asks you in a pop-up first, and uses the Recycle Bin.
- Finds the rig's animation controls.
- Flags likely pops, sudden jumps and rotation flips.

## Ownership and license

© 2026 Ajoy Pal (Wrapline). All rights reserved. The Wrapline™ name and this logo are trademarks of
Wrapline. The tool is free to use, but you may not modify, resell or redistribute the tool or the logo
without written permission. The knowledge pages are private. See [LICENSE](LICENSE.md). Permission: support@wrapline.in

The user interface design is protected by copyright. You may not copy it or make a similar one without written permission. Wrapline may take legal action against violations.

## Setup

**Easiest way: the one-click setup.** It works in the Claude desktop app, the ChatGPT desktop app, Google Antigravity, DeepSeek Harness (the DeepSeek desktop app) and OpenCode, and needs no Node.js install.

1. Download the zip for your computer from the [latest release](https://github.com/imajoy/wrapline-maya-mcp/releases/latest) and unzip it:
   `Wrapline_MCP_for_Maya_Windows.zip` or `Wrapline_MCP_for_Maya_Mac.zip`.
2. Double-click `1_START_HERE_Windows.bat` (Mac: `1_START_HERE_Mac.command`). It finds Maya 2022 or newer, Claude, ChatGPT, Antigravity, DeepSeek and OpenCode (including where each really keeps its settings), adds the tool to each, checks the result,
   and ends with a list of anything still to do (for example "install the Claude desktop app, then run this setup again").
3. The setup closes Maya, Cascadeur, Claude, ChatGPT and Antigravity and opens them again for you. If a scene is not saved, they ask first.
4. Maya and Cascadeur connect by themselves (in Maya the dot beside **Wrapline MCP** blinks green; **Stop bridge** in that menu turns it off until Maya opens again), then say "check Maya".

Later updates start inside Maya: click **Wrapline MCP > Update**. You stay in Maya and see the progress.

Each person needs the setup on their own computer. ChatGPT must be the desktop app, on an account or workspace that allows local tools. If an app cannot reach Maya, double-click `Check_Connection_Windows.bat` (Mac: `Check_Connection_Mac.command`): it says what is missing and saves a short report.

On Windows the setup keeps a small copy of itself in `%LOCALAPPDATA%\Wrapline\Setup`, so the extracted folder and the zip are not needed afterwards (the setup deletes them for you when it finishes). If Maya, Claude or ChatGPT is not installed yet, install it later and double-click `Update_or_Repair_Wrapline_MCP_for_Maya.bat` in that folder.

On Windows, running the setup again updates the tool by itself; the same version again repairs it (removes it from Maya, Claude, ChatGPT, Antigravity, DeepSeek and OpenCode first, then installs it from scratch). On Mac you choose Update or Repair. To get a newer version, download the new zip and run it.

The uninstaller comes with the setup, there is no extra file to keep. Use whichever you like; your scenes and backups stay:

- Windows: **Settings > Apps > Wrapline MCP for Maya > Uninstall**, or **Start menu > Wrapline MCP for Maya**
- Mac: **Uninstall Wrapline MCP for Maya** in the Applications folder of your home folder
- In Maya: **Wrapline MCP > Uninstall...** In Cascadeur: **Scripts > Wrapline MCP > Uninstall**

The setup is built from [`full-edition/`](full-edition/) in this repo.

## Repository layout

| Path | What it is |
| --- | --- |
| `maya/`, `server/`, `mcpb/`, `.claude-plugin/`, `skills/` | The plugin itself: Maya plug-in, MCP server, extension manifest, skill |
| `full-edition/` | The one-click setup for Windows and Mac: `templates/` (setup scripts, read-me files) and `build.py` |
| `version.json` | Current version, download links and "what's new"; the website reads it, and changing it starts the release robot |
| `.github/workflows/release.yml` | The release robot: builds both zips and publishes the GitHub release |
| `knowledge/` | A short note: the knowledge pages are by invitation |
| `docs/` | Release notes (used as the release description) and images |
| `SECURITY.md` | How to report a problem |

The zip files are not stored in the repo; they are built and attached to each [release](https://github.com/imajoy/wrapline-maya-mcp/releases).

## Changes

- **1.6.7:** New, early support: works in DeepSeek Harness too, DeepSeek's own desktop app. The setup finds it and connects it by itself, also while it is open. New: works in OpenCode too, the free desktop app and terminal. The setup finds it and connects it by itself. New: Wrapline MCP > Connect a new AI app, in Maya. Installed another AI app later? One click adds the tool to it. Maya stays open, and apps that have the tool are left alone. Long answers now arrive complete in Google Antigravity and ChatGPT, in parts, so every AI works with all notes. Windows setup: its window closes by itself again when Google Antigravity is installed, and Antigravity no longer writes into it. Windows setup: no more "The batch file cannot be found" at the end. The update notice waits until Maya has finished opening, so it no longer flickers. Maya always connects by itself now, so the Start with Maya switch is gone. Stop bridge turns it off until Maya is opened again.
- **1.6.6:** New: works in Google Antigravity too, so you can go on there when Claude or ChatGPT has reached its limit. Uninstall with one click from Windows Settings, the Start menu, the Mac, Maya and Cascadeur. Start with Maya: works also after a quick restart, and your choice is kept even when Maya closes badly. Motion trail: Agora Community comes first always, also for several controls and long scenes. New poses in Cascadeur after AutoPhysics no longer keep the old movement between them. Stronger protection against scripts that could close Maya or switch off its undo.
- **1.6.5:** Fixed: Maya could stay "busy" for ever after a script gave an answer that could not be sent; Start bridge now also clears such a job. Cascadeur: AutoPhysics can be read on rigged characters, sliding and sunken feet are found, targets out of reach are refused, creating objects is blocked (it closed Cascadeur), new frames play, a new character with one key can be read, motion runs smoothly into a new key, undo works several times in a row, clearer messages. Maya and Cascadeur connect by themselves when they open (both can be switched off), up to 10 Cascadeurs at once, works without Maya, the optional sign-in too (the Sign_in file in the download, or in Cascadeur Scripts > Wrapline MCP). New for Cascadeur: save as a new version, take back a step, plan shown (Free, Indie, Pro), and nothing is written when somebody else changed the scene.
- **1.6.4:** New: basic support for Cascadeur 2026.2 or newer (read the scene, check the animation, prepare AutoPhysics, set keys, take a picture, short scripts). Smart features and knowledge pages are by invitation: menu Wrapline MCP > About > Sign in, then type your mail ID. Everything else works for everyone without it. Fixed: an older copy could stay in Claude after an update, and Maya then said "Update not finished"; the setup now removes every older copy of this tool. Very old versions can now ask for an update before they go on.
- **1.6.3:** Learns your rig before it poses or animates: what each control really bends, sliders, blend shapes, and how far the skin stays good. New hand poses for any rig (fist, point, pinch, grip round a prop and more) that stop where skin touches. Measures where hands, arms and legs go through the body, each other or a prop, and gives a way out that was already tried. Close pictures of hands and face. After every animation it watches the whole move twice from side, front, back and top with motion trails, and finds jitter, flipping elbows and knees and wrong fingers. Recognises whether a person or an animal is in the scene and reads the matching notes. Suggests one fitting camera at the end; builds it only when you say yes. Fixed: Auto Key no longer writes extra keys while a script runs. Update from inside Maya: one click, a progress bar, then Maya, Claude and ChatGPT close and open again by themselves. Several Mayas can be open at once and each chat stays with one. Motion trail in one call. Movement from Maya to Blender and back onto the rig. Only a person can start or stop the bridge. Deleting on shared drives offers a choice and says why something was left. Requests in Hindi find their notes. Nothing runs while an update is only half done.
- **1.6.2:** Fixed: Claude could say that it cannot read the knowledge pages; now they open in every chat, however Maya was checked first. Says plainly what is wrong when the pages cannot open: Maya closed, update check off, or a network that blocks GitHub. Arms: a hand that touches nothing uses FK, IK only while it holds or leans on something. The quality check asks about a hand left in IK while it seems to touch nothing. Room for more knowledge pages.
- **1.6.1:** Fixed: a new chat now gets the matching knowledge pages again; before, each page came only once until the app was restarted. New knowledge pages arrive by themselves within minutes, with no restart of Claude or ChatGPT. ChatGPT and Claude look up timing and poses for animation questions too, not only when you ask to animate. Understands 180-degree and 180 degree as the same thing, and asks for the real job after a plain check Maya. Realistic moves start from your mocap or a real recorded take instead of a few key poses.
- **1.6.0:** Reads the newest knowledge pages and the version number also on networks that block one of GitHub's addresses, and does not slow down without internet. The pages are read live and never saved on your computer. New pages with frame-by-frame plans: fight moves, acrobatics, everyday actions, acting and gestures, and choices that make a character special.
- **1.5.9:** Picks the matching page of the knowledge folder by itself and applies its numbers to your character's height and frame rate. New pages for idles, transitions, walks and runs, jumps, game moves, faces, hands, creatures, tentacles, skin repair and LODs. The check after animating now also covers walks, runs, idles, starts and stops: hip timing, weight over the standing foot, chest against hips, arms against legs, frozen or too quick idles, a foot that lifts before the hips move, a body that stops together with the foot. It puts the root cause first. Far fewer false warnings about feet: sliding, under the floor and floating are measured only when they are real. Sees whether a scene holds no animation, a few poses, hand keys or mocap, and chooses the way of working from that. Review animation left the Maya menu; ask for it in the chat.
- **1.5.8:** Modeling, texturing, rigging and FX: public craft pages in the knowledge folder, read in their newest version, and a check for models, UVs, textures and effect settings. Writes a whole animation in one step, with delay for overlap and clean loops. After animating, every frame is checked: gravity, push, landing, balance, arcs, jumps, floor contact, hands inside the body, stretched or wrongly bent limbs and missing overlap; what it finds is fixed and checked again. One picture shows the whole move and the path of every main part. Realistic unless you ask for cartoon. Without a reference it can study two itself; say "no search" to skip that. Limits follow how fast your scene runs. Maya's commands and tools can be searched in plain words. Undo really takes back a Wrapline tool run. Safety also guards bones that a constraint drives, no longer stops a foot roll and opens no pop-up. Setup, Update and Repair really close Claude and ChatGPT and open them again; Maya is only asked to close, never forced. Saving a scene no longer blocks another tool's own clean-up. The Update button opens the download page.
- **1.5.7:** The chat now waits until a long job or a Wrapline tool has really finished, then gives the result. Reads the warnings and errors Maya shows, so it finds the real cause when something fails. Looks up commands in your own Maya version instead of guessing, and suggests the right one after a mistake. New object check: what an object is, what drives it, its constraints, materials and history. New "Start with Maya" switch in the menu, off until you turn it on.
- **1.5.6:** Fixes Safety stopping normal animation on rigs with a spline IK spine: movement made by the IK itself is no longer seen as a change to a bone, while real bone changes are still stopped. Safety now also stops every change to skin weights. Friendlier, shorter, wittier replies in your own language that match your mood; say "talk professionally" for a formal tone. Uses the animation and rigging skills installed in your app by itself when they fit. Recognises more spellings of rig controls. New logo. A clearer menu with the version and state at the top and easy-to-see on/off switches, and a red UPDATE mark plus a notice each time Maya opens while a newer version is out. Delete questions now appear above other windows, and the chat waits for your answer. Undo works again after a check. Faster on heavy scenes. Maya is protected better from overload: a job stops by itself when memory runs low or one command would make a huge mesh.
- **1.5.5:** Safety now keeps bones selectable but unchanged until you unlock it, and tells you when it stops something. Files are only deleted after you confirm in Maya. New checks for animation quality, rigs, bones and skin weights, skin fixes, and a picture of a pose from all sides. Works on one character at a time in scenes with several. Lighter on heavy scenes, and stops earlier when Maya is at risk. No notes are saved on your computer apart from backups and the progress of a job. A connection check is included in the download.
- **1.5.4:** Shows your version, whether both halves match, and whether an update is out.

Older versions are on the [releases page](https://github.com/imajoy/wrapline-maya-mcp/releases).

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

- Maya: Wrapline MCP menu, then Stop bridge. Only you can start or stop it, by hand: the AI is refused.
- To uninstall: **Wrapline MCP menu > Uninstall...**, then **Everywhere** (or **Only here** for this Maya). Your scenes and backups stay.
- To remove from Claude: uninstall the extension or plugin in the Claude desktop app.
