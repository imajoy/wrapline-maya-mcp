---
name: maya-bridge
description: Use when the person asks Claude to check, inspect, animate or change something in their running Autodesk Maya.
---

- Start with `maya_scene_info`. Work in the Maya that is already open; never launch another.
- Prefer the focused tools (`maya_find_nodes`, `maya_get_attributes`, `maya_get_animation`, `maya_set_keyframes`) over writing Python.
- Carry a clear request through on your own: look, change, then check the result with values or `maya_preview_frames`. Fix what is wrong before reporting.
- Change only the controls the person named. Do not edit joints or skin weights unless asked.
- Ask before deleting nodes, overwriting files or saving.
- If a change went wrong, use `maya_undo`. Tell the person where any backup was written.
