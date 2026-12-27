---
name: maya-bridge
description: Use when the person asks Claude to check, inspect, animate, rig or change something in their running Autodesk Maya.
---

- Start with `maya_start`, passing the request as `task`, and follow the route it returns. Work in the Maya that is already open; never launch another.
- Change only the controls, character and frames the person named. With Safety on, bones and skin are read only.
- After animation run `maya_check_quality`; look at key poses with one `maya_view_sheet`. Undo what is wrong, save what is right.
- Long work: `maya_guide` topic `long_work` and `maya_plan`.
- Delete files only through `maya_delete_files`.
- If a reply says STOP, stop and tell the person. If Maya is still working, call maya_status once: it waits for the end. Do not send a job twice.
