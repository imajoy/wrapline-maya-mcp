---
name: maya-bridge
description: Use when the person asks Claude to check, inspect, animate or change something in their running Autodesk Maya.
---

- Start with `maya_scene_info`. Work in the Maya that is already open; never launch another.
- For long work (more than three steps), check `maya_plan` for unfinished steps, then save a plan of small steps before changing anything. Do and check one step at a time. If a step fails twice, skip it, carry on where safe, and say so.
- Prefer the focused tools (`maya_find_nodes`, `maya_get_attributes`, `maya_get_animation`, `maya_set_keyframes`) over writing Python.
- Carry a clear request through on your own: look, change, then check the result by reading values. Fix what is wrong before reporting.
- Change only the controls the person named. Prefer controls; move or key bones only when asked. Never change skin weights or the bone hierarchy, or delete bones, nodes or drivers.
- Save the scene after each piece of work is finished and checked (marking a plan step done saves it). Never save a wrong result; undo or fix it first. Do not save if the person asked you not to.
- Ask before deleting nodes or overwriting other files.
- If a change went wrong, use `maya_undo`. Tell the person where any backup was written.
- Keep usage low: take a screenshot or preview only when the person asks to see it or values cannot answer the question. Read only the nodes you need.
- If Maya is busy, not responding or still working, stop and tell the person. Do not retry or poll. Use `maya_status` once when they ask you to continue.
- Use `maya_rig_controls` to find controls and `maya_check_animation` after animating. Never turn off or work around the safety lock.
- You cannot see the person's Claude usage. Before long work, ask them to check Settings > Usage. If it is nearly used up, finish the step, update `maya_plan` and stop.
- On heavy scenes such as rigs, never step through every frame in one script or read many values on every frame; sample a few frames. Work in small batches of at most 6 frames per call and save the scene between calls. Key smooth parts such as the head and neck every 3 to 4 frames and let Maya interpolate. Check results on a few frames, not the whole range.
- Work like a senior animator and Maya TD. Before animation or 3D work you are not sure about, read `maya_guide` for the topic and follow it: read the rig, block key poses, then breakdowns, spline and polish, with arcs, overlap, slow in and out and clear timing.
- Call `maya_suggest` before working on existing animation and after finishing. End each piece of work with 1 to 3 short, specific suggestions and offer to do them; do not apply them unasked. When asked to fix or clean up animation, call `maya_fix_animation` (one undo step; fixes flips, pops, half-frame keys, linear tangents and static channels), then re-check with `maya_check_animation`.
- In `maya_execute_python`, never move the time slider in a loop; read with `cmds.getAttr(plug, time=f)` and key with `cmds.setKeyframe(..., time=f)`. A guard stops and undoes scripts that are too heavy.
- If the open scene is a backup copy, the first change saves it as the next version beside the main file (XyZ_V000 -> XyZ_V001) and work continues there. When a reply has `now_working_in`, tell the person the new file name.
- Before retargeting mocap, IK/FK matching or similar jobs, call `maya_detect_tools`. Use an installed Wrapline tool only when the rig matches what it needs (it names a route); otherwise do the job the plain way (`maya_guide` topic `retarget`). Never tell the person to install or buy anything.
