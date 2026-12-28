# (c) 2026 Ajoy Pal (Wrapline). All rights reserved. Do not modify, resell or redistribute without permission.
"""Claude bridge for Maya. Listens on 127.0.0.1 only; needs the token in your user folder."""
# Origin mark (Wrapline, Ajoy Pal): WL-AEF79264803E
import contextlib
import ctypes
import glob
import html
import io
import json
import math
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
import traceback
import base64
import builtins

import maya.cmds as cmds
import maya.utils
import maya.mel
import maya.api.OpenMaya as om

HOST, PORT = "127.0.0.1", 7007
TOKEN_FILE = os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"),
                          ".claude_maya_token")


def _token():
    if not os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "w") as handle:
            handle.write(secrets.token_hex(24))
    with open(TOKEN_FILE) as handle:
        return handle.read().strip()


LOCK_ITEM = "wraplineSafetyItem"
LOCK_VAR = "claudeSafetyLock"
LOCKED = ("Safety is on, so bones can be selected but not changed. To rig or edit bones or skin, the person must unlock Safety "
          "in Maya: Wrapline MCP menu > Safety. Tell them this in one line, wait, and do not try another way.")


def _lock_on():
    return not cmds.optionVar(exists=LOCK_VAR) or bool(cmds.optionVar(query=LOCK_VAR))


def _set_lock(on):
    cmds.optionVar(intValue=(LOCK_VAR, int(bool(on))))
    try:
        if cmds.menuItem(LOCK_ITEM, exists=True):
            cmds.menuItem(LOCK_ITEM, edit=True, checkBox=bool(on))
    except Exception:
        pass


def _protected_joints():
    """Bones that belong to a character: skinned, or in the same group as animation controls. Joints used as controls
    are left out, and so is a plain imported mocap skeleton (no skin, no controls): that one stays editable."""
    joints = cmds.ls(type="joint", long=True) or []
    if not joints:
        return []
    top = lambda n: "|".join(n.split("|")[:2])
    tops = set()
    for skin in cmds.ls(type="skinCluster") or []:
        try:
            tops.update(top(n) for n in cmds.ls(cmds.skinCluster(skin, query=True, influence=True) or [], long=True) or [])
        except Exception:
            pass
    shapes = cmds.ls(type="nurbsCurve", noIntermediate=True, long=True) or []
    controls = set(cmds.listRelatives(shapes, parent=True, fullPath=True) or []) if shapes else set()
    tops.update(top(n) for n in controls)
    return [j for j in joints if top(j) in tops and j not in controls]


def _protected():
    return _protected_joints() + (cmds.ls(type="skinCluster") or [])


BONE_VALUES = tuple(g + a for g in ("translate", "rotate", "scale", "jointOrient", "rotateAxis") for a in "XYZ") + ("rotateOrder",)


def _moved_by_ik():
    """Bone -> the values an IK solver sets by itself when a control or key changes. Those are not edits to the bone."""
    own = {}
    for handle in cmds.ls(type="ikHandle") or []:
        try:
            for joint in cmds.ls(cmds.ikHandle(handle, query=True, jointList=True) or [], long=True) or []:
                own.setdefault(joint, set()).update(("rotateX", "rotateY", "rotateZ"))
            solver = (cmds.listConnections(handle + ".ikSolver", source=True, destination=False) or [""])[0]
            if solver and cmds.nodeType(solver) == "ikSplineSolver" and cmds.getAttr(handle + ".rootOnCurve"):
                for joint in cmds.ls(cmds.listConnections(handle + ".startJoint", source=True, destination=False) or [], long=True) or []:
                    own.setdefault(joint, set()).update(("translateX", "translateY", "translateZ"))  # it slides along the curve too
        except Exception:
            pass
    return own


DISPLAY_LINKS = ("drawOverride", "instObjGroups", "message")


def _bone_state(joints):
    """What must stay the same on each protected bone: name, parent, what drives it, and its own values.
    Read through Maya's API, which is many times faster than one command per value."""
    solved, state = _moved_by_ik(), {}
    for joint in joints:
        path = om.MSelectionList().add(joint).getDagPath(0)
        fn = om.MFnDependencyNode(path.node())
        links, driven = set(), set()
        for plug in fn.getConnections():
            if not plug.isDestination:
                continue
            name = plug.partialName(useLongNames=True)
            if name.split(".")[0].split("[")[0] in DISPLAY_LINKS:
                continue
            links.add("%s>%s" % (om.MFnDependencyNode(plug.source().node()).name(), name))
            driven.add(name)
        own, values = solved.get(joint, ()), {}
        for name in BONE_VALUES:
            if name not in driven and name[:-1] not in driven and name not in own:
                values[name] = fn.findPlug(name, False).asDouble()
        state[fn.uuid().asString()] = (joint, links, values)
    return state


def _pushed(joints):
    """Driven bone channels that do not hold the value their driver gives: someone set them by hand.
    A bone can also hang on an IK handle (a foot roll turns the ankle that a constraint aims): the solver sets those, so they are left out."""
    found, solved = set(), _moved_by_ik()
    for joint in joints:
        try:
            own = solved.get(joint, ())
            fn = om.MFnDependencyNode(om.MSelectionList().add(joint).getDependNode(0))
            for group in ("translate", "rotate", "scale"):
                for axis in "XYZ":
                    plug = fn.findPlug(group + axis, False)
                    if plug.isDestination and group + axis not in own:
                        source = plug.source()
                        if not source.node().hasFn(om.MFn.kAnimCurve) and abs(plug.asDouble() - source.asDouble()) > 1e-4:
                            found.add((joint, group + axis))
        except Exception:
            pass
    return found


SKIN_FULL = 1000000  # weights read in full; above this a script that never mentions skin gets every 17th vertex checked
_script_text = [""]


def _skin_marks(skins):
    """Skin cluster -> a checksum of its weights. Maya's weight commands send no change message, so the weights
    themselves are compared."""
    import array
    import zlib
    import maya.api.OpenMayaAnim as oma
    marks, found = {}, []
    for skin in skins:
        try:
            fn = oma.MFnSkinCluster(om.MSelectionList().add(skin).getDependNode(0))
            shapes = [om.MSelectionList().add(g).getDagPath(0) for g in cmds.ls(cmds.skinCluster(skin, query=True, geometry=True) or [], long=True) or []]
            sizes = [om.MFnMesh(p).numVertices if p.hasFn(om.MFn.kMesh) else 0 for p in shapes]
            found.append((skin, fn, list(zip(shapes, sizes)), sum(sizes) * len(fn.influenceObjects())))
        except Exception:
            marks[skin] = None  # not readable: the other checks still watch this one
    full = sum(f[3] for f in found) <= SKIN_FULL or re.search(r"skin|weight|influence|bind", _script_text[0], re.I)
    for skin, fn, shapes, _ in found:
        try:
            mark = []
            for path, count in shapes:
                part = om.MObject()
                if not full and count > 200:
                    some = om.MFnSingleIndexedComponent()
                    part = some.create(om.MFn.kMeshVertComponent)
                    some.addElements(list(range(0, count, 17)))
                weights, _ = fn.getWeights(path, part)
                mark.append((path.fullPathName(), count, zlib.crc32(array.array("d", weights).tobytes())))
            marks[skin] = mark
        except Exception:
            marks[skin] = None
    return marks


@contextlib.contextmanager
def _watch_rig():
    """Collect what a script changed on protected bones and skin while Safety is on. Bones are compared before and
    after, with no callbacks on them, so nothing runs inside Maya's evaluation. Skin clusters are few and are watched."""
    touched, callbacks, brought_in = set(), [], []
    if not _lock_on():
        yield touched
        return
    kinds = om.MNodeMessage
    skins = cmds.ls(type="skinCluster", long=True) or []
    bones = _protected_joints()
    before, pushed_before = _bone_state(bones), _pushed(bones)
    weights_before = _skin_marks(skins)
    rig_nodes = {t: set(cmds.ls(cmds.ls(type=t) or [], uuid=True) or []) for t in ("joint", "skinCluster", "ikHandle")}

    def changed(message, plug, other, name):
        if message & kinds.kAttributeSet or (message & (kinds.kConnectionMade | kinds.kConnectionBroken)
                                             and message & kinds.kIncomingDirection):
            touched.add(name)

    try:
        for name in skins:
            node = om.MSelectionList().add(name).getDependNode(0)
            callbacks.append(kinds.addAttributeChangedCallback(node, changed, name))
            callbacks.append(kinds.addNodePreRemovalCallback(node, lambda n, name: touched.add(name), name))
        for event in (om.MSceneMessage.kBeforeImport, om.MSceneMessage.kBeforeCreateReference, om.MSceneMessage.kBeforeLoadReference):
            callbacks.append(om.MSceneMessage.addCallback(event, lambda *_: brought_in.append(True)))
        yield touched
    finally:
        for callback in callbacks:
            try:
                om.MMessage.removeCallback(callback)
            except Exception:
                pass
        now = {}
        for uid, (joint, _, _) in before.items():
            found = cmds.ls(uid, long=True) or []
            if not found:
                touched.add(joint)
            elif found[0] != joint:
                touched.add(found[0])  # renamed or moved in the hierarchy
            else:
                now[uid] = joint
        after = _bone_state(list(now.values()))
        for uid, (joint, links, values) in after.items():
            _, old_links, old_values = before[uid]
            if links != old_links or any(abs(v - old_values[k]) > 1e-5 for k, v in values.items() if k in old_values):
                touched.add(joint)
        touched.update(joint for joint, channel in _pushed(list(now.values())) if (joint, channel) not in pushed_before)
        left = [skin for skin in skins if cmds.objExists(skin)]
        for skin, mark in _skin_marks(left).items():
            if mark is not None and weights_before.get(skin) is not None and mark != weights_before[skin]:
                touched.add(skin)
        if not brought_in:  # new bones, skin or IK handles made by the script itself are rigging work
            for kind, old in rig_nodes.items():
                for node in cmds.ls(type=kind, long=True) or []:
                    if (cmds.ls(node, uuid=True) or [None])[0] not in old:
                        touched.add(node)


def _rig_controls(contains="", limit=150):
    """Animation controls: anything shaped as a curve or surface that can be keyed."""
    def keyable_parents(kinds):
        shapes = cmds.ls(type=kinds, noIntermediate=True, long=True) or []
        parents = cmds.listRelatives(shapes, parent=True, fullPath=True) if shapes else []
        names = []
        for n in sorted(set(parents or [])):
            short = n.split("|")[-1]
            if (contains.lower() in short.lower() and short not in names
                    and cmds.listAttr(n, keyable=True, unlocked=True)):
                names.append(short)
        return names

    # curve and surface shapes are what riggers use for controls; locators only when there are none
    found = keyable_parents(["nurbsCurve", "nurbsSurface"]) or keyable_parents(["locator"])
    if not found:  # no curve or locator controls: fall back to anything already animated
        animated = {n for curve in (cmds.ls(type="animCurve") or [])
                    for n in (cmds.listConnections(curve + ".output", destination=True, plugs=False) or [])
                    if cmds.nodeType(n) in ("transform", "joint")}
        found = [n for n in sorted(animated) if contains.lower() in n.lower()]
        if found and all(cmds.nodeType(n) == "joint" for n in found):
            limit = max(1, min(int(limit), 500))
            return {"total": len(found), "controls": found[:limit],
                    "note": "No rig controls found: these are animated joints, such as a mocap skeleton. "
                            "Read them freely; do not key them unless the person asks."}
    limit = max(1, min(int(limit), 500))
    return {"total": len(found), "controls": found[:limit]}


def _curve_issues(attribute, times, values):
    """Likely mistakes in one channel's keys. Heuristics, so the person decides.
    Only isolated problems count: fast motion over several frames (a spin, a dance move) is not a mistake."""
    rotate = attribute.startswith("rotate")
    whole = [(t, v) for t, v in zip(times, values) if abs(t - round(t)) < 1e-3]
    if len(whole) >= 3 and len(whole) < len(times):  # extra in-between keys only add detail
        times, values = [t for t, _ in whole], [v for _, v in whole]
    gaps = [t2 - t1 for t1, t2 in zip(times, times[1:])]
    speeds = [(v2 - v1) / g for v1, v2, g in zip(values, values[1:], gaps)]
    moving = sorted(abs(x) for x in speeds if abs(x) > 1e-4)
    usual = moving[len(moving) // 2] if moving else 0
    floor = 10.0 if rotate else max(3 * usual, 1e-3)

    def around(first, last, reach=3):
        """Biggest speed near a stretch of keys, leaving that stretch out."""
        near = speeds[max(0, first - reach):first] + speeds[last + 1:last + 1 + reach]
        return max([abs(x) for x in near] or [0.0])

    found = []
    for i, speed in enumerate(speeds):
        change = values[i + 1] - values[i]
        if rotate and abs(change) > 180 and gaps[i] <= 2:
            found.append((times[i + 1], "possible rotation flip", change))
        elif abs(speed) > floor and abs(speed) > 4 * around(i, i) and (not rotate or abs(speed) > 45):
            found.append((times[i + 1], "sudden jump", change))
    for i in range(1, len(speeds)):
        before, after = speeds[i - 1], speeds[i]
        if (before * after < 0 and gaps[i - 1] <= 2 and gaps[i] <= 2
                and min(abs(before), abs(after)) > max(floor, 3 * around(i - 1, i))):
            found.append((times[i], "pop: out and straight back", values[i] - values[i - 1]))
    if not rotate and 4 <= len(values) <= 200:  # one hand key far outside everything else
        for i, value in enumerate(values):
            others = values[:i] + values[i + 1:]
            span = max(others) - min(others)
            outside = max(value - max(others), min(others) - value)
            if span > 1e-3 and outside > 2 * span and not any(t == times[i] for t, _, _ in found):
                found.append((times[i], "spike: one key far outside the rest",
                              value - sorted(others)[len(others) // 2]))
    if rotate and 4 <= len(values) <= 200:  # one hand key far out, with the keys around it close together
        for i in range(1, len(values) - 1):
            low, mid, high = values[i - 1], values[i], values[i + 1]
            out = min(abs(mid - low), abs(mid - high))
            near = [v for j, v in enumerate(values) if j != i and abs(j - i) <= 4]
            if ((mid - low) * (mid - high) > 0 and out > 120 and out > 3 * max(max(near) - min(near), 5.0)
                    and times[i + 1] - times[i - 1] <= 24 and not any(t == times[i] for t, _, _ in found)):
                found.append((times[i], "very large turn on one key, look at it", mid - low))
    return found


def _ranges(frames):
    """[3, 4, 5, 9] -> "3-5, 9" so long lists stay short."""
    frames, parts, start = sorted(frames), [], None
    for i, f in enumerate(frames):
        if start is None:
            start = f
        if i + 1 == len(frames) or frames[i + 1] - f > 1.01:
            parts.append("%g" % start if f == start else "%g-%g" % (start, f))
            start = None
    return ", ".join(parts)


def _check_animation(nodes=None, start=None, end=None):
    nodes = nodes or cmds.ls(selection=True) or []
    if not nodes:
        raise ValueError("Name the controls to check, or select them in Maya.")
    grouped, channels = {}, 0
    for node in nodes:
        for attribute in [a + x for a in ("translate", "rotate") for x in "XYZ"]:
            plug = "%s.%s" % (node, attribute)
            if not cmds.objExists(plug):
                continue
            times = cmds.keyframe(plug, query=True, timeChange=True) or []
            values = cmds.keyframe(plug, query=True, valueChange=True) or []
            if len(times) < 2:
                continue
            channels += 1
            for frame, issue, change in _curve_issues(attribute, times, values):
                if (start is None or frame >= start) and (end is None or frame <= end):
                    entry = grouped.setdefault((node, attribute, issue), {"frames": [], "biggest": 0.0})
                    entry["frames"].append(frame)
                    if abs(change) > abs(entry["biggest"]):
                        entry["biggest"] = change
    issues = [{"node": n, "attribute": a, "issue": i, "frames": _ranges(e["frames"]),
               "biggest_change": round(e["biggest"], 3)} for (n, a, i), e in grouped.items()]
    return {"channels_checked": channels, "total": len(issues), "issues": issues[:40]}


TANGENT_NAMES = ("animCurveTL", "animCurveTA", "animCurveTU")


def _suggest(nodes=None, limit=12):
    """Review animation like a lead animator: read curves only, never step through frames."""
    curves = []
    if nodes:
        for node in nodes:
            curves += cmds.keyframe(node, query=True, name=True) or []
    else:
        curves = cmds.ls(type=list(TANGENT_NAMES)) or []
    curves = sorted(set(curves))[:400]
    start = cmds.playbackOptions(query=True, minTime=True)
    end = cmds.playbackOptions(query=True, maxTime=True)
    tips, seen = [], set()

    def add(kind, target, advice):
        if (kind, target) not in seen:
            seen.add((kind, target))
            tips.append({"kind": kind, "target": target, "advice": advice})

    starts_by_node, dense, linear, static, flips, subframe, outside, holds = {}, [], [], [], [], [], [], []
    for curve in curves:
        out = cmds.listConnections(curve + ".output", plugs=True, destination=True, source=False) or []
        if not out:
            continue
        plug = out[0]
        node = plug.split(".")[0]
        times = cmds.keyframe(curve, query=True, timeChange=True) or []
        values = cmds.keyframe(curve, query=True, valueChange=True) or []
        if len(times) < 2:
            continue
        starts_by_node.setdefault(node, set()).add(round(times[0], 2))
        span = times[-1] - times[0]
        if len(times) > 12 and span and len(times) >= 0.8 * (span + 1):
            dense.append(plug)
        if max(values) - min(values) < 1e-4:
            static.append(plug)
            continue
        tangents = set(cmds.keyTangent(curve, query=True, outTangentType=True) or [])
        if tangents == {"linear"}:
            linear.append(plug)
        if cmds.nodeType(curve) == "animCurveTA" and any(abs(b - a) > 180 for a, b in zip(values, values[1:])):
            flips.append(plug)
        if any(abs(t - round(t)) > 1e-3 for t in times):
            subframe.append(plug)
        if times[0] < start - 1e-3 or times[-1] > end + 1e-3:
            outside.append(plug)
        for (t1, v1), (t2, v2) in zip(zip(times, values), zip(times[1:], values[1:])):
            if t2 - t1 >= 12 and abs(v2 - v1) < 1e-4 and "stepped" not in tangents:
                holds.append("%s (frames %g-%g)" % (plug, t1, t2))
                break

    def few(items):
        return ", ".join(items[:4]) + (" and %d more" % (len(items) - 4) if len(items) > 4 else "")

    if flips:
        add("flip", few(flips), "Rotation jumps over 180 degrees: run an Euler filter on these curves, then check the pose.")
    if dense:
        add("dense", few(dense), "A key on almost every frame (baked or mocap). Reduce keys or put fixes on an animation layer so the curves stay editable.")
    if linear:
        add("linear", few(linear), "Only linear tangents: motion will look mechanical. Use auto or spline tangents for organic motion, and keep linear only for constant speed.")
    if static:
        add("static", few(static), "Keys that never change value. Delete these static channels to keep the graph editor clean.")
    if holds:
        add("hold", few(holds), "A long frozen hold. Add a small drift (moving hold) so the character stays alive.")
    if subframe:
        add("subframe", few(subframe), "Keys between whole frames. Snap them to whole frames unless you need sub-frame timing.")
    if outside:
        add("range", few(outside), "Keys outside the playback range %g-%g. Check the range or move the keys." % (start, end))
    if len(starts_by_node) >= 4 and len(dense) < len(curves) / 2:  # baked mocap always starts together
        starts = [min(s) for s in starts_by_node.values()]
        if len(set(starts)) == 1:
            add("overlap", "", "Every control starts on the same frame. Offset secondary parts (head, arms, tail, cloth) by 1-3 frames for overlap and follow-through.")
    if not curves:
        add("empty", "", "No animation found. Realistic: start from mocap or a real take. Else key poses on stepped tangents (blocking), then breakdowns.")
    if not cmds.file(query=True, sceneName=True):  # last, so animation problems come first
        add("scene", "", "The scene has never been saved. Save it once so backups and auto-save can work.")
    limit = max(1, min(int(limit), 30))
    return {"curves_checked": len(curves), "playback_range": [start, end],
            "fps": cmds.currentUnit(query=True, time=True), "suggestions": tips[:limit]}


def _fix_animation(nodes=None):
    """Fix what can be fixed safely, as ONE undo step: flips, lone pops and spikes, half-frame keys,
    linear tangents and static channels. Holds and overlap are creative choices, so they stay advice.
    Joints and skin are never touched while the safety lock is on."""
    nodes = nodes or cmds.ls(selection=True) or []
    protected = set(cmds.ls(_protected(), long=True) or []) if _lock_on() else set()
    if nodes:
        curves = sorted({c for n in nodes for c in (cmds.keyframe(n, query=True, name=True) or [])})
    else:
        curves = sorted(cmds.ls(type=list(TANGENT_NAMES)) or [])
    done = {"static": [], "pop": [], "subframe": [], "linear": [], "flip": []}
    skipped, skipped_keys, rotates = 0, 0, {}
    cmds.undoInfo(openChunk=True, chunkName="Claude fix animation")
    _stamp_bump()
    try:
        for curve in curves[:1500]:
            out = cmds.listConnections(curve + ".output", plugs=True, destination=True, source=False) or []
            if not out:
                continue
            plug = out[0]
            node = (cmds.ls(plug.split(".")[0], long=True) or [plug.split(".")[0]])[0]
            attribute = plug.split(".", 1)[1]
            if node in protected or cmds.getAttr(plug, lock=True):
                skipped += 1
                continue
            times = cmds.keyframe(curve, query=True, timeChange=True) or []
            values = cmds.keyframe(curve, query=True, valueChange=True) or []
            if len(times) < 2:
                continue
            if max(values) - min(values) < 1e-4:
                try:
                    cmds.cutKey(curve, clear=True)
                    done["static"].append(plug)
                except Exception:
                    skipped_keys += 1
                continue
            base = attribute.rstrip("XYZ")
            if base in ("translate", "rotate", "scale"):
                for frame, issue, _ in _curve_issues(attribute, times, values):
                    if not (issue.startswith("pop") or issue.startswith("spike")):
                        continue
                    index = min(range(len(times)), key=lambda i: abs(times[i] - frame))
                    if 0 < index < len(times) - 1:
                        t0, t1, t2 = times[index - 1], times[index], times[index + 1]
                        v0, v2 = values[index - 1], values[index + 1]
                        fixed = v0 + (v2 - v0) * (t1 - t0) / (t2 - t0)
                        try:
                            cmds.keyframe(curve, edit=True, time=(t1, t1), absolute=True, valueChange=fixed)
                            done["pop"].append("%s frame %g" % (plug, t1))
                        except Exception:
                            skipped_keys += 1
            current = cmds.keyframe(curve, query=True, timeChange=True) or []
            for t in sorted((t for t in current if abs(t - round(t)) > 1e-3), key=lambda t: abs(t - round(t))):
                target = round(t)
                now = cmds.keyframe(curve, query=True, timeChange=True) or []
                if not any(abs(x - t) < 1e-3 for x in now):
                    continue
                if any(abs(x - target) < 1e-3 for x in now):
                    cmds.cutKey(curve, time=(t, t), clear=True)
                    done["subframe"].append(plug)
                    continue
                low, high = min(t, target), max(t, target)
                if any(low + 1e-3 < x < high - 1e-3 for x in now):
                    skipped_keys += 1  # another key lies in between: Maya cannot slide a key past a neighbour
                    continue
                try:
                    cmds.keyframe(curve, edit=True, time=(t, t), timeChange=target)
                    done["subframe"].append(plug)
                except Exception:
                    skipped_keys += 1
            times = cmds.keyframe(curve, query=True, timeChange=True) or []
            dense = len(times) > 12 and (times[-1] - times[0]) and len(times) >= 0.8 * (times[-1] - times[0] + 1)
            if len(times) >= 3 and not dense and set(cmds.keyTangent(curve, query=True, outTangentType=True) or []) == {"linear"}:
                try:
                    cmds.keyTangent(curve, edit=True, inTangentType="auto", outTangentType="auto")
                    done["linear"].append(plug)
                except Exception:
                    skipped_keys += 1
            if cmds.nodeType(curve) == "animCurveTA":
                after = cmds.keyframe(curve, query=True, valueChange=True) or []
                if any(abs(b - a) > 180 for a, b in zip(after, after[1:])):
                    rotates.setdefault(node, []).append(curve)
        for node, flipped in rotates.items():
            every = [c for c in (cmds.keyframe(node, query=True, name=True, attribute=("rotateX", "rotateY", "rotateZ")) or [])]
            try:
                cmds.filterCurve(every or flipped, filter="euler")
                done["flip"].append(node)
            except Exception:
                skipped += 1
    finally:
        cmds.undoInfo(closeChunk=True)
    fixed = {k: len(v) for k, v in done.items() if v}
    return {"fixed": fixed, "details": {k: v[:6] for k, v in done.items() if v},
            "left_alone_joints_or_locked": skipped, "keys_left_alone": skipped_keys,
            "message": (("Fixed: " + ", ".join("%s %d" % (k, n) for k, n in fixed.items())) if fixed else "Nothing needed fixing on the animation controls.")
                       + ("" if not skipped_keys else " %d key(s) could not be moved by Maya (a neighbouring key was in the way, or the curve is locked or referenced) and were left as they are." % skipped_keys)
                       + ("" if not skipped else " %d channel(s) on joints or locked attributes were skipped by the safety lock; turn the lock off in the Wrapline MCP menu only if you want those cleaned." % skipped),
            "undo": "One maya_undo undoes all of it (step name: Claude fix animation)."}


# ---------------------------------------------------------------- Files: a script can never delete one; the person decides in a pop-up
SCRIPT_NAME = "<wrapline>"
DELETE_HELP = ("Nothing was deleted. Scripts may not delete files or folders. Call maya_delete_files with the exact paths: "
               "it asks the person in a pop-up in Maya, whatever folder access was given.")
SHELL_DELETE = re.compile(r"(^|[\s\"'&|;/\\])(del|erase|rm|rmdir|rd|unlink|remove-item|ri|format|shred|trash|cmd|cmd\.exe|powershell|"
                          r"powershell\.exe|pwsh|bash|sh|zsh|osascript)(\s|$|[\"'])", re.I)
_run_started = [0.0]


class _NoDelete(BaseException):
    pass


def _from_script():
    """True when the call comes from code the AI sent, also when Maya runs that code later."""
    frame = sys._getframe(1)
    while frame is not None:
        if frame.f_code.co_filename == SCRIPT_NAME:
            return True
        frame = frame.f_back
    return False


def _made_by_this_run(path):
    try:
        info = os.stat(path)
        born = getattr(info, "st_birthtime", info.st_ctime)
        return os.path.isfile(path) and _run_started[0] and born >= _run_started[0] - 0.01
    except Exception:
        return False


_saving = [0]  # above 0 while a script saves the scene: other tools of the person then tidy up their own files
SETS_CALLBACK = re.compile(r"callback|scriptJob|evalDeferred|settrace|atexit|executeInMainThread|executeDeferred", re.I)


def _file_guard(event, args):
    if _saving[0] and not SETS_CALLBACK.search(_script_text[0]):
        return  # Maya is saving, so this comes from a tool the person installed, not from the script
    if event in ("os.remove", "os.rmdir", "shutil.rmtree"):
        if _from_script() and not (event == "os.remove" and _made_by_this_run(args[0])):
            raise _NoDelete(DELETE_HELP)
    elif event in ("subprocess.Popen", "os.system", "os.posix_spawn", "os.exec", "os.spawn"):
        if _from_script():
            words = " ".join(" ".join(map(str, a)) if isinstance(a, (list, tuple)) else str(a) for a in args[:2] if a)
            if SHELL_DELETE.search(words):
                raise _NoDelete("Not run: the script starts a system command that can delete files. " + DELETE_HELP)


def _install_file_guard():
    builtins._wrapline_file_guard = _file_guard  # the newest copy answers, however often the plug-in was loaded
    if getattr(builtins, "_wrapline_audit_on", False):
        return
    if hasattr(sys, "addaudithook"):
        watched = ("os.remove", "os.rmdir", "shutil.rmtree", "subprocess.Popen", "os.system", "os.posix_spawn", "os.exec", "os.spawn")

        def hook(event, args):
            if event in watched:
                guard = getattr(builtins, "_wrapline_file_guard", None)
                if guard:
                    guard(event, args)
        sys.addaudithook(hook)
    else:  # Python 3.7 (Maya 2022): wrap the functions instead
        import pathlib

        def wrap(owner, name, event):
            real = getattr(owner, name)

            def guarded(*args, **kwargs):
                guard = getattr(builtins, "_wrapline_file_guard", None)
                if guard:
                    guard(event, args or tuple(kwargs.values()))
                return real(*args, **kwargs)
            setattr(owner, name, guarded)
        for owner, name, event in ((os, "remove", "os.remove"), (os, "unlink", "os.remove"), (os, "rmdir", "os.rmdir"),
                                   (shutil, "rmtree", "shutil.rmtree"), (os, "system", "os.system"),
                                   (pathlib.Path, "unlink", "os.remove"), (pathlib.Path, "rmdir", "os.rmdir")):
            wrap(owner, name, event)
        real_popen = subprocess.Popen.__init__

        def popen(self, args, *more, **kwargs):
            guard = getattr(builtins, "_wrapline_file_guard", None)
            if guard:
                guard("subprocess.Popen", (None, args))
            return real_popen(self, args, *more, **kwargs)
        subprocess.Popen.__init__ = popen
    builtins._wrapline_audit_on = True


_delete_state = {"state": "none"}  # none, waiting, deleted, cancelled


def _delete_files(paths=None, do="ask"):
    """Ask the person in Maya before any file or folder is deleted. Deleted items go to the Recycle Bin or Trash."""
    if do == "result":
        if _delete_state["state"] == "waiting" and time.time() - _delete_state["asked"] > 600:
            _delete_state.update(state="cancelled", note="No answer within 10 minutes, so nothing was deleted.")
        return dict(_delete_state)
    if _delete_state["state"] == "waiting" and time.time() - _delete_state["asked"] < 600:
        raise ValueError("The person has not answered the last delete question yet. Wait for them.")
    found, missing = [], []
    for path in paths or []:
        path = os.path.abspath(os.path.expanduser(str(path)))
        (found if os.path.exists(path) else missing).append(path)
    if not found:
        raise ValueError("Nothing to delete: %s" % ("not found: " + ", ".join(missing[:5]) if missing else "no paths were given."))
    if len(found) > 200:
        raise ValueError("Too many items in one question (%d, limit 200). Name the folder, or ask in parts." % len(found))
    home = os.path.normcase(os.path.expanduser("~"))
    maya_home = os.path.normcase(os.path.abspath(cmds.internalVar(userAppDir=True)))
    for path in found:
        low = os.path.normcase(path)
        if os.path.dirname(low) == low or home.startswith(low) or maya_home.startswith(low):
            raise ValueError("Refused: %s is a whole drive, the user folder or Maya's own folder." % path)
    # the folder may wrap after a slash, never after "C:"
    shown = lambda path: re.sub(r"([\\/])", "\\1" + chr(0x200B), os.path.dirname(path)).replace(":", ":" + chr(0x2060))
    lines = []
    for path in found[:4]:
        if os.path.isdir(path):
            count = 0
            for _, _, files in os.walk(path):
                count += len(files)
                if count > 5000:
                    break
            lines.append("Folder  %s  (%s files)\nin  %s" % (os.path.basename(path), count if count <= 5000 else "over 5000", shown(path)))
        else:
            lines.append("File  %s\nin  %s" % (os.path.basename(path), shown(path)))
    if len(found) > 4:
        lines.append("and %d more" % (len(found) - 4))
    _delete_state.clear()
    _delete_state.update(state="waiting", asked=time.time(), items=len(found))

    def yes():
        if _delete_state.get("state") != "waiting":
            return
        if _state["running"]:  # only a real click counts, never one made by a running script
            _later(ask, 1.0)
            return
        gone, failed = [], []
        for path in found:
            try:
                (gone if QtCore.QFile.moveToTrash(path) else failed).append(path)
            except Exception:
                failed.append(path)
        _delete_state.update(state="deleted" if gone else "failed", deleted=gone[:50], not_deleted=failed[:50],
                             note="Moved to the Recycle Bin / Trash." if gone else "The system did not allow it; nothing was deleted.")
        if failed:
            _dialog("Delete files", "%d item(s) could not be moved to the Recycle Bin, so they were left alone." % len(failed), [("OK", True, None)], question=True)

    def no():
        _delete_state.update(state="cancelled", note="The person chose Keep. Nothing was deleted.")

    def ask():
        _dialog("Your answer is needed: delete these?", "\n\n".join(lines) + "\n\nThey go to the Recycle Bin.",
                [("Keep", False, no), ("Delete", "danger", yes)], on_close=no, on_top=True, alert=True, question=True)

    ask()
    return {"state": "waiting", "asked_about": found[:20], "not_found": missing[:10],
            "next": "NOT deleted yet: a pop-up in Maya is waiting for the person."}


SAFE_FRAME_CHANGES = 24    # time-slider moves that are always allowed; each one re-evaluates the whole rig
MOST_FRAME_CHANGES = 600   # never more in one script, however fast the scene is
FRAME_SECONDS = 12.0       # in between, the scene's own measured speed decides: this much time may go into moving frames
MAX_KEY_CALLS = 4000       # setKeyframe calls per script in a normal scene, less in a heavy one
_frame_cost = [None]       # seconds one frame change takes in this scene, measured whenever frames are visited
MAX_SCRIPT_SECONDS = 40  # stop well before Maya looks frozen


MAX_NEW_FACES = 2000000  # faces one mesh command may make
LOW_MEMORY_MB = 700      # below this nothing heavy starts, and a running script is stopped


class _TooHeavy(BaseException):  # not an Exception, so a script's own "except Exception" cannot swallow it
    pass


def _scene_weight():
    """1.0 for a normal scene, less for a heavy one: steps get smaller by this factor."""
    joints = len(cmds.ls(type="joint") or [])
    curves = len(cmds.ls(type="animCurve") or [])
    meshes = len(cmds.ls(type="skinCluster") or [])
    load = joints / 900.0 + curves / 6000.0 + meshes / 60.0
    return 1.0 if load < 1 else 0.6 if load < 2.5 else 0.35


def _free_memory():
    try:
        return int(cmds.memory(freeMemory=True, megaByte=True))
    except Exception:
        return None


def _limits():
    factor, cost = _scene_weight(), _frame_cost[0]
    least = max(6, int(SAFE_FRAME_CHANGES * factor))
    frames = min(MOST_FRAME_CHANGES, max(least, int(FRAME_SECONDS / max(cost, 0.004)))) if cost else least
    return {"frame_changes": frames, "keys": max(600, int(MAX_KEY_CALLS * factor)), "seconds": MAX_SCRIPT_SECONDS}


def _note_frame_cost(seconds, frames):
    """Remember how long one frame change takes here; the slower of old and new counts, so a heavier scene is noticed at once."""
    if frames >= 3:
        now = seconds / frames
        _frame_cost[0] = now if _frame_cost[0] is None else max(now, 0.5 * (_frame_cost[0] + now))


MESH_COST = {  # command: (flags that multiply the faces, Maya's own values for them)
    "polySphere": ((("subdivisionsX", "sx"), 20), (("subdivisionsY", "sy"), 20)),
    "polyPlane": ((("subdivisionsX", "sx"), 10), (("subdivisionsY", "sy"), 10)),
    "polyCube": ((("subdivisionsX", "sx"), 1), (("subdivisionsY", "sy"), 1)),
    "polyCylinder": ((("subdivisionsX", "sx"), 20), (("subdivisionsY", "sy"), 1)),
    "polyTorus": ((("subdivisionsX", "sx"), 20), (("subdivisionsY", "sy"), 20)),
    "polySmooth": ((("divisions", "dv"), 1),),
    "polySubdivideFacet": ((("divisions", "dv"), 1),),
}


def _new_faces(name, args, kwargs):
    """About how many faces a mesh command makes; 0 when it cannot be told."""
    try:
        values = []
        for flags, usual in MESH_COST[name]:
            value = next((kwargs[f] for f in flags if f in kwargs), usual)
            values.append(max(1.0, float(value[0] if isinstance(value, (list, tuple)) else value)))
        if name not in ("polySmooth", "polySubdivideFacet"):
            return values[0] * values[1]
        things = []
        for arg in args:
            things += list(arg) if isinstance(arg, (list, tuple)) else [arg]
        things = things or cmds.ls(selection=True) or []
        faces = cmds.polyEvaluate(things, face=True) if things else 0
        return (faces if isinstance(faces, (int, float)) else 0) * 4.0 ** min(values[0], 30)
    except Exception:
        return 0


@contextlib.contextmanager
def _heavy_guard():
    """Stop a script before it can freeze or crash Maya: no redraws, and hard limits on heavy calls."""
    started, counts, limits = time.time(), {"time": 0, "keys": 0, "moving": 0.0}, _limits()
    real_time, real_key = cmds.currentTime, cmds.setKeyframe
    looked = [started]
    meshes = {name: getattr(cmds, name) for name in MESH_COST if hasattr(cmds, name)}

    def check(kind, limit, advice):
        counts[kind] += 1
        if counts[kind] > limit:
            raise _TooHeavy("Stopped to protect Maya: more than %d %s in one script. %s"
                            % (limit, "frame changes" if kind == "time" else "setKeyframe calls", advice))
        if time.time() - started > MAX_SCRIPT_SECONDS:
            raise _TooHeavy("Stopped to protect Maya: the script ran over %d seconds. Split it into smaller "
                            "calls and save between them." % MAX_SCRIPT_SECONDS)

    def current_time(*args, **kwargs):
        if kwargs.get("query") or kwargs.get("q"):
            return real_time(*args, **kwargs)
        done, least = counts["time"], max(6, int(SAFE_FRAME_CHANGES * _scene_weight())) if counts["time"] == 0 else counts["least"]
        counts["least"] = least
        room = MOST_FRAME_CHANGES if done >= 3 and counts["moving"] + counts["moving"] / done <= FRAME_SECONDS else least
        if done >= room > least or (done >= least and room == least):
            raise _TooHeavy("Stopped to protect Maya: %d frame changes in one script%s. Read values with cmds.getAttr(plug, time=frame) or "
                            "cmds.keyframe(..., query=True) instead of moving the time slider, or split the range."
                            % (done, "" if room > least else " took %.0f seconds, this scene is slow" % counts["moving"]))
        check("time", room, "Read values with cmds.getAttr(plug, time=frame) or "
              "cmds.keyframe(..., query=True) instead of moving the time slider.")
        if done % 20 == 19:
            free = _free_memory()
            if free is not None and free < LOW_MEMORY_MB:
                raise _TooHeavy("Stopped to protect Maya: only %d MB of memory is left after visiting %d frames." % (free, done))
        begun = time.time()
        try:
            return real_time(*args, **kwargs)
        finally:
            counts["moving"] += time.time() - begun

    def set_keyframe(*args, **kwargs):
        check("keys", limits["keys"], "Use maya_write_animation for a whole animation, or key every 3 to 4 frames on smooth parts.")
        return real_key(*args, **kwargs)

    def mesh_command(name, real):
        def run(*args, **kwargs):
            if not any(kwargs.get(flag) for flag in ("query", "q", "edit", "e")):
                faces = _new_faces(name, args, kwargs)
                if faces > MAX_NEW_FACES:
                    raise _TooHeavy("Stopped to protect Maya: %s would make about %d million faces. Use fewer divisions."
                                    % (name, round(faces / 1e6)))
            return real(*args, **kwargs)
        return run

    def lines(frame, event, arg):
        now = time.time()
        if now - looked[0] > 1.0:  # once a second, so it costs nothing
            looked[0] = now
            free = _free_memory()
            if free is not None and free < LOW_MEMORY_MB:
                raise _TooHeavy("Stopped to protect Maya: only %d MB of memory is left. Do less in one step, and ask the "
                                "person to save and close other programs." % free)
        if now - started > MAX_SCRIPT_SECONDS:
            raise _TooHeavy("Stopped to protect Maya: the script ran over %d seconds. Split it into smaller calls." % MAX_SCRIPT_SECONDS)
        return lines

    def calls(frame, event, arg):
        return lines if frame.f_code.co_filename == SCRIPT_NAME else None

    real_file = cmds.file

    def file_command(*args, **kwargs):
        saves = kwargs.get("save") or kwargs.get("s")
        _saving[0] += 1 if saves else 0
        try:
            return real_file(*args, **kwargs)
        finally:
            _saving[0] -= 1 if saves else 0

    original = cmds.currentTime(query=True)
    old_trace = sys.gettrace()
    cmds.file = file_command
    cmds.currentTime, cmds.setKeyframe = current_time, set_keyframe
    for name, real in meshes.items():
        setattr(cmds, name, mesh_command(name, real))
    try:
        cmds.refresh(suspend=True)
    except Exception:
        pass
    if old_trace is None:
        sys.settrace(calls)
    try:
        yield
    finally:
        sys.settrace(old_trace)
        cmds.currentTime, cmds.setKeyframe, cmds.file = real_time, real_key, real_file
        for name, real in meshes.items():
            setattr(cmds, name, real)
        _note_frame_cost(counts["moving"], counts["time"])
        try:
            cmds.refresh(suspend=False)
            if counts["time"]:
                real_time(original, update=True)
        except Exception:
            pass


_CRASH_PATTERNS = (  # things that freeze, crash or corrupt Maya; checked on the real code before any script runs
    (r"\bcmds\.quit\b|\bos\._exit\b|\bsys\.exit\b", "closes Maya"),
    (r"\bflushUndo\b|undoInfo\([^)]*state\s*=\s*(False|0)", "switches off or empties Maya's undo, which the safety net needs"),
    (r"\bunloadPlugin\b", "unloads a plug-in while Maya is running"),
    (r"\bctypes\b", "touches Maya's memory directly"),
    (r"\bthreading\b|\bQThread\b|\bmultiprocessing\b", "changes the scene from another thread, a common cause of crashes"),
    (r"\btime\.sleep\b", "freezes Maya while it waits"),
)
_CRASH_TEXT_PATTERNS = (  # these live inside a string by nature, so they are checked on the whole script
    (r"mel\.eval\(\s*[\"']\s*quit", "closes Maya"),
    (r"claudeSafetyLock|wraplineSafetyItem|wraplineStartWithMaya|wraplineUpdateCheck|_claude_maya_dialog|_claude_maya_rows|_claude_maya_lines|_wrapline_file_guard|_wrapline_audit_on|\bclaude_bridge\b|\bsettrace\b|addaudithook",
     "touches Wrapline's own safety, which only the person may change"),
    (r"sysFile[^\n]*(-del|-delete|delete\s*=|-red\b|removeEmptyDir)|mel\.eval\([^\n]*\bsystem\s*\(",
     "can delete files. Use maya_delete_files, which asks the person first; the script"),
)


def _code_only(code):
    """The script with comments and the inside of strings blanked, so a risky word that is only text
    (a note, a print, a list of words to look for) is not mistaken for a risky call."""
    try:
        import tokenize
        lines = code.splitlines(keepends=True)
        starts = [0]
        for line in lines:
            starts.append(starts[-1] + len(line))
        chars = list(code)
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type in (tokenize.STRING, tokenize.COMMENT):
                begin = starts[tok.start[0] - 1] + tok.start[1]
                end = starts[tok.end[0] - 1] + tok.end[1]
                for i in range(begin, min(end, len(chars))):
                    if chars[i] != "\n":
                        chars[i] = " "
        return "".join(chars)
    except Exception:
        return code  # cannot read it as Python: check everything, the safe way


def _crash_risk(code):
    """Name the first risky pattern in a script, or None. Plain text check, never runs the code."""
    clean = _code_only(code)
    if re.search(r"\b(exec|eval|compile|__import__|getattr|globals|locals)\s*\(|\bimportlib\b|\bbuiltins\b", clean):
        clean = code  # code that builds or runs text as code: the words inside the strings count too
    for pattern, why in _CRASH_PATTERNS:
        if re.search(pattern, clean):
            return why
    for pattern, why in _CRASH_TEXT_PATTERNS:
        if re.search(pattern, code):
            return why
    return None


def _undo_run(marker):
    """Take back the step that was closed just now. The marker proves it: Maya's own step names are not reliable."""
    if marker is None:
        return False
    try:
        cmds.undo()
    except RuntimeError:
        return False
    return _stamp_value() != marker


def _counts():
    curves = cmds.ls(type="animCurve") or []
    return {"nodes": len(cmds.ls() or []), "keys": (cmds.keyframe(curves, query=True, keyframeCount=True) or 0) if curves else 0}


@contextlib.contextmanager
def _listen():
    """Collect the warnings and errors Maya shows while a job runs; people see them in red and yellow, a script does not."""
    heard, handle = [], None
    kinds = {om.MCommandMessage.kWarning: "Warning", om.MCommandMessage.kError: "Error"}

    def note(message, kind, *_):
        try:
            text = str(message).strip()
            if kind in kinds and text and len(heard) < 200:
                heard.append("%s: %s" % (kinds[kind], text[:300]))
        except Exception:
            pass
    try:
        handle = om.MCommandMessage.addCommandOutputCallback(note)
    except Exception:
        pass
    try:
        yield heard
    finally:
        if handle is not None:
            try:
                om.MMessage.removeCallback(handle)
            except Exception:
                pass


def _said(heard):
    """Each message once, with how often it came, 10 at most."""
    counts = {}
    for line in heard:
        counts[line] = counts.get(line, 0) + 1
    lines = [line if n == 1 else "%s (%d times)" % (line, n) for line, n in counts.items()]
    return lines[:10] + (["... and %d more" % (len(lines) - 10)] if len(lines) > 10 else [])


_manual = {}  # the index of this Maya: built on the first search, kept until Maya closes
SAME_IDEA = {"soften": "smooth", "relax": "smooth", "duplicate": "copy", "clone": "copy", "erase": "delete", "remove": "delete", "spin": "rotate", "turn": "rotate",
             "size": "scale", "resize": "scale", "join": "combine", "merge": "combine", "split": "separate", "hair": "xgen", "fluid": "bifrost", "arc": "trail",
             "curve": "graph", "weights": "weight", "skinning": "skin", "timeline": "playback", "loop": "cycle", "render": "render", "bone": "joint", "bones": "joint"}


def _words(text):
    """polySmoothFace -> poly smooth face"""
    return [w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", str(text))]


def _manual_index():
    """Everything this Maya can do, by name and by its own description: commands, menu tools and node types."""
    if _manual.get("maya") != cmds.about(version=True) or not _manual.get("items"):
        items = [("command", n, "") for n in cmds.help("[a-z]*", list=True) or []]
        for name in cmds.runTimeCommand(query=True, commandArray=True) or []:
            try:
                items.append(("menu tool", name, cmds.runTimeCommand(name, query=True, annotation=True) or ""))
            except Exception:
                pass
        items += [("node", n, "") for n in cmds.allNodeTypes() or []]
        _manual.update(maya=cmds.about(version=True), items=[(kind, name, text, set(_words(name)), set(_words(text))) for kind, name, text in items])
    return _manual["items"]


def _search_manual(search, limit=10):
    """Find the command, menu tool or node for a job described in ordinary words, with its page in Autodesk's own manual."""
    wanted = [w for w in _words(search) if len(w) > 2 and w not in ("the", "and", "for", "with", "how", "maya", "all", "this", "from", "into")]
    if not wanted:
        raise ValueError("Say in a few words what you want to do, for example: smooth skin weights.")
    asked = [{w, SAME_IDEA.get(w, w), w[:-1] if w.endswith("s") else w, w + "s"} for w in wanted]
    scored = []
    for kind, name, text, in_name, in_text in _manual_index():
        score = 0.0
        for group in asked:
            if group & in_name:
                score += 3
            elif any(len(g) > 3 and g in name.lower() for g in group):
                score += 2
            elif group & in_text:
                score += 1.6
        if score:
            scored.append((score * (1.0 if score >= 1.6 * len(asked) else 0.6) - 0.02 * len(in_name), kind, name, text))
    scored.sort(key=lambda x: (-x[0], x[2]))
    base = "https://help.autodesk.com/cloudhelp/%s/ENU/Maya-Tech-Docs/" % cmds.about(version=True).split(" ")[0]
    found, seen = [], set()
    for _, kind, name, text in scored:
        if name in seen or len(found) >= min(int(limit), 20):
            continue
        seen.add(name)
        entry = {"kind": kind, "name": name}
        if text:
            entry["does"] = text[:160]
        if kind == "command":
            entry["page"] = base + "CommandsPython/%s.html" % name
        elif kind == "node":
            entry["page"] = base + "Nodes/%s.html" % name
        else:
            entry["run"] = "maya.mel.eval('%s')" % name
        found.append(entry)
    return {"search": search, "maya": cmds.about(version=True), "found": found, "looked_through": len(_manual["items"]),
            "next": "Flags: maya_command_help command=NAME. For how a tool behaves, open its page, or search the web for: Autodesk Maya %s help %s." % (cmds.about(version=True), search)
            if found else "Nothing by that name in this Maya. Search the web for: Autodesk Maya %s help %s." % (cmds.about(version=True), search)}


def _command_help(command=None, flag=None, search=None):
    """What a command accepts in this person's own Maya version, from Maya itself, or a search when the name is not known."""
    if search:
        return _search_manual(search)
    name = re.sub(r"^(maya\.)?cmds\.", "", str(command or "").strip()).strip("() ;")
    if not re.match(r"^\w+$", name):
        raise ValueError("Give one command name, for example polySmooth.")
    if not hasattr(cmds, name):
        import difflib
        names = [n for n in dir(cmds) if not n.startswith("_")]
        close = [n for n in names if name.lower() in n.lower()][:12] or difflib.get_close_matches(name, names, 8, 0.6)
        return {"command": name, "exists": False, "maya": cmds.about(version=True), "similar": close,
                "note": "This Maya has no such command. It may belong to a plug-in that is not loaded, or to another Maya version."}
    try:
        text = cmds.help(name, language="python") or ""
    except Exception as exc:
        text = ""
        note = "Maya has no quick help for it (%s)." % str(exc).strip()[:120]
    else:
        note = None
    flags = {}
    for line in text.splitlines():
        found = re.match(r"^\s*-(\w+)\s+-(\w+)\s*(.*)$", line)
        if found:
            flags[found.group(2)] = "%s %s" % (found.group(1), re.sub(r"\s+", " ", found.group(3)).strip())
    if flag:
        want = str(flag).strip("- ")
        flags = {k: v for k, v in flags.items() if want.lower() in k.lower() or v.split(" ")[0] == want}
        if not flags:
            note = "No flag like %s in this Maya." % want
    reply = {"command": name, "exists": True, "maya": cmds.about(version=True), "flags": {k: v.strip() for k, v in flags.items()}}
    if not flags and text and not flag:
        reply["text"] = text.strip()[:1500]
    if note:
        reply["note"] = note
    return reply


def _help_for(error, code):
    """After a wrong flag or command name: what this Maya really offers, so the next try is right."""
    try:
        numbers = re.findall(r"^Line (\d+):", error, re.M)
        lines = code.splitlines()
        line = lines[int(numbers[-1]) - 1] if numbers and int(numbers[-1]) <= len(lines) else ""
        if re.search(r"Invalid flag", error):
            names = re.findall(r"cmds\.(\w+)\s*\(", line)
            if names:
                known = _command_help(names[0])
                if known.get("flags"):
                    return {"command": names[0], "flags_in_this_maya": sorted(known["flags"])}
        found = re.search(r"maya\.cmds'? has no attribute '(\w+)'", error)
        if found:
            known = _command_help(found.group(1))
            return {"command": found.group(1), "not_in_this_maya": True, "similar": known.get("similar", [])}
    except Exception:
        pass
    return None


def _object_info(nodes=None):
    """One look at what an object is and what holds it, before it is changed. Read only."""
    names = nodes or cmds.ls(selection=True) or []
    if not names:
        raise ValueError("Name the objects, or ask the person to select them.")
    if len(names) > 8:
        raise ValueError("8 objects at most in one call (%d given)." % len(names))
    reply = {}
    for name in names:
        found = cmds.ls(name, long=True) or []
        if len(found) != 1:
            reply[name] = "does not exist" if not found else {"several_with_this_name": found[:10]}
            continue
        node, info = found[0], {}
        shapes = [] if cmds.nodeType(node) == "joint" else (cmds.listRelatives(node, shapes=True, noIntermediate=True, fullPath=True) or [])
        info["type"] = cmds.nodeType(shapes[0]) if shapes else cmds.nodeType(node)
        parent = cmds.listRelatives(node, parent=True)
        if parent:
            info["parent"] = parent[0]
        children = [c for c in (cmds.listRelatives(node, children=True, type="transform") or [])
                    if not cmds.objectType(c, isAType="constraint")]
        if children:
            info["children"] = {"count": len(children), "first": children[:6]}
        if cmds.referenceQuery(node, isNodeReferenced=True):
            info["referenced"] = cmds.referenceQuery(node, filename=True, shortName=True)
        moves = cmds.objectType(node, isAType="transform")
        if moves:
            for attr, usual in (("translate", 0), ("rotate", 0), ("scale", 1)):
                value = [round(v, 4) for v in cmds.getAttr("%s.%s" % (node, attr))[0]]
                if any(abs(v - usual) > 1e-4 for v in value):
                    info[attr] = value
            if not cmds.getAttr(node + ".visibility"):
                info["hidden"] = True
        locked = cmds.listAttr(node, locked=True, keyable=True) or cmds.listAttr(node, locked=True) or []
        if locked:
            info["locked"] = locked[:12]
        driven, keyed = {}, []
        pairs = cmds.listConnections(node, source=True, destination=False, connections=True, plugs=True, skipConversionNodes=True) or []
        for into, source in zip(pairs[::2], pairs[1::2]):
            attr, origin = into.split(".", 1)[1], source.split(".")[0]
            kind = cmds.nodeType(origin)
            if kind.startswith("animCurveT"):
                keyed.append(attr)
            elif attr != "drawOverride" and "instObjGroups" not in attr and not kind.startswith("animCurveU"):
                driven.setdefault("%s (%s)" % (origin, kind), []).append(attr)
            elif kind.startswith("animCurveU"):
                driven.setdefault("%s (driven key)" % origin, []).append(attr)
        if keyed:
            info["keyed"] = keyed[:20]
        if driven:
            info["driven_by"] = {k: v[:6] for k, v in list(driven.items())[:12]}
        constraints = {}
        for one in set(cmds.listRelatives(node, children=True, type="constraint", fullPath=True) or []):
            kind = cmds.nodeType(one)
            try:
                constraints[one.split("|")[-1]] = {"type": kind, "follows": getattr(cmds, kind)(one, query=True, targetList=True) or []}
            except Exception:
                constraints[one.split("|")[-1]] = {"type": kind}
        if constraints:
            info["constraints"] = constraints
        layers = cmds.listConnections(node, type="displayLayer") or []
        if layers:
            info["display_layer"] = layers[0]
        if shapes and info["type"] == "mesh":
            info["mesh"] = {"vertices": cmds.polyEvaluate(node, vertex=True), "faces": cmds.polyEvaluate(node, face=True)}
        if shapes:
            groups = set()
            for shape in shapes:
                groups.update(cmds.listConnections(shape, type="shadingEngine") or [])
            mats = sorted(set(m for g in groups for m in (cmds.listConnections(g + ".surfaceShader") or [])))
            if mats:
                info["materials"] = mats[:10]
            history = [h for h in (cmds.listHistory(shapes[0], pruneDagObjects=True) or []) if h != shapes[0].split("|")[-1]]
            steps = {}
            for h in history:
                kind = cmds.nodeType(h)
                if kind not in ("groupId", "groupParts", "shadingEngine", "objectSet", "tweak", "dagPose") and not kind.startswith("animCurve"):
                    steps[kind] = steps.get(kind, 0) + 1
            if steps:
                info["history"] = steps
            for skin in [h for h in history if cmds.nodeType(h) == "skinCluster"][:1]:
                info["skin"] = {"node": skin, "joints": len(cmds.skinCluster(skin, query=True, influence=True) or [])}
        reply[name] = info
    return reply


def _run_python(code, character=None):
    risk = _crash_risk(code)
    if risk:
        return {"stdout": "", "result": None, "error": "Not run, to protect Maya and the file: the script %s. "
                "Do the job with normal scene commands in smaller steps, without this." % risk}
    free = _free_memory()
    if free is not None and free < LOW_MEMORY_MB:
        return {"stdout": "", "result": None, "error": "Not run: only %d MB of memory is free, so Maya could crash. "
                "Ask the person to save and close other programs or restart Maya, then continue." % free}
    scope = {"cmds": cmds, "__name__": "__claude__"}
    out = io.StringIO()
    error = heavy = None
    chunk = "Claude %d" % time.time_ns()  # unique, so only this run is ever undone
    touched = set()
    replaced, callbacks = [], []  # replaced: the script started a new scene or opened another one
    for event in (om.MSceneMessage.kBeforeNew, om.MSceneMessage.kBeforeOpen):
        try:
            callbacks.append(om.MSceneMessage.addCallback(event, lambda *_: replaced.append(True)))
        except Exception:
            pass
    windows_before, before = set(_windows_now()), _counts()
    people = _characters()
    outsiders = _other_controls(people, character) if character else {}
    keys_before = _key_marks(outsiders)
    lock_before = _lock_on()
    _run_started[0] = time.time()
    _script_text[0] = code
    marker, unsaved = None, cmds.file(query=True, modified=True)
    watch_flag = not re.search(r"\bsave|\brename", code)  # a script that saves needs the real unsaved flag
    if watch_flag:
        cmds.file(modified=False)  # Maya sets it again at the first real change
    cmds.undoInfo(openChunk=True, chunkName=chunk)
    try:
        with _watch_rig() as touched, contextlib.redirect_stdout(out), _heavy_guard():
            exec(compile(code, SCRIPT_NAME, "exec"), scope)
    except _TooHeavy as exc:
        heavy = "STOP. %s" % exc
    except _NoDelete as exc:
        heavy = str(exc)
    except BaseException as exc:
        error = _script_error(exc, code)
    finally:
        edited = bool(touched) or not watch_flag or cmds.file(query=True, modified=True)
        if edited and not replaced:
            try:
                marker = _stamp_bump()
            except Exception:
                marker = None
        cmds.undoInfo(closeChunk=True)
        if watch_flag and unsaved and not replaced:
            cmds.file(modified=True)
        _run_started[0] = 0.0
        _script_text[0] = ""
        if _lock_on() != lock_before:
            _set_lock(lock_before)
        for callback in callbacks:
            try:
                om.MMessage.removeCallback(callback)
            except Exception:
                pass
    if heavy:  # take the half-done work back so the scene is as it was
        _close_new_windows(windows_before)
        if not replaced and _undo_run(marker):
            heavy += " The scene is as it was: the partial work was undone."
        return {"stdout": out.getvalue(), "result": None, "error": heavy}
    if touched and replaced:
        touched = set()  # a new or opened scene: the old bones were closed, not edited
    if touched:
        undone = _undo_run(marker)
        names = ", ".join(sorted(n.split("|")[-1] for n in touched)[:8])
        error = "%s Touched: %s. %s" % (LOCKED, names, "The whole command was undone." if undone
                                        else "Maya could NOT undo it; check these nodes or use the backup.")
    elif outsiders and not replaced:
        moved = sorted(name for name, mark in _key_marks(outsiders).items() if mark != keys_before.get(name))
        if moved:
            undone = _undo_run(marker)
            error = "This also changed another character (%s), so %s. Work only on %s." % (
                ", ".join(moved[:3]), "all of it was undone" if undone else "check it: Maya could not undo it", character)
    reply = {"stdout": out.getvalue(), "result": scope.get("result"), "error": error}
    tip = _help_for(error, code) if error else None
    if tip:
        reply["help"] = tip
    if not error and not replaced:
        after = _counts()
        reply["changed"] = {"scene_edited": edited,
                            "keys": after["keys"] - before["keys"], "nodes": after["nodes"] - before["nodes"]}
        if len(people) > 1 and not character and reply["changed"]["scene_edited"]:
            reply["note"] = "Several characters are in this scene. Pass character= so the others are protected."
    opened = _note_new_windows(windows_before)
    if opened:
        reply["windows_opened"] = opened
        reply["close_them"] = "This script opened a window. When you are done with it, close it with maya_close_windows."
    return reply


def _scene_info():
    return {
        "maya_version": cmds.about(version=True),
        "scene": cmds.file(query=True, sceneName=True),
        "unsaved_changes": cmds.file(query=True, modified=True),
        "time_unit": cmds.currentUnit(query=True, time=True),
        "frame_range": [cmds.playbackOptions(query=True, minTime=True),
                        cmds.playbackOptions(query=True, maxTime=True)],
        "current_frame": cmds.currentTime(query=True),
        "top_nodes": cmds.ls(assemblies=True),
        "selection": cmds.ls(selection=True),
    }


def _screenshot(size="small"):
    wh = [1280, 720] if size == "large" else [640, 360]
    path = os.path.join(tempfile.gettempdir(), "claude_maya_view.png")
    frame = cmds.currentTime(query=True)
    recording = cmds.undoInfo(query=True, stateWithoutFlush=True)
    if not _looking[0]:
        cmds.undoInfo(stateWithoutFlush=False)  # a screenshot must not add an undo entry
    try:
        cmds.playblast(frame=[frame], format="image", compression="png",
                       completeFilename=path, viewer=False, offScreen=True,
                       percent=100, widthHeight=wh, showOrnaments=True)
    finally:
        if not _looking[0]:
            cmds.undoInfo(stateWithoutFlush=recording)
    with open(path, "rb") as handle:
        data = base64.b64encode(handle.read()).decode("ascii")
    os.remove(path)
    return {"png_base64": data}


_last_save = [0.0]


def _safe_save():
    """Save with the viewport paused, so Maya does nothing else while it writes the file."""
    try:
        cmds.refresh(suspend=True)
    except Exception:
        pass
    try:
        path = cmds.file(save=True, force=True)
    finally:
        try:
            cmds.refresh(suspend=False)
        except Exception:
            pass
    _last_save[0] = time.time()
    return path


def _save():
    if not cmds.file(query=True, sceneName=True):
        raise RuntimeError("The scene has no file name yet. Save it once by hand first.")
    return {"saved": _safe_save()}


COPY_TAG = re.compile(r"_(auto|manual|recovery)_\d{8}_\d{6}(_\d+)?$")
VERSION_TAG = re.compile(r"^(?P<base>.*?)(?P<sep>[_.\- ]?)(?P<v>[vV])(?P<num>\d+)$")


def _next_version(folder, stem, ext):
    """XyZ_V000 -> XyZ_V001, or one past the newest version already in the folder."""
    stem = COPY_TAG.sub("", stem)
    found = VERSION_TAG.match(stem)
    if found:
        base, sep, v, width = found["base"], found["sep"], found["v"], len(found["num"])
        numbers = [int(found["num"])]
    else:
        base, sep, v, width, numbers = stem, "_", "V", 3, [0]
    pattern = re.compile(r"^%s%s[vV](\d+)\.m[ab]$" % (re.escape(base), re.escape(sep)))
    for name in os.listdir(folder) if os.path.isdir(folder) else []:
        match = pattern.match(name)
        if match:
            numbers.append(int(match.group(1)))
    return os.path.join(folder, "%s%s%s%0*d%s" % (base, sep, v, width, max(numbers) + 1, ext))


def _promote_backup():
    """If the open scene is one of the backup copies, carry on in a new version in the main folder."""
    scene = cmds.file(query=True, sceneName=True)
    if not scene or os.path.basename(os.path.dirname(scene)) != "claude_backups":
        return None
    main = os.path.dirname(os.path.dirname(scene))
    stem, ext = os.path.splitext(os.path.basename(scene))
    target = _next_version(main, stem, ext)
    cmds.file(rename=target)
    cmds.file(type="mayaBinary" if ext.lower() == ".mb" else "mayaAscii")
    _safe_save()
    return target


_backed_up = set()


def _backup_folder(scene):
    """claude_backups beside the scene. A scene opened from there does not get a folder inside it."""
    folder = os.path.dirname(scene)
    return folder if os.path.basename(folder) == "claude_backups" else os.path.join(folder, "claude_backups")


def _tidy(folder):
    """Remove a backup folder that has nothing left in it but thumbnails Maya or Windows made."""
    if os.path.basename(folder) not in ("claude_backups", "claude_maya_recovery"):
        return
    try:
        if all(name in (".mayaSwatches", "Thumbs.db", "desktop.ini", ".DS_Store") for name in os.listdir(folder)):
            shutil.rmtree(folder)
    except OSError:
        pass


def _backup(label="manual"):
    """Copy the last saved scene file into a claude_backups folder beside it."""
    scene = cmds.file(query=True, sceneName=True)
    if not scene or not os.path.isfile(scene):
        return {"backup": None, "note": "Scene has never been saved, so there is no file to copy."}
    folder = _backup_folder(scene)
    os.makedirs(folder, exist_ok=True)
    stem, ext = os.path.splitext(os.path.basename(scene))
    base = "%s_%s_%s" % (stem, label, time.strftime("%Y%m%d_%H%M%S"))
    target, number = os.path.join(folder, base + ext), 1
    while os.path.exists(target):
        number += 1
        target = os.path.join(folder, "%s_%d%s" % (base, number, ext))
    shutil.copy2(scene, target)
    # the new copy is written, so the older ones this tool made are no longer needed
    _delete([old for old in _copies(folder, stem, "auto|manual|recovery")
             if os.path.basename(old) != os.path.basename(target)])
    return {"backup": target, "note": "Copy of the last saved file. Unsaved changes are not in it."}


def _auto_backup():
    """Once per scene per Maya session, before the first change."""
    scene = cmds.file(query=True, sceneName=True)
    if not scene or scene in _backed_up:
        return None
    try:
        info = _backup("auto")
    except Exception as exc:
        return {"backup": None, "note": "Automatic backup failed: %s" % exc}
    if info["backup"]:
        _backed_up.add(scene)
    return info


def _find_nodes(pattern="*", node_type="", limit=200):
    kwargs = {"long": False}
    if node_type:
        kwargs["type"] = node_type
    nodes = cmds.ls(pattern or "*", **kwargs) or []
    limit = max(1, min(int(limit), 1000))
    return {"total": len(nodes),
            "nodes": [{"name": n, "type": cmds.nodeType(n)} for n in nodes[:limit]]}


def _get_attributes(nodes, attributes=None):
    data = {}
    for node in nodes[:100]:
        if not cmds.objExists(node):
            data[node] = "not found"
            continue
        names = attributes or cmds.listAttr(node, keyable=True) or []
        values = {}
        for name in names:
            try:
                values[name] = cmds.getAttr("%s.%s" % (node, name))
            except Exception as exc:
                values[name] = "unreadable: %s" % exc
        data[node] = values
    return data


def _get_animation(nodes):
    data = {}
    for node in nodes[:100]:
        if not cmds.objExists(node):
            data[node] = "not found"
            continue
        curves = {}
        for name in cmds.listAttr(node, keyable=True) or []:
            plug = "%s.%s" % (node, name)
            try:
                times = cmds.keyframe(plug, query=True, timeChange=True)
                if times:
                    values = cmds.keyframe(plug, query=True, valueChange=True)
                    curves[name] = list(zip(times, values))
            except Exception:
                continue
        data[node] = curves
    return data


MAX_KEYS_PER_CALL = 300


def _set_keyframes(keys):
    if len(keys) > MAX_KEYS_PER_CALL:
        raise RuntimeError("Too many keys in one call (%d, limit %d). Nothing was set, so Maya is safe. "
                           "Use maya_write_animation, which takes a whole animation at once." % (len(keys), MAX_KEYS_PER_CALL))
    problems = []
    protected = set(cmds.ls(_protected(), long=True) or []) if _lock_on() else set()
    for key in keys:
        plug = "%s.%s" % (key["node"], key["attribute"])
        if not cmds.objExists(plug):
            problems.append("%s does not exist" % plug)
        elif cmds.getAttr(plug, lock=True):
            problems.append("%s is locked" % plug)
        elif protected.intersection(cmds.ls(key["node"], long=True) or []):
            problems.append("%s: %s" % (plug, LOCKED))
    if problems:
        raise RuntimeError("No keys were set. " + "; ".join(problems[:20]))
    backup = _auto_backup()
    done = 0
    cmds.undoInfo(openChunk=True, chunkName="Claude")
    try:
        _stamp_bump()
        for key in keys:
            done += cmds.setKeyframe(key["node"], attribute=key["attribute"],
                                     time=key["frame"], value=key["value"]) or 0
    finally:
        cmds.undoInfo(closeChunk=True)
    return {"requested": len(keys), "keys_set": done, "auto_backup": backup}


WRITE_TANGENTS = {"auto": ("auto", "auto"), "spline": ("spline", "spline"), "linear": ("linear", "linear"), "flat": ("flat", "flat"),
                  "clamped": ("clamped", "clamped"), "plateau": ("plateau", "plateau"), "step": ("auto", "step"), "fast": ("fast", "fast"), "slow": ("slow", "slow")}


def _write_plan(curves, delay, tangent, span):
    """Turn the short form into clean lists: plug -> [(frame, value, tangent)]. Pure checking, nothing is changed."""
    plan, wrong = {}, []
    if tangent not in WRITE_TANGENTS:
        wrong.append("tangent %s is not known: %s" % (tangent, ", ".join(sorted(WRITE_TANGENTS))))
    for plug, keys in (curves or {}).items():
        control = plug.rsplit(".", 1)[0]
        late, rows = float((delay or {}).get(plug, (delay or {}).get(control, 0)) or 0), {}
        for key in keys if isinstance(keys, (list, tuple)) else []:
            try:
                frame, value, kind = float(key[0]), float(key[1]), key[2] if len(key) > 2 else tangent
            except (TypeError, ValueError, IndexError, KeyError):
                wrong.append("%s: %s is not [frame, value]" % (plug, str(key)[:40]))
                continue
            if frame != frame or value != value or abs(value) > 1e9:
                wrong.append("%s: %s is not a real number" % (plug, str(key)[:40]))
                continue
            if kind not in WRITE_TANGENTS:
                wrong.append("%s: tangent %s is not known" % (plug, kind))
                continue
            if span and late:  # the first and last frame of the span keep their place, so the delay cannot leak out
                frame = frame if frame <= span[0] or frame >= span[1] else min(max(frame + late, span[0]), span[1])
            else:
                frame += late
            rows[frame] = (value, kind)
        if span and any(f < span[0] - 1e-6 or f > span[1] + 1e-6 for f in rows):
            wrong.append("%s has keys outside %g-%g" % (plug, span[0], span[1]))
        if "." not in plug or not rows:
            wrong.append("%s: write it as control.attribute with at least one [frame, value]" % plug)
        else:
            plan[plug] = [(f, v, k) for f, (v, k) in sorted(rows.items())]
    return plan, wrong


def _write_animation(curves, range=None, tangent="auto", delay=None, loop=False, character=None):
    """A whole animation in one go: everything is checked first, then written as one undo step and read back."""
    span = [float(min(range)), float(max(range))] if range and len(range) == 2 and range[0] != range[1] else None
    if range and not span:
        raise ValueError("range is [first frame, last frame].")
    plan, wrong = _write_plan(curves, delay, tangent, span)
    count, most = sum(len(k) for k in plan.values()), _limits()["keys"]
    if count > most:
        raise RuntimeError("Nothing was written: %d keys, and this scene takes %d in one go. Send it in two parts." % (count, most))
    if loop and not span:
        wrong.append("loop needs range=[first, last]")
    protected = set(cmds.ls(_protected(), long=True) or []) if _lock_on() else set()
    others = set()
    if character:
        others = {n for n in cmds.ls(list(_other_controls(_characters(), character)), long=True) or []}
    real = {}
    for plug in plan:
        node, attribute = plug.rsplit(".", 1)
        found = cmds.ls(node, long=True) or []
        if len(found) != 1:
            wrong.append("%s %s" % (node, "is not in the scene" if not found else "is there %d times: use the full path" % len(found)))
            continue
        full = "%s.%s" % (found[0], attribute)
        if not cmds.objExists(full):
            wrong.append("%s does not exist" % plug)
        elif cmds.getAttr(full, lock=True):
            wrong.append("%s is locked" % plug)
        elif found[0] in protected:
            wrong.append("%s: %s" % (plug, LOCKED))
        elif found[0] in others:
            wrong.append("%s belongs to another character" % plug)
        else:
            source = (cmds.listConnections(full, source=True, destination=False, skipConversionNodes=True) or [None])[0]
            kind = cmds.nodeType(source) if source else ""
            if source and not kind.startswith(("animCurve", "animBlend", "pairBlend", "character")):
                wrong.append("%s is driven by %s (%s)" % (plug, source, kind))
            else:
                real[plug] = (found[0], cmds.attributeName(full, long=True))
    if wrong:
        raise RuntimeError("Nothing was written. " + "; ".join(wrong[:15]) + ("; and %d more" % (len(wrong) - 15) if len(wrong) > 15 else ""))
    backup, begun, marker, error = _auto_backup(), time.time(), None, None
    cmds.undoInfo(openChunk=True, chunkName="Claude")
    try:
        cmds.refresh(suspend=True)
        marker = _stamp_bump()
        for plug, keys in plan.items():
            if time.time() - begun > 25:
                raise RuntimeError("it took over 25 seconds. Send it in two parts")
            node, attribute = real[plug]
            on = {"attribute": attribute}
            old = cmds.keyframe(node, query=True, timeChange=True, **on) or []
            if span:
                before, after = [t for t in old if t < span[0] - 1e-6], [t for t in old if t > span[1] + 1e-6]
                if before:  # the curve outside the range keeps its shape
                    cmds.keyTangent(node, edit=True, time=(max(before), max(before)), inTangentType="fixed", **on)
                if after:
                    cmds.keyTangent(node, edit=True, time=(min(after), min(after)), outTangentType="fixed", **on)
                if len(before) + len(after) < len(old):
                    if before or after:
                        cmds.cutKey(node, time=(span[0], span[1]), clear=True, **on)
                    else:
                        cmds.cutKey(node, clear=True, **on)
            for frame, value, kind in keys:
                into, out = WRITE_TANGENTS[kind]
                cmds.setKeyframe(node, time=frame, value=value, inTangentType=into, outTangentType=out, **on)
            if loop and len(keys) >= 3 and keys[0][0] == span[0] and keys[-1][0] == span[1]:
                length, grow = span[1] - span[0], keys[-1][1] - keys[0][1]
                extra = [(keys[-2][0] - length, keys[-2][1] - grow), (keys[1][0] + length, keys[1][1] + grow)]
                there = [t for t in cmds.keyframe(node, query=True, timeChange=True, **on) or [] if t < span[0] - 1e-6 or t > span[1] + 1e-6]
                if not there:  # borrow the neighbours from the next round, so the seam is smooth, then take them away again
                    for frame, value in extra:
                        cmds.setKeyframe(node, time=frame, value=value, inTangentType="auto", outTangentType="auto", **on)
                    for frame in span:
                        cmds.keyTangent(node, edit=True, time=(frame, frame), inTangentType="spline", outTangentType="spline", **on)
                        cmds.keyTangent(node, edit=True, time=(frame, frame), inTangentType="fixed", outTangentType="fixed", **on)
                    for frame, value in extra:
                        cmds.cutKey(node, time=(frame, frame), clear=True, **on)
    except Exception as exc:
        error = str(exc).strip()
    finally:
        cmds.undoInfo(closeChunk=True)
        cmds.refresh(suspend=False)
    if error:
        raise RuntimeError("Stopped: %s. %s" % (error, "All of it was undone." if _undo_run(marker) else "Maya could not undo it: check these controls."))
    missed = []
    for plug, keys in plan.items():
        node, attribute = real[plug]
        for frame, value, _ in (keys[0], keys[len(keys) // 2], keys[-1]):
            got = cmds.getAttr("%s.%s" % (node, attribute), time=frame)
            if isinstance(got, (int, float)) and abs(got - value) > max(0.01, abs(value) * 1e-4):
                missed.append("%s at %g is %.3f, not %.3f" % (plug, frame, got, value))
                break
    reply = {"keys_written": count, "channels": len(plan), "seconds": round(time.time() - begun, 2), "read_back": "every channel holds its values" if not missed else missed[:10]}
    if missed:
        reply["note"] = "These do not follow their keys: an animation layer, a limit on the control or a constraint is in the way."
    if backup:
        reply["auto_backup"] = backup
    return reply


_looking = [False]  # True while frames are being visited
LOOK = "Claude look"


@contextlib.contextmanager
def _visit_frames(draw=False):
    """Look at other frames and come back: no redraw, and a pose that is not keyed yet is put back.
    Undo stays on: moving time while it is off makes Maya merge earlier undo steps. The visit is one named step
    that is taken off the undo list again, so undo works exactly as it did before looking."""
    original, loose = cmds.currentTime(query=True), []
    for curve in (cmds.ls(type=list(TANGENT_NAMES)) or [])[:6000]:
        try:
            plug = (cmds.listConnections(curve + ".output", plugs=True, destination=True, source=False) or [None])[0]
            value = cmds.getAttr(plug)
            if abs(value - cmds.keyframe(curve, query=True, eval=True, time=(original, original))[0]) > 1e-4:
                loose.append((plug, value))
        except Exception:
            continue
    unsaved = cmds.file(query=True, modified=True)
    chunk = "%s %d" % (LOOK, time.time_ns())
    cmds.undoInfo(openChunk=True, chunkName=chunk)
    _looking[0] = True
    marker = _stamp_bump()
    if not draw:
        cmds.refresh(suspend=True)
    try:
        yield
    finally:
        cmds.currentTime(original)
        _looking[0] = False
        cmds.undoInfo(closeChunk=True)
        _undo_run(marker)
        if cmds.currentTime(query=True) != original:
            cmds.currentTime(original)
        for plug, value in loose:
            try:
                cmds.setAttr(plug, value)
            except Exception:
                pass
        cmds.file(modified=unsaved)
        if not draw:
            cmds.refresh(suspend=False)


def _preview_frames(frames):
    images = []
    with _visit_frames(draw=True):
        for frame in frames[:8]:
            cmds.currentTime(frame)
            images.append({"frame": frame, "png_base64": _screenshot("small")["png_base64"]})
    return {"images": images}


HEAVY_FACES = 200000  # above this only the quick checks run on a mesh
COLOUR_INPUT = re.compile(r"(^|\.)(\w*color|outcolor|diffuse|albedo)[RGB]?$", re.I)
DATA_INPUT = re.compile(r"rough|metal|normal|bump|displace|height|mask|weight|opacity|transpar|occlusion|gloss|anisotropy|thickness|specularIOR|cutout|subsurface$|transmission$|^coat$|^sheen$", re.I)
DATA_NAME = re.compile(r"(rough|metal(ness|lic)?|normal|_nrm|_nor|_n\b|bump|height|disp|occlusion|_ao\b|_orm\b|mask|gloss)", re.I)


def _asset_meshes(nodes):
    """The meshes to check: the given ones, the selection, or everything that is not hidden history."""
    picked = cmds.ls(nodes or cmds.ls(selection=True) or [], long=True, objectsOnly=True) or []
    if nodes and not picked:
        raise ValueError("Not in the scene: %s" % ", ".join(nodes[:5]))
    shapes = cmds.ls(picked, dag=True, type="mesh", noIntermediate=True, long=True) if picked else []
    if not shapes and not nodes:  # nothing useful is selected: the whole scene
        shapes = cmds.ls(type="mesh", noIntermediate=True, long=True)
    return list(dict.fromkeys(shapes or []))


def _model_faults(shape):
    """What a lead modeler finds on one mesh. Reads only."""
    fn = om.MFnMesh(om.MSelectionList().add(shape).getDagPath(0))
    counts, corners = fn.getVertices()
    counts, corners = list(counts), list(corners)
    sides = {3: 0, 4: 0, 5: 0}
    for n in counts:
        sides[min(n, 5)] = sides.get(min(n, 5), 0) + 1
    points = fn.getPoints(om.MSpace.kWorld)
    faults, about = [], {"faces": len(counts), "points": len(points), "triangles": sum(max(n - 2, 0) for n in counts),
                         "four_sided_percent": round(100.0 * sides[4] / max(len(counts), 1))}
    node = cmds.listRelatives(shape, parent=True, fullPath=True)[0]
    skinned = bool(cmds.ls(cmds.listHistory(shape, pruneDagObjects=True) or [], type="skinCluster"))

    def add(problem, fix, faces=None):
        faults.append(dict({"problem": problem, "fix": fix}, **({"where": faces} if faces else {})))

    if not counts:
        add("empty mesh", "Delete it.")
        return faults, about
    if sides[5]:
        start = [i for i, n in enumerate(counts) if n > 4]
        add("%d faces with five or more sides" % sides[5], "Cut them into four-sided faces (polyMultiCut or polyTriangulate then polyQuad). Flat, stiff parts can keep them if nothing is smoothed.",
            ["%s.f[%d]" % (_short(node), i) for i in start[:6]])
    if len(counts) <= HEAVY_FACES:
        edges, at, zero, doubled, faces_seen = {}, 0, [], [], set()
        volume = 0.0
        for index, n in enumerate(counts):
            ring = corners[at:at + n]
            at += n
            key = tuple(sorted(ring))
            if key in faces_seen:
                doubled.append(index)
            faces_seen.add(key)
            a = points[ring[0]]
            area = om.MVector()
            for k in range(n):
                x, y = ring[k], ring[(k + 1) % n]
                edges.setdefault((min(x, y), max(x, y)), []).append(x < y)
                if 0 < k < n - 1:
                    b, c = points[ring[k]], points[ring[k + 1]]
                    cross = (b - a) ^ (c - a)
                    area += cross
                    volume += om.MVector(a) * cross
            if area.length() < 1e-7:
                zero.append(index)
        open_edges = sum(1 for e in edges.values() if len(e) == 1)
        shared = sum(1 for e in edges.values() if len(e) > 2)
        turned = sum(1 for e in edges.values() if len(e) == 2 and e[0] == e[1])
        about["open_edges"] = open_edges
        if shared:
            add("%d edges are shared by three or more faces" % shared, "Remove the inner faces or split the part: cmds.polyInfo(nonManifoldEdges=True) names the edges.")
        if doubled:
            add("%d doubled faces" % len(doubled), "Delete the copies.", ["%s.f[%d]" % (_short(node), i) for i in doubled[:6]])
        if zero:
            add("%d faces without any area" % len(zero), "Merge the points that lie on each other (polyMergeVertex distance 0.001) or delete these faces.", ["%s.f[%d]" % (_short(node), i) for i in zero[:6]])
        if turned:
            add("faces point different ways", "cmds.polyNormal(mesh, normalMode=2) makes them agree.")
        elif not open_edges and volume < 0 and not shared and not any(v < 0 for v in cmds.getAttr(node + ".scale")[0]):
            add("the whole mesh is inside out", "cmds.polyNormal(mesh, normalMode=0) turns it.")
        # points on top of each other that are not joined
        spots = {}
        for p in points:
            spots.setdefault((round(p.x, 3), round(p.y, 3), round(p.z, 3)), []).append(1)
        loose = sum(len(v) - 1 for v in spots.values())
        if loose and open_edges:
            add("%d points lie on another point without being joined" % loose, "polyMergeVertex(mesh, distance=0.001) if the surface should be closed there.")
    used = len(set(corners))
    if used < len(points):
        add("%d loose points" % (len(points) - used), "Delete them.")
    scale = cmds.getAttr(node + ".scale")[0]
    if any(v < 0 for v in scale):
        add("negative scale", "Freeze transforms, then check that the faces point outward.")
    elif not skinned and any(abs(v - 1) > 1e-3 for v in scale):
        add("scale is not 1", "Freeze it with makeIdentity before UVs, rigging or export.")
    steps = [h for h in cmds.listHistory(shape, pruneDagObjects=True) or [] if h != shape.split("|")[-1] and cmds.nodeType(h).startswith("poly")]
    if len(steps) > 2 and not skinned:
        add("%d modeling steps still in the history" % len(steps), "When the shape is final: cmds.delete(mesh, constructionHistory=True).")
    if re.match(r"^(p(Sphere|Cube|Cylinder|Plane|Torus|Cone|Pipe|Disc)|polySurface|group|transform)\d*$", _short(node)):
        add("still has Maya's own name", "Rename it after what it is.")
    box = cmds.exactWorldBoundingBox(shape)
    about["size"] = [round(box[i + 3] - box[i], 2) for i in range(3)]
    # UVs
    sets = fn.getUVSetNames()
    if not sets or not fn.numUVs(sets[0]):
        add("no UVs", "Needed before texturing: maya_guide topic texturing.")
    else:
        uv_counts, _ = fn.getAssignedUVs(sets[0])
        bare = sum(1 for n in uv_counts if not n)
        if bare:
            add("%d faces have no UVs" % bare, "Project and sew them.")
        us, vs = fn.getUVs(sets[0])
        tiles = {(int(u // 1), int(v // 1)) for u, v in zip(us, vs) if 1e-4 < u % 1 < 0.9999 and 1e-4 < v % 1 < 0.9999}
        about["uv_tiles"] = len(tiles) or 1
        if any(t[0] < 0 or t[1] < 0 or t[0] > 9 for t in tiles):
            add("UVs lie outside the usable tiles", "Move the shells into 0 to 1, or into UDIM tiles to the right and up.")
        if len(counts) <= 20000 and not bare:
            try:
                over = cmds.polyUVOverlap(shape + ".f[*]", overlappingComponents=True) or []
                hit = len(cmds.ls(over, flatten=True) or []) if over else 0
                if hit:
                    add("UVs of %d faces lie on each other" % hit, "Fine for mirrored or repeated parts, wrong before baking. Lay out again: polyMultiLayoutUV.")
            except Exception:
                pass
    return faults, about


def _texture_use(node):
    """Where a texture ends up: (kind, input name). kind is colour, data or unknown."""
    seen, open_list, first = set(), [(node, 0)], None
    while open_list:
        here, depth = open_list.pop(0)
        if here in seen or depth > 5:
            continue
        seen.add(here)
        pairs = cmds.listConnections(here, source=False, destination=True, plugs=True, connections=True) or []
        for source, target in zip(pairs[::2], pairs[1::2]):
            name, plug = target.split(".", 1)
            kind = cmds.nodeType(name)
            if kind in ("defaultTextureList", "defaultShaderList", "materialInfo", "nodeGraphEditorInfo", "hyperShadePrimaryNodeEditorSavedTabsInfo", "partition", "script"):
                continue
            leaf = plug.split(".")[-1]
            if kind in ("bump2d", "aiNormalMap", "aiBump2d", "displacementShader") or DATA_INPUT.search(leaf):
                return "data", target
            if cmds.getClassification(kind, satisfies="shader/surface") or cmds.getClassification(kind, satisfies="light"):
                return ("colour" if COLOUR_INPUT.search(leaf) else "unknown"), target
            first = first or target
            open_list.append((name, depth + 1))
    return "unknown", first


def _texture_faults():
    """Files, colour spaces and connections of every texture, and what the meshes wear."""
    faults, listed = [], []
    root = os.path.normcase(os.path.normpath(cmds.workspace(query=True, rootDirectory=True) or ""))
    for node in (cmds.ls(type="file") or [])[:300] + (cmds.ls(type="aiImage") or [] if "aiImage" in (cmds.allNodeTypes() or []) else [])[:300]:
        arnold = cmds.nodeType(node) == "aiImage"
        path = cmds.getAttr(node + (".filename" if arnold else ".fileTextureName")) or ""
        space = cmds.getAttr(node + ".colorSpace") or ""
        use, where = _texture_use(node)
        entry = {"node": node, "file": os.path.basename(path), "colour_space": space, "goes_to": where}
        listed.append(entry)

        def add(problem, fix):
            faults.append({"texture": node, "problem": problem, "fix": fix})
        if not path:
            add("no picture chosen", "Set the file, or delete the node.")
            continue
        real = cmds.workspace(expandName=path)
        pattern = re.sub(r"<[^>]+>|(?<=[._])1\d{3}(?=\.\w+$)|%\(?\w*\)?0?\d*d", "*", real)
        if not (os.path.exists(real) or glob.glob(pattern)):
            add("the picture is missing: %s" % path, "Find it, or put it in the project's sourceimages folder.")
        elif os.path.isabs(path) and root and not os.path.normcase(os.path.normpath(path)).startswith(root):
            add("the picture lies outside the project", "Copy it into sourceimages, so it is not lost on another computer.")
        if where is None:
            add("not connected to anything", "Connect it or delete it.")
        if use == "unknown" and DATA_NAME.search(entry["file"]):
            use = "data"
        raw = bool(re.search(r"\braw\b|linear", space, re.I))
        if use == "data" and not raw:
            add("this is data (%s), but it is read as %s" % ((where or "by its name").split(".")[-1], space),
                "cmds.setAttr('%s.colorSpace', 'Raw', type='string')%s" % (node, "" if arnold else "; cmds.setAttr('%s.ignoreColorSpaceFileRules', 1)" % node))
        elif use == "colour" and re.search(r"\braw\b", space, re.I) and not path.lower().endswith((".exr", ".hdr", ".tx")):
            add("this is a colour, but it is read as Raw", "cmds.setAttr('%s.colorSpace', 'sRGB', type='string')" % node)
        if use == "colour" and DATA_NAME.search(entry["file"]):
            add("the file name says data, but it goes into a colour input", "Check the connection.")
        for bump in cmds.listConnections(node, source=False, destination=True, type="bump2d") or []:
            if re.search(r"normal|_nrm|_nor|_n\.", entry["file"], re.I) and cmds.getAttr(bump + ".bumpInterp") == 0:
                add("a normal map is used as a grey bump", "cmds.setAttr('%s.bumpInterp', 1)" % bump)
    bare = []
    for shape in (cmds.ls(type="mesh", noIntermediate=True, long=True) or [])[:500]:
        groups = cmds.listConnections(shape, type="shadingEngine") or []
        if not groups or set(groups) == {"initialShadingGroup"}:
            bare.append(_short(cmds.listRelatives(shape, parent=True, fullPath=True)[0]))
    if bare:
        faults.append({"problem": "%d meshes wear only Maya's default grey material" % len(bare), "meshes": bare[:10], "fix": "Give each a named material."})
    unused = []
    for material in cmds.ls(materials=True) or []:
        if material in ("lambert1", "standardSurface1", "particleCloud1", "openPBR_surface1"):
            continue
        groups = cmds.listConnections(material, type="shadingEngine") or []
        if not any(cmds.sets(g, query=True) for g in groups):
            unused.append(material)
    if unused:
        faults.append({"problem": "%d materials are used by nothing" % len(unused), "materials": unused[:10], "fix": "Delete them when the work is final."})
    return faults, listed


def _fx_faults():
    """Settings that make a simulation wrong before it is even played. Reads only, plays nothing."""
    faults = []
    solvers = cmds.ls(type="nucleus") or []
    cloth, liquid = cmds.ls(type="nCloth") or [], cmds.ls(type="fluidShape") or []
    grains = [p for p in (cmds.ls(type="nParticle") or [])]
    if (solvers or liquid or grains) and cmds.playbackOptions(query=True, playbackSpeed=True) != 0:
        faults.append({"problem": "Maya skips frames while playing, so simulations come out wrong", "fix": "cmds.playbackOptions(playbackSpeed=0) plays every frame."})
    start, unit = cmds.playbackOptions(query=True, minTime=True), cmds.currentUnit(query=True, linear=True)
    for node in solvers:
        if unit == "cm" and cmds.getAttr(node + ".spaceScale") > 0.5 and (cloth or grains):
            faults.append({"node": node, "problem": "space scale is %g in a centimetre scene: everything falls as if it were 100 times bigger" % cmds.getAttr(node + ".spaceScale"),
                           "fix": "cmds.setAttr('%s.spaceScale', 0.01)" % node})
        if cmds.getAttr(node + ".startFrame") > start:
            faults.append({"node": node, "problem": "the solver starts at frame %g, after the timeline starts" % cmds.getAttr(node + ".startFrame"), "fix": "Set startFrame to %g." % start})
        if cloth and cmds.getAttr(node + ".maxCollisionIterations") < cmds.getAttr(node + ".subSteps"):
            faults.append({"node": node, "problem": "fewer collision iterations than substeps", "fix": "Raise maxCollisionIterations to at least the substeps."})
    for node in cloth:
        source = (cmds.listConnections(node + ".inputMesh", shapes=True, source=True, destination=False) or [None])[0]
        faces = cmds.polyEvaluate(source, face=True) if source and cmds.nodeType(source) == "mesh" else 0
        if isinstance(faces, int) and faces > 20000:
            faults.append({"node": node, "problem": "%d faces is very heavy for cloth" % faces, "fix": "Simulate a low version and wrap or smooth the result."})
    for node in liquid:
        size = [cmds.getAttr(node + ".resolution" + a) for a in "WHD"]
        if size[0] * size[1] * size[2] > 3000000:
            faults.append({"node": node, "problem": "%d million voxels can freeze Maya" % round(size[0] * size[1] * size[2] / 1e6), "fix": "Halve the resolution until the timing is right."})
    for node in grains:
        if cmds.attributeQuery("maxCount", node=node, exists=True) and cmds.getAttr(node + ".maxCount") < 0:
            faults.append({"node": node, "problem": "no maximum number of particles", "fix": "Set maxCount before playing."})
    return faults, {"solvers": len(solvers), "cloth": len(cloth), "particles": len(grains), "fluids": len(liquid),
                    "bifrost": len(cmds.ls(type="bifrostGraphShape") or []) if "bifrostGraphShape" in (cmds.allNodeTypes() or []) else 0}


def _check_asset(what="model", nodes=None):
    """Read only. A lead's check of a model, its textures or an effect, with the fix for each fault."""
    began = time.time()
    if what == "model":
        shapes, meshes, found, skipped = _asset_meshes(nodes), [], 0, []
        if not shapes:
            raise ValueError("There is no polygon mesh to check.")
        for shape in shapes:
            if time.time() - began > 20 or len(meshes) >= 60:
                skipped.append("%d of %d meshes: check them in a second call" % (len(shapes) - len(meshes), len(shapes)))
                break
            faults, about = _model_faults(shape)
            found += len(faults)
            meshes.append(dict({"mesh": _short(cmds.listRelatives(shape, parent=True, fullPath=True)[0])}, faults=faults, **about))
        meshes.sort(key=lambda m: -len(m["faults"]))
        reply = {"passed": not found and not skipped, "meshes": meshes[:25], "triangles_total": sum(m["triangles"] for m in meshes), "unit": cmds.currentUnit(query=True, linear=True)}
        if len(meshes) > 25:
            reply["clean_or_not_shown"] = len(meshes) - 25
        if skipped:
            reply["not_checked"] = skipped
    elif what == "textures":
        faults, listed = _texture_faults()
        reply = {"passed": not faults, "faults": faults[:40], "textures": listed[:30], "colour_managed": bool(cmds.colorManagementPrefs(query=True, cmEnabled=True))}
        found = len(faults)
    elif what == "fx":
        faults, about = _fx_faults()
        reply, found = dict({"passed": not faults, "faults": faults[:30]}, **about), len(faults)
    else:
        raise ValueError("what is model, textures or fx.")
    _job["asset"] = _job.get("asset", 0) + 1 if found else 0
    reply["next"] = ("Fix what is wrong for this job, then check again. Not done yet." if found and _job["asset"] < 4 else
                     "Faults are left after four rounds: tell the person exactly which." if found else
                     "The numbers are clean. Now look before you say it is done: maya_view_sheet nodes=[...] views=[front, side]. Size, proportions, silhouette, and whether the material reads as what it is.")
    reply["seconds"] = round(time.time() - began, 1)
    return reply


def _check_scene():
    meshes = cmds.ls(type="mesh", noIntermediate=True) or []
    references = cmds.file(query=True, reference=True) or []
    missing = [path for path in references
               if not os.path.exists(cmds.referenceQuery(path, filename=True, withoutCopyNumber=True))]
    textures = []
    for node in cmds.ls(type="file") or []:
        path = cmds.getAttr(node + ".fileTextureName") or ""
        if path and "<" not in path and not os.path.exists(cmds.workspace(expandName=path)):
            textures.append({"node": node, "path": path})
    return {
        "bridge_version": VERSION,
        "update_available": _latest[0],
        "scene": cmds.file(query=True, sceneName=True),
        "unsaved_changes": cmds.file(query=True, modified=True),
        "time_unit": cmds.currentUnit(query=True, time=True),
        "linear_unit": cmds.currentUnit(query=True, linear=True),
        "up_axis": cmds.upAxis(query=True, axis=True),
        "mesh_count": len(meshes),
        "reference_count": len(references),
        "missing_references": missing,
        "missing_textures": textures[:100],
        "unknown_nodes": (cmds.ls(type="unknown") or [])[:100],
    }


_done = {"count": 0, "name": None, "stamp": None}   # Claude's finished changes
STAMP = "wraplineStamp"


def _stamp_value():
    """The marker written inside Claude's last change. It disappears when that change is undone."""
    try:
        return cmds.getAttr("time1." + STAMP) if cmds.attributeQuery(STAMP, node="time1", exists=True) else None
    except Exception:
        return None


def _stamp_bump():
    """Call inside Claude's undo chunk: leaves a marker that proves the change is still there."""
    if not cmds.attributeQuery(STAMP, node="time1", exists=True):
        cmds.addAttr("time1", longName=STAMP, attributeType="double", hidden=True)
    value = float(time.time_ns() // 1000000)
    cmds.setAttr("time1." + STAMP, value)
    return value


def _mark_done(stamp=None):
    """Remember the marker of Claude's change, so undo can find exactly that change again."""
    now = _stamp_value()
    if now is not None and now != _done.get("seen"):  # no new marker: nothing in the scene was changed
        _done["edits"] = (_done.get("edits") or [])[-60:] + [now]
        _done["count"] = len(_done["edits"])
    _done["seen"] = now


def _work_mark():
    """What a harmless step (moving time, selecting, another tool's unnamed step) must leave as it is: the nodes, the keys,
    and every control value that nothing drives."""
    curves = cmds.ls(type="animCurve") or []
    times = cmds.keyframe(curves, query=True, timeChange=True) or [] if curves else []
    keys = cmds.keyframe(curves, query=True, valueChange=True) or [] if curves else []
    values = []
    for control in _control_paths():
        driven = {p.split(".", 1)[1] for p in (cmds.listConnections(control, source=True, destination=False, plugs=True, connections=True) or [])[::2]}
        for kind in ("translate", "rotate", "scale"):
            if kind not in driven:
                values += [round(v, 4) for v, axis in zip(cmds.getAttr("%s.%s" % (control, kind))[0], "XYZ") if kind + axis not in driven]
    loose = [n for n in cmds.ls(type=["locator", "mesh", "camera"], long=True) or []][:400]
    places = [round(v, 3) for n in (cmds.listRelatives(loose, parent=True, fullPath=True) or [])
              if not cmds.listConnections(n, source=True, destination=False) for v in cmds.getAttr(n + ".translate")[0]]
    return len(cmds.ls() or []), len(keys), round(sum(keys), 3), round(sum(times), 3), values, places


def _redo(times):
    for _ in range(times):
        try:
            cmds.redo()
        except RuntimeError:
            break


def _undo_one():
    """Take back Claude's newest change, found by its marker. Every other step on top of it is replayed once: if it changes
    anything (other than moving time or the selection) it is the person's, so all is put back and nothing is undone."""
    marker, before = _done["edits"][-1], _work_mark()
    for taken in range(60):
        when = cmds.currentTime(query=True)
        try:
            cmds.undo()
        except RuntimeError:
            _redo(taken)
            return False, "Maya's undo list does not reach this change any more."
        if _stamp_value() != marker:
            return True, ""
        theirs = _work_mark() != before
        if not theirs and cmds.currentTime(query=True) == when:
            cmds.file(modified=False)
            cmds.redo()
            theirs = cmds.file(query=True, modified=True)
            cmds.undo()
        if theirs:
            _redo(taken + 1)
            return False, "The next undo is your own action, so nothing was undone."
    _redo(60)
    return False, "Too many other steps were made since."


_kept = {}  # the newest tool run: its marker, the animation before it and how the scene looked right after it


def _curve_record(fn):
    count = fn.numKeys
    kinds = [(fn.inTangentType(i), fn.outTangentType(i)) for i in range(count)]
    hand = {}
    for i, pair in enumerate(kinds):  # tangents shaped by hand
        for side, kind in ((True, pair[0]), (False, pair[1])):
            if kind == fn.kTangentFixed:
                hand[(i, side)] = fn.getTangentXY(i, side) + (fn.tangentsLocked(i),)
    return {"times": [fn.input(i).value for i in range(count)], "values": [fn.value(i) for i in range(count)], "kinds": kinds,
            "hand": hand, "ends": (fn.preInfinityType, fn.postInfinityType), "weighted": fn.isWeighted}


def _same_curve(one, two):
    return (len(one["times"]) == len(two["times"]) and one["kinds"] == two["kinds"]
            and all(abs(a - b) < 1e-6 for a, b in zip(one["times"], two["times"]))
            and all(abs(a - b) < 1e-6 for a, b in zip(one["values"], two["values"]))
            and one["hand"].keys() == two["hand"].keys()
            and all(abs(a - b) < 1e-4 for k, v in one["hand"].items() for a, b in zip(v[:2], two["hand"][k][:2])))


def _curves_now():
    """Animated plug -> (curve, its function set), time based curves only."""
    import maya.api.OpenMayaAnim as oma
    found = {}
    for curve in cmds.ls(type=list(TANGENT_NAMES)) or []:
        out = cmds.listConnections(curve + ".output", plugs=True, source=False, destination=True, skipConversionNodes=False) or []
        if out:
            path = out[0].split(".", 1)
            node = (cmds.ls(path[0], long=True) or [path[0]])[0]
            found["%s.%s" % (node, path[1])] = (curve, oma.MFnAnimCurve(om.MSelectionList().add(curve).getDependNode(0)))
    return found


def _keep_animation():
    """Every key, every control value without keys, and the timeline, so a tool run can really be taken back."""
    curves = _curves_now()
    nodes = set(_control_paths()) | set(cmds.ls(assemblies=True, long=True) or []) | {p.split(".", 1)[0] for p in curves}
    values = {}
    for node in nodes:
        if not cmds.objectType(node, isAType="transform"):
            continue
        for attr in cmds.listAttr(node, keyable=True, scalar=True) or []:
            plug = "%s.%s" % (node, attr)
            try:
                if cmds.getAttr(plug, settable=True) and not cmds.listConnections(plug, source=True, destination=False):
                    values[plug] = cmds.getAttr(plug)
            except Exception:
                pass
    span = {k: cmds.playbackOptions(query=True, **{k: True}) for k in ("minTime", "maxTime", "animationStartTime", "animationEndTime")}
    return {"curves": {plug: _curve_record(fn) for plug, (_, fn) in curves.items()}, "values": values, "span": span,
            "nodes": set(cmds.ls(long=True) or [])}


def _put_back(kept):
    """Bring the animation back to a kept copy. Returns how many channels are still different, 0 when all is as it was."""
    import maya.api.OpenMayaAnim as oma
    unit = om.MTime.uiUnit()
    now = _curves_now()
    extra = [curve for plug, (curve, _) in now.items() if plug not in kept["curves"]]
    if extra:
        cmds.delete(extra)
    for plug, record in kept["curves"].items():
        if not cmds.objExists(plug) or not record["times"]:
            continue
        if plug in now:
            fn = now[plug][1]
            if _same_curve(_curve_record(fn), record):
                continue
        else:
            cmds.setKeyframe(plug, time=record["times"][0])
            curve = (cmds.listConnections(plug, source=True, destination=False, type="animCurve") or [None])[0]
            if curve is None:
                continue
            fn = oma.MFnAnimCurve(om.MSelectionList().add(curve).getDependNode(0))
        for i in reversed(range(fn.numKeys)):
            if fn.numKeys > 1:
                fn.remove(i)
        usual = max(set(record["kinds"]), key=record["kinds"].count)
        fn.addKeys(om.MTimeArray([om.MTime(t, unit) for t in record["times"]]), record["values"], usual[0], usual[1], False)
        wanted = [round(t, 6) for t in record["times"]]
        for i in reversed(range(fn.numKeys)):  # the one key that had to stay while the curve was emptied
            if round(fn.input(i).value, 6) not in wanted:
                fn.remove(i)
        for i, pair in enumerate(record["kinds"]):
            if pair[0] != usual[0]:
                fn.setInTangentType(i, pair[0])
            if pair[1] != usual[1]:
                fn.setOutTangentType(i, pair[1])
        if fn.isWeighted != record["weighted"]:
            fn.setIsWeighted(record["weighted"])
        for i in {i for i, _ in record["hand"]}:
            fn.setTangentsLocked(i, False)  # or setting one side would turn the other
        for (i, side), (x, y, _) in record["hand"].items():
            fn.setTangent(i, x, y, side, convertUnits=False)
        for (i, _), (_, _, locked) in record["hand"].items():
            fn.setTangentsLocked(i, locked)
        fn.setPreInfinityType(record["ends"][0])
        fn.setPostInfinityType(record["ends"][1])
    for plug, value in kept["values"].items():
        try:
            if cmds.objExists(plug) and cmds.getAttr(plug) != value and cmds.getAttr(plug, settable=True):
                cmds.setAttr(plug, value)
        except Exception:
            pass
    cmds.playbackOptions(**kept["span"])
    after = _curves_now()
    wrong = sum(1 for plug, record in kept["curves"].items() if plug not in after or not _same_curve(_curve_record(after[plug][1]), record))
    return wrong + sum(1 for plug in after if plug not in kept["curves"])


def _undo_tool():
    """Take back a Wrapline tool run. Maya's undo does not record all that a tool does, so the kept copy decides."""
    done, why = _undo_one() if _stamp_value() == _kept["marker"] else (False, "Maya's undo list does not reach this run any more.")
    if not done:
        if _work_mark() != _kept["after"]:
            return False, why + " The scene was also changed after the tool ran, so its result was left as it is."
        _done["seen"] = None
    wrong = _put_back(_kept["before"])
    new = sorted(n.split("|")[-1] for n in set(cmds.ls(long=True) or []) - _kept["before"]["nodes"]
                 if cmds.objExists(n) and not cmds.nodeType(n).startswith("animCurve"))
    _kept.clear()
    if wrong:
        return False, "%d channels could not be brought back. Tell the person, and reopen the saved scene if they matter." % wrong
    return True, ("Checked: every key is as it was. New objects were left in the scene: %s." % ", ".join(new[:8])) if new else "Checked: every key is as it was."


def _undo(steps=1, include_user_actions=False):
    undone, checked = [], None
    for _ in range(max(1, min(int(steps), 20))):
        if include_user_actions:
            name = cmds.undoInfo(query=True, undoName=True) or ""
            try:
                cmds.undo()
            except RuntimeError:
                return {"undone": undone, "stopped": "Maya has nothing left to undo."}
            undone.append(name[:80] or "one step")
            continue
        edits = _done.get("edits") or []
        while edits and _stamp_value() != edits[-1] and edits[-1] != _kept.get("marker"):  # the person already undid that one
            edits.pop()
        _done["edits"] = edits
        if not edits:
            _done["count"] = 0
            return {"undone": undone, "stopped": "There is no change of Claude left to undo."}
        tool = bool(_kept) and edits[-1] == _kept.get("marker")
        done, why = _undo_tool() if tool else _undo_one()
        cmds.file(modified=True)
        if not done:
            return {"undone": undone, "stopped": why}
        checked = why if tool else checked
        edits.pop()
        _done["count"], _done["seen"] = len(edits), _stamp_value()
        undone.append("Wrapline tool run" if tool else "Claude change")
    return {"undone": undone, "checked": checked} if checked else {"undone": undone}


PLAN_FILE = os.path.join(os.path.dirname(TOKEN_FILE), ".claude_maya_plans.json")


def _save_progress():
    """Save the scene after a finished step."""
    if not cmds.file(query=True, modified=True):
        return {}
    try:
        return _save()
    except Exception as exc:
        return {"not_saved": str(exc)}


def _plan(do="show", steps=None, step=0, status="done", note=""):
    """A step list for each scene, kept on this computer so long work can resume."""
    try:
        with open(PLAN_FILE, encoding="utf-8") as handle:
            plans = json.load(handle)
    except (OSError, ValueError):
        plans = {}
    scene = cmds.file(query=True, sceneName=True) or "untitled"
    plan = plans.get(scene, [])
    if do == "set":
        if not steps:
            raise ValueError("Give the list of steps.")
        plan = [{"step": i, "task": str(t), "status": "pending", "note": ""}
                for i, t in enumerate(steps, 1)]
    elif do == "update":
        if not 1 <= int(step) <= len(plan):
            raise ValueError("No step %s in this scene's plan." % step)
        plan[int(step) - 1].update(status=status, note=note)
    elif do == "clear":
        plan = []
    elif do != "show":
        raise ValueError("Unknown plan action: %s" % do)
    if do != "show":
        plans.pop(scene, None)
        if plan:
            plans[scene] = plan
        with open(PLAN_FILE + ".tmp", "w", encoding="utf-8") as handle:
            json.dump(plans, handle)
        os.replace(PLAN_FILE + ".tmp", PLAN_FILE)  # never leaves a half-written file
    pending = [p for p in plan if p["status"] == "pending"]
    reply = {"total": len(plan), "left": len(pending), "next": pending[0] if pending else None}
    if do == "update" and status == "done":
        reply.update(_save_progress())
        if plan and all(p["status"] == "done" for p in plan) and not cmds.file(query=True, modified=True):
            _clean_copies(finished=True)
    if do == "show":
        reply["steps"] = plan
    return reply


WORK_FILE = os.path.join(os.path.dirname(TOKEN_FILE), ".claude_maya_working.json")
RECOVERY_EVERY = 300  # seconds between recovery copies of the same scene
CHANGING = ("python", "set_keyframes", "write_animation", "undo", "fix", "tool_run", "animo", "fix_skin")
_recovered = {}  # scene -> (time, file)


def _family(stem):
    """Scene name without the copy tag and the version number: Emote_V11_auto_2026... -> Emote."""
    stem = COPY_TAG.sub("", stem)
    found = VERSION_TAG.match(stem)
    return found["base"] if found else stem


def _copies(folder, stem, kinds):
    """Copies this tool named itself, for every version of the scene; your own files never match."""
    base = _family(stem)
    pattern = re.compile(r"^%s(?:[_.\- ]?[vV]\d+)?_(%s)_\d{8}_\d{6}(_\d+)?\.m[ab]$" % (re.escape(base), kinds))
    if not os.path.isdir(folder):
        return []
    return [os.path.join(folder, name) for name in os.listdir(folder) if pattern.match(name)]


def _delete(paths):
    for path in paths:
        try:
            os.remove(path)
        except OSError:
            pass
        _tidy(os.path.dirname(path))


def _clean_copies(finished=False):
    """The main file holds the work: drop recovery copies, and the pre-work copy once finished."""
    scene = cmds.file(query=True, sceneName=True)
    if not scene or not os.path.isfile(scene) or not os.path.getsize(scene):
        return
    stem = os.path.splitext(os.path.basename(scene))[0]
    old = _copies(_backup_folder(scene), stem, "recovery|auto" if finished else "recovery")
    untitled = _recovered.pop("", None)
    _delete(old + ([untitled[1]] if untitled else []))
    _tidy(_backup_folder(scene))
    _recovered.pop(scene, None)
    if finished:
        _backed_up.discard(scene)


def _watch_saves():
    """Clean up when the scene is saved, by you or by Claude."""
    if getattr(builtins, "_claude_maya_saves", None) is not None:
        return
    try:
        builtins._claude_maya_saves = om.MSceneMessage.addCallback(
            om.MSceneMessage.kAfterSave, lambda *_: _clean_copies())
    except Exception:  # clean-up must never stop the work itself
        traceback.print_exc()


def _unwatch_saves():
    callback = getattr(builtins, "_claude_maya_saves", None)
    if callback is not None:
        om.MMessage.removeCallback(callback)
        builtins._claude_maya_saves = None


def _recovery():
    """Export the scene as it is now, unsaved changes included, without touching the open file."""
    if not cmds.file(query=True, modified=True):
        return None  # the saved file is already up to date
    scene = cmds.file(query=True, sceneName=True)
    when, last = _recovered.get(scene, (0, None))
    if time.time() - when < RECOVERY_EVERY and last and os.path.isfile(last):
        return last
    try:
        folder = (_backup_folder(scene) if scene
                  else os.path.join(os.path.dirname(TOKEN_FILE), "claude_maya_recovery"))
        os.makedirs(folder, exist_ok=True)
        stem = os.path.splitext(os.path.basename(scene))[0] if scene else "untitled"
        binary = scene.lower().endswith(".mb")
        target = os.path.join(folder, "%s_recovery_%s%s" % (stem, time.strftime("%Y%m%d_%H%M%S"),
                                                            ".mb" if binary else ".ma"))
        cmds.file(target, exportAll=True, preserveReferences=True, force=True,
                  type="mayaBinary" if binary else "mayaAscii")
        # the new copy is written, so the older one is no longer needed
        _delete([old for old in _copies(folder, stem, "recovery")
                 if os.path.basename(old) != os.path.basename(target)])
    except Exception:
        traceback.print_exc()
        return None
    _recovered[scene] = (time.time(), target)
    return target


@contextlib.contextmanager
def _journal(action):
    """Leave a note while a change runs. If Maya crashes, the note is still there next time."""
    if action not in CHANGING:
        yield
        return
    _watch_saves()
    note = {"action": action, "scene": cmds.file(query=True, sceneName=True), "recovery": _recovery()}
    with open(WORK_FILE, "w", encoding="utf-8") as handle:
        json.dump(note, handle)
    try:
        yield
    finally:
        if os.path.exists(WORK_FILE):
            os.remove(WORK_FILE)


def _open_folder(folder):
    if sys.platform == "darwin":
        subprocess.Popen(["open", folder])  # Finder
    else:
        webbrowser.open(folder)


def _tell_about_crash():
    """After a crash during Claude's work, show where the copy of that work is."""
    try:
        with open(WORK_FILE, encoding="utf-8") as handle:
            note = json.load(handle)
        os.remove(WORK_FILE)
    except (OSError, ValueError):
        return
    path = note.get("recovery")
    if not path or not os.path.isfile(path):
        path = note.get("scene")
    if not path:
        return
    def continue_work():
        if cmds.file(query=True, modified=True):
            _dialog("Recover your work", "Save or close the scene you have open first, then try again.",
                    [("Close", True, None)])
            return
        cmds.file(path, open=True, force=True)
        target = _promote_backup()
        _dialog("Recover your work", "Your work is back, saved as:\n\n%s"
                % os.path.basename(target or path), [("Close", True, None)])

    _dialog("Recover your work",
            "Maya closed while Claude was working. Your latest work is in:\n\n%s\n\n"
            "Continue opens it and saves it as the next version beside your main file."
            % os.path.basename(path),
            [("Open folder", False, lambda: _open_folder(os.path.dirname(path))),
             ("Continue", True, lambda: _later(continue_work))])


AUTOSAVE_VAR = "claudeAutoSave"
AUTOSAVE_EVERY = 120.0  # seconds between automatic saves of Claude's work


def _autosave_on():
    return True  # always on in the background; there is no menu switch


_activity = [0.0]  # when Claude's last step started or ended
QUIET_BEFORE_SAVE = 5.0  # seconds Maya must have been left alone before an automatic save


def _maya_is_idle():
    """True only when no Claude step or Wrapline tool run is going, the timeline is not playing and Maya was left alone for a few seconds."""
    if _state["running"] or _tool_state.get("state") == "running":
        return False
    try:
        if cmds.play(query=True, state=True):
            return False
    except Exception:
        pass
    return time.time() - _activity[0] >= QUIET_BEFORE_SAVE


def _save_before_batch(action):
    """Before a step that changes the scene, keep the work so far: save it if it has unsaved changes. A failed save never blocks the work."""
    if action in ("undo",) or not _autosave_on():
        return None
    try:
        if cmds.file(query=True, sceneName=True) and cmds.file(query=True, modified=True):
            _safe_save()
            return True
    except Exception:
        traceback.print_exc()
    return False


def _deferred_save():
    """Runs when Maya is idle, after Claude's step has fully finished: never during work."""
    if not _maya_is_idle():
        _later(_deferred_save, 3)
        return
    try:
        if cmds.file(query=True, modified=True) and cmds.file(query=True, sceneName=True):
            _safe_save()
        _drop_backup_if_done()
    except Exception:
        traceback.print_exc()


def _drop_backup_if_done():
    """Work saved, nothing left to do: delete this tool's backup and recovery copies of the scene.
    A scene with an unfinished plan keeps them. The next change makes a fresh backup first."""
    scene = cmds.file(query=True, sceneName=True)
    if not scene or cmds.file(query=True, modified=True) or not (scene in _backed_up or scene in _recovered):
        return
    try:
        with open(PLAN_FILE, encoding="utf-8") as handle:
            if any(p.get("status") == "pending" for p in json.load(handle).get(scene, [])):
                return
    except (OSError, ValueError):
        pass
    _clean_copies(finished=True)


_maya_autosave_checked = [False]
MAYA_AUTOSAVE_SECONDS = 180  # 3 minutes
MAYA_AUTOSAVE_FACTORY = 600  # Maya's own default, 10 minutes


def _ensure_maya_autosave():
    """Once per Maya session, before the first change: Maya's own autosave must be on.
    Off -> turned on. The interval becomes 3 minutes only when it is still Maya's factory 10 minutes
    (a value the person chose is kept). Already on -> nothing is touched."""
    if _maya_autosave_checked[0]:
        return None
    _maya_autosave_checked[0] = True
    try:
        if cmds.autoSave(query=True, enable=True):
            return None
        interval = cmds.autoSave(query=True, interval=True)
        cmds.autoSave(enable=True)
        if int(interval) == MAYA_AUTOSAVE_FACTORY:
            cmds.autoSave(interval=MAYA_AUTOSAVE_SECONDS)
        return "Maya's own autosave was off; it is now on (every %d minutes)." % (int(cmds.autoSave(query=True, interval=True)) // 60)
    except Exception:
        traceback.print_exc()
        return None


def _handle(request):
    action = request.get("action")
    promoted = None
    if action in CHANGING:
        _ensure_maya_autosave()
        try:
            promoted = _promote_backup()
        except Exception as exc:
            raise RuntimeError("Could not save the backup as a new version, so nothing was changed: %s" % exc)
    _activity[0] = time.time()
    if action in CHANGING:
        _save_before_batch(action)
        _activity[0] = time.time()
    try:
        with _journal(action), _listen() as heard:
            reply = _perform(request)
        if heard and action in CHANGING and isinstance(reply, dict):
            reply["maya_says"] = _said(heard)
    finally:
        _activity[0] = time.time()
    if action in CHANGING and action not in ("undo", "tool_run"):  # a tool run is marked done when it finishes
        _mark_done()
    if promoted and isinstance(reply, dict):
        reply["now_working_in"] = promoted
        reply["note"] = "The open file was a backup copy, so it was saved as a new version first."
    if action in CHANGING and action not in ("undo", "tool_run") and _autosave_on() and cmds.file(query=True, sceneName=True):
        _schedule_save()
    return reply


_save_pending = [False]


def _later(job, delay=0.5):
    """Run job on Maya's main thread after a delay. executeDeferred can stay queued, this does not.
    Normally a Qt timer, so no extra thread is made inside Maya."""
    try:
        app = QtWidgets.QApplication.instance()
        if app is not None and QtCore.QThread.currentThread() == app.thread():
            QtCore.QTimer.singleShot(max(1, int(delay * 1000)), job)
            return
    except Exception:
        pass
    timer = threading.Timer(delay, lambda: maya.utils.executeInMainThreadWithResult(job))
    timer.daemon = True
    timer.start()


def _schedule_save():
    """Save soon after the work stops: at once if the last save is old, otherwise when the wait is over."""
    if _save_pending[0]:
        return
    _save_pending[0] = True
    wait = max(0.0, AUTOSAVE_EVERY - (time.time() - _last_save[0]))

    def fire():
        _save_pending[0] = False
        _deferred_save()

    _later(fire, max(wait, QUIET_BEFORE_SAVE))


# ---------------------------------------------------------------- tools and rig detection (read only)
# Wrapline tools that can run without opening a window. Everything else found is listed with how to open it.
WRAPLINE_PACKAGES = (("ajoy_tools", "pro"), ("wrapline", "free"))  # Python package, edition
# Every Wrapline tool, free and Pro, so the AI knows what exists even when it is not installed in this Maya.
# id: (edition, title, category, what it does, how it is used, what it needs)
WRAPLINE_CATALOG = {
    "ik_fk_snap": ("free", "IK / FK Snap", "Animation", "Match arm IK and FK controls with saved rig presets.",
                   "Assign controls, choose the elbow axis and validate. Snap matches the pose; it does not automatically key or change the rig IK/FK switch.",
                   "Five writable arm controls: shoulder, elbow, wrist, IK wrist and pole vector."),
    "multi_swapper": ("free", "Multi Swapper", "Animation", "Moves your animation onto locators and back, keying only the frames you already keyed.", "", ""),
    "layer_prefix": ("free", "Layer Prefix Remover", "Scene Utilities", "Remove or replace a prefix on display and legacy render layers.",
                     "Enter the exact starting prefix and optional replacement. Default, locked and referenced layers are skipped. Render Setup collections are not included.",
                     "Display layers or legacy render layers in the open scene."),
    "udim_preview": ("free", "UDIM Preview", "Scene Utilities", "Generate texture tile previews at your chosen quality.",
                     "Choose quality and generate previews for every UDIM file node in the scene. This regenerates previews; it does not convert textures to UDIM.",
                     "File texture nodes with UV tiling already enabled."),
    "advancedskeleton_mocap_retarget": ("pro", "AdvancedSkeleton Mocap Retarget", "Animation",
                     "Retarget mocap onto AdvancedSkeleton rigs with matched IK and FK, locked feet and clean fingers.",
                     "Select the mocap Hips, choose FK or IK for arms, legs and spine, then click Retarget. Only animation controllers are keyed; joints, constraints and skinning are never changed.",
                     "An AdvancedSkeleton rig and a mocap skeleton with animated Hips in the scene."),
    "advanced_ik_fk_switch": ("pro", "Advanced IK FK Switch", "Animation", "Switch between IK and FK Controls", "", ""),
    "rebake_ik_space": ("pro", "Rebake IK Space", "Animation", "Move an IK control into a new space and keep its animation.",
                     "Select the control(s), choose a mode (follow a new parent, finalize to the real parent, or bake to world) and run. The animation is baked through a locator so the motion stays the same.",
                     "Animated IK controls, ideally with an offset group above each control."),
    "fbx_exporter": ("pro", "FBX Exporter", "Export & Review", "Export rig assets, deformation joints and cameras by shot.",
                     "Choose project path and shot, refresh assets, then select the rigs to export. Output: Shot_###/Fbx. Existing filenames may be overwritten.",
                     "Maya fbxmaya plug-in (loaded on export)."),
    "alembic_exporter": ("pro", "Alembic Exporter", "Export & Review", "Export geometry and cameras with UVs, visibility and face sets.",
                     "Set project and shot, assign asset categories, choose cameras and overwrite policy. Face sets carry assignment names, not full shader networks.",
                     "Maya AbcExport plug-in (loaded on export)."),
    "playblast": ("pro", "Playblast", "Export & Review", "Capture camera previews with resolution presets and audio.",
                     "Choose a shot camera, range, output folder and codec. Camera pan/zoom is restored after capture. Existing output can be overwritten.",
                     "Maya viewport and available codecs. FFmpeg/FFprobe optional for audio verification."),
    "audio_exporter": ("pro", "Audio Exporter", "Export & Review", "Extract WAV audio from video shots and optionally import it into Maya.",
                     "Drag in videos and choose output naming. Produces 48 kHz stereo PCM WAV. Import into Maya sets scene timing to 30 fps. Existing WAV outputs are overwritten.",
                     "FFmpeg required; browse to ffmpeg.exe or set FFMPEG_PATH."),
    "rivet": ("pro", "Rivet", "Rigging", "Attach a locator to a polygon or NURBS surface.",
                     "Run on the selected components. Creates a locator and supporting surface nodes in one Maya undo chunk.",
                     "Select two edges on one mesh, or one NURBS surface point."),
    "drag_drop": ("pro", "Drag & Drop", "Scene Utilities", "Drop files into Maya and choose what happens: import, reference, open, or collect in the Bucket.",
                     "Starts by itself with Maya. Drop .ma .mb .fbx .abc .obj or .usd files into Maya to get the drop panel. This button opens the Bucket and Recent files window. Hold Ctrl (Cmd on a Mac) while dropping to always show the panel.",
                     "Maya 2023 or newer."),
    "hotkey_manager": ("pro", "Hotkey Manager", "Scene Utilities", "Inspect, export, import and apply custom Maya hotkeys.",
                     "Preview imported JSON before applying. This changes active hotkeys. Revert reapplies a snapshot; it is not a full undo of newly introduced commands.",
                     "Maya runtime commands and an editable hotkey set."),
    "revert": ("pro", "Revert to Last Saved", "Scene Utilities", "Reload the last saved scene with a backup of unsaved work.",
                     "Runs a scene operation, not an editor window. Unsaved changes require confirmation. Revert is cancelled if a required safety backup cannot be written.",
                     "A scene that has already been saved to disk."),
}
WRAPLINE_WINDOWS = {  # what is known about a Wrapline tool's window: the button that starts the job and sensible settings
    "advancedskeleton_mocap_retarget": {
        "press": "Retarget",
        "needs": "an AdvancedSkeleton rig and a mocap skeleton with Mixamo-style joint names and animated Hips",
        "recommended": {"Arms": "FK", "Legs": "IK", "Spine": "FK"},
        "select_first": "the mocap Hips joint (the retarget route names it); keys controllers only",
    },
}
OUTSIDE_MODULES = (  # python module name, what to call it
    ("aTools", "aTools"), ("studiolibrary", "Studio Library"), ("animBot", "animBot"), ("mgear", "mGear"),
    ("tweenMachine", "Tween Machine"), ("agora_community", "Agora Community (Motion Trail first choice, read maya_guide topic motion_trail)"), ("Animo_Launcher", "Animo (read maya_guide topic animo)"), ("ngSkinTools2", "ngSkinTools"), ("dwpicker", "DW Picker"),
)
MOCAP_JOINTS = ["Hips", "Spine", "Spine1", "Neck"] + [side + b for side in ("Left", "Right") for b in (
    "Shoulder", "Arm", "ForeArm", "Hand", "UpLeg", "Leg", "Foot", "ToeBase")]


def _has_module(name):
    import importlib.util
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _wrapline_tools():
    """Wrapline (free) and Wrapline Pro, whichever are installed in this Maya: every tool each holds, and the known ones that are not here."""
    import importlib
    import pkgutil
    result = {"installed": False, "product": None, "edition": None, "version": None, "editions": [], "tools": []}
    products = []
    for package_name, edition in WRAPLINE_PACKAGES:
        try:
            base = importlib.import_module(package_name)
            consts = importlib.import_module(package_name + ".constants")
            package = importlib.import_module(package_name + ".tool")
        except Exception:
            continue
        result["installed"] = True
        result["editions"].append(edition)
        products.append(getattr(consts, "PRODUCT_NAME", package_name))
        if result["version"] is None:
            result["version"] = getattr(base, "VERSION", None)
        for mod in pkgutil.iter_modules(package.__path__):
            meta = {}
            try:
                meta = getattr(importlib.import_module("%s.tool.%s.constants" % (package_name, mod.name)), "TOOL_INFO", {}) or {}
            except Exception:
                pass
            known = WRAPLINE_CATALOG.get(mod.name)
            entry = {"id": mod.name, "edition": edition, "title": meta.get("label") or (known[1] if known else mod.name),
                     "category": meta.get("category") or (known[2] if known else None),
                     "does": meta.get("description") or (known[3] if known else None),
                     "usage": meta.get("usage") or (known[4] if known else None),
                     "needs": meta.get("requirements") or (known[5] if known else None),
                     "open_window": "import %s.tool.%s as t; t.launch()" % (package_name, mod.name)}
            entry["use_window"] = dict(WRAPLINE_WINDOWS.get(mod.name, {}), how="maya_tool_window shows its window and settings, then maya_run_tool_window sets them and presses the button")
            result["tools"].append(entry)
    result["product"] = " + ".join(products) or None
    result["edition"] = "pro" if "pro" in result["editions"] else ("free" if result["editions"] else None)
    have = {t["id"] for t in result["tools"]}
    for name in WRAPLINE_WINDOWS:  # the same tool installed as a plain script: it can be opened, but not driven
        if name not in have and _has_module(name):
            result["tools"].append({"id": name, "title": name, "source": "script", "open_window": "import %s as t; t.show()" % name})
            result["installed"] = True
    result["known_not_installed"] = [
        {"id": key, "edition": v[0], "title": v[1], "category": v[2], "does": v[3], "usage": v[4], "needs": v[5]}
        for key, v in WRAPLINE_CATALOG.items() if key not in have]
    return result


def _detect_rigs():
    """What kind of rigs and skeletons are in the scene (names only, nothing is changed)."""
    rigs = []
    prefixes = []
    for node in cmds.ls("*FKIKArm_L", "*:*FKIKArm_L", "*:*:*FKIKArm_L") or []:
        prefix = node.split("|")[-1][:-len("FKIKArm_L")]
        if (not prefix or prefix.endswith(":") or prefix.endswith("pasted__")) and prefix not in prefixes:
            prefixes.append(prefix)
    for prefix in prefixes:
        rigs.append({"type": "AdvancedSkeleton", "prefix": prefix, "evidence": prefix + "FKIKArm_L"})
    for node in cmds.ls(type="HIKCharacterNode") or []:
        rigs.append({"type": "HumanIK", "character": node})
    joints = cmds.ls(type="joint", long=True) or []
    short = lambda n: n.split("|")[-1].split(":")[-1]
    for root in [j for j in joints if short(j) == "Hips"]:
        below = {short(n) for n in (cmds.listRelatives(root, allDescendents=True, type="joint", fullPath=True) or [])}
        below.add("Hips")
        missing = [n for n in MOCAP_JOINTS if n not in below]
        keys = cmds.keyframe(root, query=True, timeChange=True) or []
        rigs.append({"type": "MixamoStyleSkeleton", "root": root, "complete": not missing, "missing": missing[:8],
                     "animated": bool(keys), "frames": [min(keys), max(keys)] if keys else None,
                     "evidence": "joint names Hips, Spine, Spine1, Neck, LeftArm ... (namespace is ignored)"})
    names = {short(j) for j in joints}
    if {"pelvis", "spine_01", "thigh_l"} <= names:
        rigs.append({"type": "UnrealMannequin", "evidence": "pelvis, spine_01, thigh_l"})
    if joints and not rigs:
        tops = sorted({"|".join(j.split("|")[:2]) for j in joints})[:6]
        rigs.append({"type": "other_skeleton", "joint_count": len(joints), "top_joints": [short(t) for t in tops]})
    return rigs


SHELF_JOBS = (  # job, words that show a shelf button is for that job
    ("retarget", ("retarget", "mocap", "motion capture", "hik", "humanik", "transfer anim", "animation transfer")),
    ("ik_fk", ("ik fk", "ikfk", "ik/fk", "fk/ik", "fk ik", "ik-fk", "fk-ik", "match ik", "snap ik", "snap fk")),
    ("bake", ("bake", "rebake")),
)


def _shelf_tools(limit=40):
    """Read only: other tools on the person's shelves that look like they do a known job (retarget, IK/FK, bake).
    Wrapline's own buttons and the Wrapline MCP menu are left out. Nothing is run or changed."""
    found = []
    try:
        if cmds.about(batch=True):
            return found
        from maya import mel
        top = mel.eval("$tmp = $gShelfTopLevel")
        for tab in cmds.shelfTabLayout(top, query=True, childArray=True) or []:
            for button in cmds.shelfLayout(tab, query=True, childArray=True) or []:
                try:
                    if cmds.objectTypeUI(button) != "shelfButton":
                        continue
                    label = cmds.shelfButton(button, query=True, label=True) or ""
                    note = cmds.shelfButton(button, query=True, annotation=True) or ""
                    command = cmds.shelfButton(button, query=True, command=True) or ""
                except Exception:
                    continue
                text = ("%s %s %s" % (label, note, command[:600])).lower()
                if "ajoy_tools" in text or "claude_bridge" in text:
                    continue
                for job, words in SHELF_JOBS:
                    if any(w in text for w in words):
                        name = label.strip() or (note.strip() if len(note.strip()) < 60 and "\n" not in note.strip() else "")
                        if not name:  # an unnamed button: use the module it imports, else say so
                            import re
                            skip = {"importlib", "sys", "os", "maya", "cmds", "re", "json", "math", "time"}
                            modules = []
                            for line in re.findall(r"^\s*(?:from|import)\s+([^\n;#]+)", command, re.M):
                                for part in re.split(r"[,\s]+", line.split(" import ")[0] if " import " in line else line):
                                    part = part.strip()
                                    if part and part not in ("as",) and part.split(".")[0] not in skip and re.match(r"^[A-Za-z_][\w.]*$", part):
                                        modules.append(part)
                            name = modules[0] if modules else "unnamed shelf button"
                        if any(f["name"] == name and f["command"] == command[:240] for f in found):
                            break
                        found.append({"job": job, "name": name[:60], "shelf": tab, "command": command[:240],
                                      "language": cmds.shelfButton(button, query=True, sourceType=True) or ""})
                        break
                if len(found) >= limit:
                    return found
    except Exception:
        pass
    return found


def _hotkeys(contains="", custom_only=True, limit=40):
    """Read-only: the named commands that have a key in this Maya's current hotkey set. Never presses or changes a key."""
    word = str(contains or "").lower()
    rows, total = [], 0
    try:
        count = cmds.assignCommand(query=True, numElements=True)
    except Exception:
        count = 0
    for index in range(1, count + 1):
        try:
            keys = cmds.assignCommand(index, query=True, keyArray=True) or []
            if not keys:
                continue
            name = cmds.assignCommand(index, query=True, name=True) or ""
            command = (cmds.assignCommand(index, query=True, command=True) or "").strip()
            base = name[:-11] if name.endswith("NameCommand") else name
            custom, note, group, body = False, "", "", ""
            try:
                if cmds.runTimeCommand(base, exists=True):
                    custom = not cmds.runTimeCommand(base, query=True, default=True)
                    note = cmds.runTimeCommand(base, query=True, annotation=True) or ""
                    group = cmds.runTimeCommand(base, query=True, category=True) or ""
                    body = (cmds.runTimeCommand(base, query=True, command=True) or "").strip()
            except Exception:
                pass
            if custom_only and not custom:
                continue
            if word and word not in (name + " " + note + " " + command + " " + group + " " + body).lower():
                continue
            total += 1
            if len(rows) < max(1, min(int(limit), 100)):
                rows.append({"name": name, "key": str(keys[0]), "run": command[:160], "does": body[:200], "note": note[:60], "group": group, "custom": custom})
        except Exception:
            continue
    return {"hotkey_set": cmds.hotkeySet(query=True, current=True), "found": total, "shown": len(rows), "hotkeys": rows,
            "how_to_use": "Do not press keys. Run the command text in 'run' with maya.mel.eval inside maya_execute_python, only when its name or note clearly matches the job. An uppercase letter means Shift is held. Never run a command that closes, deletes or replaces the scene."}


# ---------------------------------------------------------------- Animo (third-party): run a few tested tools from the person's own install
ANIMO_TOOLS = {  # id: (script inside the Animo_Data scripts folder, what it does)
    "step_tangents": ("Animo_Keys_Tangent/step_tangent_all.py", "Set step tangents on all keys of the selected controls"),
    "linear_tangents": ("Animo_Keys_Tangent/linear_tangent_all.py", "Set linear tangents on all keys of the selected controls"),
    "auto_tangents": ("Animo_Keys_Tangent/auto_tangent_all.py", "Set auto (spline) tangents on all keys of the selected controls"),
    "reset_pose": ("Animo_Reset/reset_pose.py", "Reset the selected controls to their default values"),
}


def _animo_root():
    for folder in sys.path:
        try:
            if os.path.isdir(os.path.join(folder, "Animo_Keys_Tangent")):
                return folder
            if os.path.isdir(os.path.join(folder, "Animo_Data", "Animo_Keys_Tangent")):
                return os.path.join(folder, "Animo_Data")
        except Exception:
            continue
    guess = os.path.join(cmds.internalVar(userScriptDir=True), "Animo_Data")
    return guess if os.path.isdir(os.path.join(guess, "Animo_Keys_Tangent")) else None


def _animo(do="list", tool=None):
    """List or run the Animo tools that were tested through the MCP. Runs only the person's own installed copy,
    on the selected controls, as one undo step; any window it opens is closed again."""
    import runpy
    root = _animo_root()
    if do == "list":
        return {"installed": bool(root),
                "tools": [{"id": k, "does": v[1]} for k, v in ANIMO_TOOLS.items()] if root else [],
                "note": "Only these Animo tools are run by the MCP. Every other Animo job: read maya_guide topic animo."}
    if not root:
        raise ValueError("Animo is not installed in this Maya, so nothing was run.")
    if tool not in ANIMO_TOOLS:
        raise ValueError("Unknown Animo tool %r. Choose one of: %s" % (tool, ", ".join(ANIMO_TOOLS)))
    chosen = cmds.ls(selection=True, long=True) or []
    if not chosen:
        raise ValueError("Nothing was run: select the controls to work on first. Animo acts on the selection.")
    path = os.path.join(root, *ANIMO_TOOLS[tool][0].split("/"))
    before = set(_windows_now())
    chunk = "Claude Animo %d" % time.time_ns()
    cmds.undoInfo(openChunk=True, chunkName=chunk)
    marker = _stamp_bump()
    touched = set()
    try:
        with _watch_rig() as touched:
            runpy.run_path(path)
    except SystemExit:
        pass
    finally:
        cmds.undoInfo(closeChunk=True)
        _close_new_windows(before)
    if touched:
        undone = _undo_run(marker)
        raise ValueError("%s Touched: %s. %s" % (LOCKED, ", ".join(sorted(n.split("|")[-1] for n in touched)[:8]),
                                                 "The Animo run was undone." if undone else "Check these nodes or use the backup."))
    return {"ran": tool, "does": ANIMO_TOOLS[tool][1], "on": [n.split("|")[-1] for n in chosen][:12],
            "note": "Ran Animo from this computer's own install. maya_undo reverts it."}


def _detect_tools():
    """Read only: Wrapline tools, outside tools, the rigs in the scene and the best retarget route."""
    wrapline = _wrapline_tools()
    outside = [label for module, label in OUTSIDE_MODULES if _has_module(module)]
    try:
        hik_loaded = bool(cmds.pluginInfo("mayaHIK", query=True, loaded=True))
    except Exception:
        hik_loaded = False
    rigs = _detect_rigs()
    shelf = _shelf_tools()
    shelf_retarget = [t for t in shelf if t["job"] == "retarget"]
    has_tool = any(t["id"] == "advancedskeleton_mocap_retarget" and t.get("source") != "script" for t in wrapline["tools"])
    as_rigs = [r for r in rigs if r["type"] == "AdvancedSkeleton"]
    mocap = [r for r in rigs if r["type"] == "MixamoStyleSkeleton" and r.get("complete")]
    hik = [r for r in rigs if r["type"] == "HumanIK"]
    chosen, choice = None, None
    if len(mocap) == 1:
        chosen = mocap[0]
    elif len(mocap) > 1:
        picked = set()
        for node in cmds.ls(selection=True, long=True) or []:
            for m in mocap:
                parent = m["root"].rsplit("|", 1)[0]  # the group holding this skeleton ("" at the top level)
                if node == m["root"] or node.startswith(m["root"] + "|") or (parent and (node == parent or node.startswith(parent + "|"))):
                    picked.add(m["root"])
        if len(picked) == 1:
            chosen = next(m for m in mocap if m["root"] in picked)
        else:
            choice = "Several mocap skeletons are in the scene (%s) and none is selected: ask the person which one, or have them select its Hips joint." % ", ".join(m["root"] for m in mocap)
    if as_rigs and mocap and has_tool:
        route = {"use": "wrapline_advancedskeleton_retarget",
                 "why": "an AdvancedSkeleton rig and a complete Mixamo-style mocap skeleton are in the scene and the Wrapline tool is installed"}
        if chosen:
            route["select_before_running"] = chosen["root"]
            route["frame_range"] = chosen.get("frames")
            route["method"] = ("maya_tool_window (tool advancedskeleton_mocap_retarget) to read the window and its settings, ask the person "
                               "for the settings, then maya_run_tool_window with select = the Hips above. The tool runs from its own window "
                               "like a person pressing Retarget; it cannot run inside maya_execute_python (the crash guard stops it).")
        if choice:
            route["ask_first"] = choice
        if len(as_rigs) > 1:
            route["note"] = "More than one AdvancedSkeleton prefix was found (a pasted__ copy is usually a leftover); confirm which character is the target."
    elif shelf_retarget and len(hik) < 2 and (as_rigs or mocap):
        route = {"use": "shelf_tool", "tools": shelf_retarget[:5],
                 "why": "no Wrapline retarget tool is installed, but these retarget tools are on the person's shelves",
                 "then": "run one only if its command is plain Python or MEL you can read and it keys controllers only; try a short frame range first; "
                         "if it cannot be run safely, fails or is stopped, use constraint_bake (maya_guide topic retarget) and say so"}
    elif as_rigs and mocap:
        route = {"use": "constraint_bake", "why": "AdvancedSkeleton rig and mocap found, but the Wrapline retarget tool is not installed; use the controller constraint-and-bake method (maya_guide topic retarget)"}
    elif len(hik) >= 2:
        route = {"use": "humanik", "why": "two HumanIK characters are defined in the scene"}
    else:
        route = {"use": "constraint_bake", "why": "the rig is not an AdvancedSkeleton rig with a Mixamo-style mocap skeleton; use the rig-independent method (maya_guide topic retarget)"}
    return {"wrapline": wrapline, "outside_tools": outside, "humanik_plugin_loaded": hik_loaded,
            "rigs": rigs, "shelf_tools": shelf, "retarget_route": route,
            "note": "Names only were read. Nothing in the scene was changed."}


# ---------------------------------------------------------------- Wrapline tool windows: read the window, set it, press its button
try:
    from PySide2 import QtWidgets, QtCore
except Exception:
    try:
        from PySide6 import QtWidgets, QtCore
    except Exception:
        QtWidgets = QtCore = None

def _windows_now():
    """Visible top-level windows (tool windows, dialogs), keyed by (class, object name, title). Maya's main window,
    pop-up menus and tool tips are left out."""
    found = {}
    if QtWidgets is None:
        return found
    for w in QtWidgets.QApplication.topLevelWidgets():
        try:
            if not w.isVisible() or w.objectName() == "MayaWindow":
                continue
            if w.windowType() in (QtCore.Qt.Popup, QtCore.Qt.ToolTip, QtCore.Qt.SplashScreen):
                continue
            found[(type(w).__name__, w.objectName(), w.windowTitle())] = w
        except Exception:
            continue
    return found


_opened_by_script = {}  # windows a script or tool opened that nobody has closed yet: key -> title


def _close_keys(keys):
    now, closed = _windows_now(), []
    for key in keys:
        w = now.get(key)
        if w is None:
            continue
        try:
            w.close()
            if w.isVisible():
                w.hide()
            closed.append(key[2] or key[1] or key[0])
        except Exception:
            pass
        _opened_by_script.pop(key, None)
    if QtWidgets is not None:
        QtWidgets.QApplication.processEvents()
    return closed


def _close_new_windows(before):
    """Close every window that appeared since `before` (a set of keys from _windows_now)."""
    return _close_keys([k for k in _windows_now() if k not in before])


def _note_new_windows(before):
    """Remember the windows a script opened and return their titles, so they can be closed when the job is done."""
    names = []
    for key in _windows_now():
        if key not in before:
            _opened_by_script[key] = key[2] or key[1] or key[0]
            names.append(key[2] or key[1] or key[0])
    return names


def _close_windows(titles=None, remove_trail_helpers=False):
    """Close windows that the MCP opened (or the named ones) and optionally remove Agora's helper group."""
    wanted = [str(t).strip().lower() for t in (titles or []) if str(t).strip()]
    keys = []
    for key in _windows_now():
        names = [key[1].lower(), key[2].lower()]
        if (wanted and any(n and n in wanted for n in names)) or (not wanted and key in _opened_by_script):
            keys.append(key)
    closed = _close_keys(keys)
    removed = []
    if remove_trail_helpers and cmds.objExists("AGORA_COMMUNITY"):
        cmds.delete("AGORA_COMMUNITY")
        removed.append("AGORA_COMMUNITY")
    return {"closed": closed, "removed_nodes": removed,
            "still_open": [k[2] or k[1] or k[0] for k in _windows_now() if k in _opened_by_script]}


_tool_state = {"state": "idle"}  # idle, running, done, failed
# Wrapline tools that are actions, not editor windows: opening them shows a confirm pop-up (or runs at once).
# The value is the pop-up button the MCP presses after the person said yes in chat.
WRAPLINE_ACTIONS = {"revert": "Revert", "rivet": None}


def _press_popup(label, tries=40):
    """Find the confirm pop-up the tool just opened and press its button (never Cancel or close). Runs on Qt's timer so it works while the pop-up waits."""
    state = {"n": 0}

    def look():
        state["n"] += 1
        try:
            for w in QtWidgets.QApplication.topLevelWidgets():
                if w.isVisible() and w.isModal():
                    for b in w.findChildren(QtWidgets.QAbstractButton):
                        if b.isEnabled() and b.text().strip().lower() == label.lower():
                            b.click()
                            return
        except Exception:
            pass
        if state["n"] < tries:
            QtCore.QTimer.singleShot(250, look)

    QtCore.QTimer.singleShot(250, look)


ASK_BEFORE_PRESS = ("revert", "delete", "remove", "uninstall", "reset", "clear", "replace", "overwrite")


def _squash(text):
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def _wrapline_tool(tool_id):
    found = [t for t in _wrapline_tools()["tools"] if t["id"] == tool_id and t.get("source") != "script"]
    if not found:
        names = ", ".join(t["id"] for t in _wrapline_tools()["tools"] if t.get("source") != "script")
        raise ValueError("%s is not a Wrapline tool installed in this Maya. Installed: %s" % (tool_id, names or "none"))
    return found[0]


def _open_tool_window(tool_id):
    """Open the tool's own window (the same as its menu item) and return it."""
    import importlib
    if QtWidgets is None:
        raise RuntimeError("This Maya has no Qt for Python, so tool windows cannot be read.")
    entry = _wrapline_tool(tool_id)
    package = entry["open_window"].split()[1].split(".tool.")[0]
    before = {(type(w).__name__, w.objectName()) for w in QtWidgets.QApplication.topLevelWidgets() if w.isVisible()}
    importlib.import_module("%s.tool.%s" % (package, tool_id)).launch()
    QtWidgets.QApplication.processEvents()
    shown = [w for w in QtWidgets.QApplication.topLevelWidgets() if w.isVisible()]
    for w in shown:
        if _squash(w.objectName()) == _squash(tool_id):
            return w
    fresh = [w for w in shown if (type(w).__name__, w.objectName()) not in before]
    if fresh:
        return fresh[0]
    raise RuntimeError("The window of %s did not open (it may be an action without a window)." % tool_id)


def _in_segment(widget):
    parent = widget.parent()
    while parent is not None:
        if "segment" in type(parent).__name__.lower():
            return True
        parent = parent.parent()
    return False


def _scan_window(win):
    """Every setting and button in a tool window: choices, switches, lists, numbers, text and buttons."""
    everything = win.findChildren(QtWidgets.QWidget)
    labels = [w for w in everything if isinstance(w, QtWidgets.QLabel) and w.text().strip() and w.isVisible()]

    def top(w):
        return w.mapTo(win, QtCore.QPoint(0, 0))

    def label_of(w):
        best, gap = None, 1e9
        for lab in labels:
            if abs((top(lab).y() + lab.height() / 2.0) - (top(w).y() + w.height() / 2.0)) <= 22 and top(lab).x() < top(w).x():
                if top(w).x() - top(lab).x() < gap:
                    best, gap = lab.text().strip(), top(w).x() - top(lab).x()
        if best is None:  # no label on the same row: use the one just above the field
            below = 1e9
            for lab in labels:
                lab_bottom = top(lab).y() + lab.height()
                if 0 <= top(w).y() - lab_bottom <= 26 and top(lab).x() <= top(w).x() + w.width() and top(lab).x() + lab.width() >= top(w).x():
                    if top(w).y() - lab_bottom < below:
                        best, below = lab.text().strip(), top(w).y() - lab_bottom
        if best is None:  # the field's own hint text or tool tip
            best = (getattr(w, "placeholderText", lambda: "")() or w.toolTip() or "").strip() or None
        return best

    found = []
    for w in everything:
        if not w.isVisible() or not w.isEnabled():
            continue
        name = type(w).__name__
        if "segment" in name.lower():
            buttons = [b for b in w.findChildren(QtWidgets.QAbstractButton) if b.text().strip()]
            found.append({"kind": "choice", "label": label_of(w) or w.objectName() or "choice", "options": [b.text().strip() for b in buttons],
                          "current": next((b.text().strip() for b in buttons if b.isChecked()), None), "_w": buttons, "_y": top(w).y(), "_x": top(w).x()})
        elif _in_segment(w):
            continue
        elif isinstance(w, QtWidgets.QComboBox):
            found.append({"kind": "list", "label": label_of(w) or w.objectName() or "list", "options": [w.itemText(i) for i in range(w.count())],
                          "current": w.currentText(), "_w": w, "_y": top(w).y(), "_x": top(w).x()})
        elif isinstance(w, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
            found.append({"kind": "number", "label": label_of(w) or w.objectName() or "number", "current": w.value(),
                          "min": w.minimum(), "max": w.maximum(), "_w": w, "_y": top(w).y(), "_x": top(w).x()})
        elif isinstance(w, QtWidgets.QLineEdit):
            found.append({"kind": "text", "label": label_of(w) or w.objectName() or "text", "current": w.text(), "_w": w, "_y": top(w).y(), "_x": top(w).x()})
        elif isinstance(w, QtWidgets.QAbstractButton):
            text = w.text().strip()
            if not text or text in ("\u2715", "\u00d7", "x", "X"):
                continue
            if w.isCheckable():
                found.append({"kind": "switch", "label": text, "current": bool(w.isChecked()), "_w": w, "_y": top(w).y(), "_x": top(w).x()})
            else:
                found.append({"kind": "button", "label": text, "_w": w, "_y": top(w).y(), "_x": top(w).x()})
    found.sort(key=lambda c: (c["_y"], c["_x"]))
    seen = {}
    for c in found:
        if c["kind"] in ("choice", "list", "number", "text"):
            generic = bool(re.match(r"^(text|choice|list|number|textfield\d*|lineedit\d*|segmentedcontrol\d*|combobox\d*|spinbox\d*)$", _squash(c["label"]) or ""))
            if generic:
                c["unclear"] = True
            key = c["label"].strip().lower()
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 1:  # two fields with one name: make each one reachable by its own name
                c["label"] = "%s (%d)" % (c["label"], seen[key])
                c["unclear"] = True
    hint = next((lab.text().strip() for lab in labels if lab.objectName().lower() == "hint"), None)
    return found, hint


def _public(controls):
    return [{k: v for k, v in c.items() if not k.startswith("_")} for c in controls]


def _tool_window(tool):
    """Open a Wrapline tool's window and describe it, so the person can be asked for the settings. Nothing is run."""
    entry = _wrapline_tool(tool)
    before = set(_windows_now())
    win = _open_tool_window(tool)
    try:
        controls, hint = _scan_window(win)
    finally:
        _close_new_windows(before)  # read it, then close it: no windows are left on the person's screen
    spec = WRAPLINE_WINDOWS.get(tool, {})
    recommended = dict(spec.get("recommended", {}))
    settings = [c for c in controls if c["kind"] in ("choice", "list", "number", "text")]
    switches = [c for c in controls if c["kind"] == "switch"]
    buttons = [c["label"] for c in controls if c["kind"] == "button"]
    questions = []
    for c in settings:
        question = {"setting": c["label"], "current": c["current"]}
        if c.get("options"):
            question["options"] = c["options"]
        if c.get("unclear"):
            question["name_unclear"] = True
        if c["label"] in recommended:
            question["recommended"] = recommended[c["label"]]
        questions.append(question)
    return {
        "tool": tool, "title": entry["title"], "what_it_does": entry.get("does"), "how_it_is_used": entry.get("usage"), "needs": entry.get("needs"),
        "window_hint": hint, "press_to_start": spec.get("press") or (buttons[0] if len(buttons) == 1 else None), "buttons": buttons,
        "settings_to_ask": questions,
        "unclear_settings": ([q["setting"] for q in questions if q.get("name_unclear")] or None),
        "switches": [{"setting": c["label"], "on": c["current"]} for c in switches],
        "select_first": spec.get("select_first"),
        "ask_the_person": ("Ask for the settings_to_ask in one go before running, unless the person already named them: one question per setting, "
                           "its options as the choices, the recommended one first and marked. In Claude use a multiple-choice question; in ChatGPT "
                           "or anywhere else write one short message with numbered options and wait. Mention the switches in a single line "
                           "(their current state) and change one only if the person wants. Then call maya_run_tool_window."),
        "note": "The window was read and closed again. Nothing was run and nothing in the scene was changed. "
                "If unclear_settings is listed, the window gives no readable name for those fields: do not guess what they do; "
                "tell the person the current value and ask what they want, or leave them unchanged.",
    }


def _set_control(control, value):
    kind, w = control["kind"], control["_w"]
    want = str(value).strip()
    if kind == "choice":
        for button in w:
            if button.text().strip().lower() == want.lower():
                if not button.isChecked():
                    button.click()
                return button.isChecked()
        return False
    if kind == "list":
        index = w.findText(want, QtCore.Qt.MatchFixedString)
        if index < 0:
            return False
        w.setCurrentIndex(index)
        return True
    if kind == "number":
        w.setValue(float(value))
        return True
    if kind == "text":
        w.setText(want)
        return True
    if kind == "switch":
        on = want.lower() in ("1", "true", "on", "yes")
        if bool(w.isChecked()) != on:
            w.click()
        return bool(w.isChecked()) == on
    return False


def _run_tool_window(tool, options=None, press=None, select=None, confirmed=False):
    """Set a Wrapline tool's window like a person would and press its button. The tool's own code then runs, the same as a click."""
    if _tool_state.get("state") == "running":
        raise RuntimeError("A Wrapline tool is already running (%s). Wait for it to finish; maya_status shows it." % _tool_state.get("tool"))
    entry = _wrapline_tool(tool)
    if tool in WRAPLINE_ACTIONS:
        if any(word in tool.lower() for word in ASK_BEFORE_PRESS) and not confirmed:
            raise ValueError("Nothing was run. %s can lose or replace work. Ask the person first, then call again with confirmed=true." % tool)
        popup = press or WRAPLINE_ACTIONS[tool]
        package = entry["open_window"].split()[1].split(".tool.")[0]
        backup = _auto_backup()
        started = time.time()
        _tool_state.clear()
        _tool_state.update(state="running", tool=tool, button=popup or "run", started=started)

        def action_job():
            error, heard = None, []
            try:
                import importlib
                if popup:
                    _press_popup(popup)
                with _listen() as heard:
                    importlib.import_module("%s.tool.%s" % (package, tool)).launch()
                    QtWidgets.QApplication.processEvents()
            except BaseException as exc:
                error = "%s: %s" % (type(exc).__name__, exc)
            _tool_state.update(state="failed" if error else "done", error=error, finished=time.time(), maya_says=_said(heard),
                           seconds=round(time.time() - started, 1))

        _later(action_job, 0.5)
        return {"started": True, "tool": tool, "pressing": popup or "run", "auto_backup": backup,
                "next": "This tool is an action: it opens a confirm pop-up and the MCP presses %s itself. Call maya_status once; tool_run.state goes to done." % (popup or "its button")}
    pre_windows = set(_windows_now())
    win = _open_tool_window(tool)
    if select:
        missing = [n for n in select if not cmds.objExists(n)]
        if missing:
            raise ValueError("Cannot select, these do not exist: %s" % ", ".join(missing))
        cmds.select(select, replace=True)
        QtWidgets.QApplication.processEvents()
    try:
        controls, _ = _scan_window(win)
    except Exception:
        _close_new_windows(pre_windows)
        raise
    problems, applied = [], {}
    for label, value in (options or {}).items():
        match = [c for c in controls if c["kind"] != "button" and _squash(c["label"]) == _squash(label)]
        if not match:
            problems.append("no setting called %s" % label)
        elif _set_control(match[0], value):
            applied[label] = value
        else:
            problems.append("%s cannot be set to %s (options: %s)" % (label, value, ", ".join(match[0].get("options", [])) or "-"))
    if problems:
        _close_new_windows(pre_windows)
        raise ValueError("Nothing was run. " + "; ".join(problems))
    controls, _ = _scan_window(win)
    wanted = press or WRAPLINE_WINDOWS.get(tool, {}).get("press")
    buttons = [c for c in controls if c["kind"] == "button"]
    if not wanted and len(buttons) == 1:
        wanted = buttons[0]["label"]
    target = next((c for c in buttons if wanted and _squash(c["label"]) == _squash(wanted)), None)
    if target is None:
        _close_new_windows(pre_windows)
        raise ValueError("Nothing was run. Say which button to press (press=...). Buttons: %s" % ", ".join(c["label"] for c in buttons))
    if any(word in target["label"].lower() for word in ASK_BEFORE_PRESS) and not confirmed:
        _close_new_windows(pre_windows)
        raise ValueError("Nothing was run. %s can lose or replace work. Ask the person first, then call again with confirmed=true." % target["label"])
    backup = _auto_backup()
    shown = {c["label"]: c.get("current") for c in controls if c["kind"] in ("choice", "list", "number", "text", "switch")}
    started = time.time()
    _tool_state.clear()
    _tool_state.update(state="running", tool=tool, button=target["label"], started=started)

    def job():
        error, heard = None, []
        before_windows, copy = pre_windows, None
        try:
            _kept.clear()
            copy = _keep_animation()
            with _journal("python"), _listen() as heard:
                _stamp_bump()
                cmds.undoInfo(openChunk=True, chunkName="Claude tool window")
                try:
                    # selecting can make a tool rebuild its window: select first, let it settle, then open and read the window
                    if select:
                        cmds.select(select, replace=True)
                        for _ in range(15):
                            QtWidgets.QApplication.processEvents()
                            time.sleep(0.1)
                        chosen = [n.split("|")[-1] for n in (cmds.ls(selection=True, long=True) or [])]
                        wanted = [n.split("|")[-1] for n in select]
                        if chosen != wanted:
                            raise RuntimeError("The selection changed before the press: %s" % chosen)
                    fresh = _open_tool_window(tool)
                    QtWidgets.QApplication.processEvents()
                    again, _ = _scan_window(fresh)
                    for label, value in (options or {}).items():
                        hit = [c for c in again if c["kind"] != "button" and _squash(c["label"]) == _squash(label)]
                        if hit and not _set_control(hit[0], value):
                            raise ValueError("%s could not be set to %s" % (label, value))
                    again, _ = _scan_window(fresh)
                    hit = [c for c in again if c["kind"] == "button" and _squash(c["label"]) == _squash(target["label"])]
                    if not hit:
                        raise RuntimeError("The %s button was not found again." % target["label"])
                    hit[0]["_w"].click()
                    QtWidgets.QApplication.processEvents()
                finally:
                    cmds.undoInfo(closeChunk=True)
        except BaseException as exc:
            error = "%s: %s" % (type(exc).__name__, exc)
        try:
            if copy is not None and _work_mark() is not None:  # also after a failed run, which may have changed half
                if _stamp_value() is None or _stamp_value() == _done.get("seen"):
                    _stamp_bump()
                _mark_done()
                _kept.update(marker=(_done.get("edits") or [None])[-1], before=copy, after=_work_mark())
        except Exception:
            traceback.print_exc()
        try:
            _close_new_windows(before_windows)  # the job is over: close what it opened
        except Exception:
            pass
        _tool_state.update(state="failed" if error else "done", error=error, finished=time.time(), maya_says=_said(heard),
                           seconds=round(time.time() - started, 1))
        _activity[0] = time.time()
        try:
            if _autosave_on() and cmds.file(query=True, sceneName=True):
                _schedule_save()
        except Exception:
            pass

    _later(job, 0.5)  # runs after this command has finished, like a person clicking: the crash guard does not cover it
    return {"started": True, "tool": tool, "pressing": target["label"], "settings_now": shown, "auto_backup": backup,
            "next": ("The tool is running inside Maya and Maya may look frozen until it finishes. Call maya_status once in a while (it answers while Maya is busy): "
                     "tool_run.state goes from running to done. Then check the result with maya_check_animation and maya_get_animation. "
                     "Maya's crash guard does not cover this run, and the safety lock does not watch it; the tool is Wrapline's own. maya_undo reverts it.")}


# ---------------------------------------------------------------- Studio Library: save poses and animations by name
def _studio_src():
    """The src folder of the person's Studio Library, read from their shelf button (nothing is run)."""
    import re
    for button in (cmds.lsUI(type="shelfButton") or []):
        try:
            command = cmds.shelfButton(button, query=True, command=True) or ""
        except Exception:
            continue
        for found in re.findall(r"[A-Za-z]:[\\/][^'\"\n]*?studiolibrary[^'\"\n]*?[\\/]src", command, flags=re.I):
            if os.path.isdir(found):
                return found
    return None


def _studio_root(library=None):
    if library:
        return library
    import json
    settings = os.path.join(os.path.expanduser("~"), "AppData", "Roaming", "StudioLibrary", "LibraryWidget.json")
    try:
        text = json.dumps(json.load(open(settings, encoding="utf-8")))
    except Exception:
        return None
    import re
    paths = sorted(set(p.replace("\\\\", "/") for p in re.findall(r'[A-Za-z]:[\\/][^"]{3,200}', text)), key=len)
    return paths[0] if paths else None


def _studio_info(library=None):
    """Read only: where the person's Studio Library is and what it holds."""
    src, root = _studio_src(), _studio_root(library)
    info = {"installed": bool(src), "src": src, "library": root, "folders": [], "items": []}
    if root and os.path.isdir(root):
        for dirpath, dirnames, _ in os.walk(root):
            rel = os.path.relpath(dirpath, root).replace("\\", "/")
            depth = 0 if rel == "." else rel.count("/") + 1
            keep = []
            for d in sorted(dirnames):
                if d.endswith((".pose", ".anim", ".mirror", ".set")):
                    info["items"].append((rel + "/" + d if rel != "." else d)[:120])
                else:
                    keep.append(d)
                    info["folders"].append((rel + "/" + d if rel != "." else d)[:120])
            dirnames[:] = keep if depth < 3 else []
        info["folders"], info["items"] = info["folders"][:60], info["items"][:80]
    info["how"] = ("Ask the person: pose or animation, the name, the folder in the library (one of folders, or a new one), the controllers (default: the selection) "
                   "and, for an animation, the frame range. Then call maya_studio_library_save. An existing name is never overwritten without overwrite=true after a yes.")
    return info


def _studio_thumbnail(kind, start=None, end=None, size=250, max_images=48):
    """Take the preview picture(s) for a Studio Library item from the viewport with the controllers hidden.
    Pose: one picture of the current frame. Animation: a picture sequence of the frame range.
    Only the viewport display is changed for a moment and put back; the scene, selection and current frame stay as they were."""
    import shutil, tempfile, math
    panel = cmds.getPanel(withFocus=True)
    if not panel or cmds.getPanel(typeOf=panel) != "modelPanel":
        shown = [p for p in (cmds.getPanel(type="modelPanel") or []) if cmds.modelEditor(p, query=True, activeView=True)]
        panel = shown[0] if shown else None
    if not panel:
        raise RuntimeError("no 3D viewport is open")
    flags = ("nurbsCurves", "joints", "ikHandles", "locators", "handles", "manipulators", "selectionHiliteDisplay", "grid", "cameras", "lights", "deformers", "dynamics", "hairSystems", "follicles")
    before = {}
    for flag in flags:
        try:
            before[flag] = cmds.modelEditor(panel, query=True, **{flag: True})
        except Exception:
            pass
    time0 = cmds.currentTime(query=True)
    folder = tempfile.mkdtemp(prefix="wrapline_thumb_")
    try:
        for flag in before:
            try:
                cmds.modelEditor(panel, edit=True, **{flag: False})
            except Exception:
                pass
        if kind == "animation":
            lo, hi = int(round(start)), int(round(end))
            step = max(1, int(math.ceil((hi - lo + 1) / float(max_images))))
            frames = list(range(lo, hi + 1, step))
        else:
            frames = [int(round(time0))]
        cmds.playblast(frame=frames, format="image", compression="jpg", quality=90, widthHeight=[size, size], percent=100,
                       showOrnaments=False, viewer=False, forceOverwrite=True, filename=os.path.join(folder, "shot").replace("\\", "/"))
        shots = sorted(f for f in os.listdir(folder) if f.lower().endswith(".jpg"))
        if not shots:
            raise RuntimeError("the viewport capture made no pictures")
        if kind == "animation":
            out = os.path.join(folder, "sequence")
            os.makedirs(out)
            for number, name in enumerate(shots, 1):
                shutil.move(os.path.join(folder, name), os.path.join(out, "thumbnail.%04d.jpg" % number))
            return {"path": out, "folder": folder, "images": len(shots), "step": step}
        target = os.path.join(folder, "thumbnail.jpg")
        shutil.move(os.path.join(folder, shots[0]), target)
        return {"path": target, "folder": folder, "images": 1}
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    finally:
        for flag, value in before.items():
            try:
                cmds.modelEditor(panel, edit=True, **{flag: value})
            except Exception:
                pass
        if cmds.currentTime(query=True) != time0:
            cmds.currentTime(time0, edit=True)


def _studio_save(kind="pose", name="", folder="", objects=None, start=None, end=None, comment="", overwrite=False, library=None, thumbnail=True):
    """Save a pose or an animation into the person's Studio Library, like its own Save button. The scene is not changed."""
    import sys, re, shutil, time as _time
    src, root = _studio_src(), _studio_root(library)
    if not src:
        raise RuntimeError("Studio Library was not found in this Maya (no shelf button runs it).")
    if not root or not os.path.isdir(root):
        raise RuntimeError("The Studio Library folder was not found: %s" % root)
    kind = (kind or "pose").lower()
    if kind not in ("pose", "animation"):
        raise ValueError("kind must be pose or animation")
    clean = re.sub(r'[\\/:*?"<>|]+', "_", (name or "").strip())
    if not clean:
        raise ValueError("Give the item a name.")
    folder = (folder or "").replace("\\", "/").strip("/")
    if ".." in folder.split("/"):
        raise ValueError("The folder must stay inside the library.")
    target = os.path.join(root, *folder.split("/")) if folder else root
    path = os.path.join(target, clean + (".pose" if kind == "pose" else ".anim"))
    nodes = list(objects or cmds.ls(selection=True, long=True) or [])
    missing = [n for n in nodes if not cmds.objExists(n)]
    if missing:
        raise ValueError("These do not exist: %s" % ", ".join(missing))
    if not nodes:
        raise ValueError("Select the controllers to save, or pass objects.")
    if kind == "animation":
        lo = cmds.playbackOptions(query=True, minTime=True) if start is None else start
        hi = cmds.playbackOptions(query=True, maxTime=True) if end is None else end
        frame_range = (float(lo), float(hi))
    os.makedirs(target, exist_ok=True)
    moved = None
    if os.path.exists(path):
        if not overwrite:
            raise ValueError("%s already exists in that folder. Ask the person for another name or a yes to replace it, then pass overwrite=true." % os.path.basename(path))
        moved = path + "_replaced_" + _time.strftime("%Y%m%d_%H%M%S")
        os.rename(path, moved)  # the old one is kept, never deleted
    shot, shot_note = None, "off"
    if thumbnail:
        try:
            shot = _studio_thumbnail(kind, frame_range[0] if kind == "animation" else None, frame_range[1] if kind == "animation" else None)
            shot_note = "controllers hidden, %d picture(s)" % shot["images"]
        except Exception as error:
            shot_note = "not captured: %s" % error
    added = False
    if src not in sys.path:
        sys.path.insert(0, src)
        added = True
    try:
        from studiolibrarymaya import poseitem, animitem
        if kind == "pose":
            poseitem.PoseItem(path).save(nodes, comment=comment or "")
            if shot:
                shutil.copyfile(shot["path"], os.path.join(path, "thumbnail.jpg"))  # copied after the item exists
        else:
            animitem.AnimItem(path).save(nodes, frameRange=frame_range, fileType="mayaBinary", comment=comment or "", bakeConnected=False,
                                         sequencePath=shot["path"] if shot else "")
    finally:
        if added and src in sys.path:
            sys.path.remove(src)
        if shot:
            shutil.rmtree(shot["folder"], ignore_errors=True)
    return {"saved": path.replace("\\", "/"), "kind": kind, "objects": len(nodes), "frames": list(frame_range) if kind == "animation" else None,
            "thumbnail": shot_note, "kept_old_copy": moved,
            "note": "Studio Library shows it after its window refreshes. The scene was not changed (the viewport display was put back)."}


# ---------------------------------------------------------------- Characters and what each control does
def _short(node):
    return node.split("|")[-1].split(":")[-1]


def _control_paths():
    shapes = cmds.ls(type=["nurbsCurve", "nurbsSurface"], noIntermediate=True, long=True) or []
    parents = sorted(set(cmds.listRelatives(shapes, parent=True, fullPath=True) or [])) if shapes else []
    return [n for n in parents if cmds.listAttr(n, keyable=True, unlocked=True)]


def _characters():
    """Every rigged character: controls grouped by their top group, plus namespace when several share one group."""
    groups = {}
    for path in _control_paths():
        leaf = path.split("|")[-1]
        space = leaf.rsplit(":", 1)[0] if ":" in leaf else ""
        groups.setdefault((path.split("|")[1], space), []).append(path)
    found = []
    for (top, space), controls in groups.items():
        if len(controls) < 8:  # a prop or a curve, not a character
            continue
        name = space or top
        if any(c["name"] == name for c in found):
            name = "%s (%s)" % (name, top)
        names = {_short(c) for c in controls}
        kind = "AdvancedSkeleton" if {"FKIKArm_L", "FKIKLeg_L"} & names and {"Main", "RootX_M"} & names else "other"
        found.append({"name": name, "top": top, "namespace": space, "type": kind, "controls": controls})
    return found


def _character(name=None, people=None):
    """The named character, the selected one, or the only one. Otherwise say which ones there are."""
    people = _characters() if people is None else people
    if not people:
        raise ValueError("No rigged character (a group of animation controls) was found in this scene.")
    if name:
        hits = [c for c in people if name.lower() in (c["name"].lower(), c["top"].lower(), c["namespace"].lower())]
        hits = hits or [c for c in people if name.lower() in c["name"].lower()]
        if len(hits) == 1:
            return hits[0]
        raise ValueError("No single character matches %r. In this scene: %s" % (name, ", ".join(c["name"] for c in people)))
    if len(people) == 1:
        return people[0]
    picked = []
    for node in cmds.ls(selection=True, long=True) or []:
        space = node.split("|")[-1].rsplit(":", 1)[0] if ":" in node.split("|")[-1] else ""
        for c in people:
            if node.split("|")[1:2] == [c["top"]] and space == c["namespace"] and c not in picked:
                picked.append(c)
    if len(picked) == 1:
        return picked[0]
    raise ValueError("Several characters are in this scene and none is named or selected: %s. Ask the person which one." % ", ".join(c["name"] for c in people))


def _other_controls(people, name):
    try:
        mine = _character(name, people)
    except ValueError:
        return {}
    return {c["name"]: c["controls"] for c in people if c is not mine}


def _key_marks(others):
    """A cheap fingerprint of each other character: key count and the summed key values and control values."""
    marks = {}
    for name, controls in others.items():
        curves = cmds.keyframe(controls, query=True, name=True) or []
        values = cmds.keyframe(curves, query=True, valueChange=True) or [] if curves else []
        still = 0.0
        for c in controls[:300]:
            try:
                if not cmds.listConnections(c, source=True, destination=False, type="animCurve"):
                    still += sum(cmds.getAttr(c + ".translate")[0]) + 3 * sum(cmds.getAttr(c + ".rotate")[0])
            except Exception:
                pass
        marks[name] = (len(values), round(sum(values), 3), round(still, 2))
    return marks


AS_ROLES = {  # AdvancedSkeleton control names -> what they do
    "Main": "main", "RootX_M": "hips", "AimEye_M": "eyes",
    "FKScapula": "clavicle", "FKShoulder": "fk_upper_arm", "FKElbow": "fk_elbow", "FKWrist": "fk_hand", "IKArm": "ik_hand", "PoleArm": "elbow_aim",
    "FKHip": "fk_upper_leg", "FKKnee": "fk_knee", "FKAnkle": "fk_foot", "FKToes": "fk_toes", "IKLeg": "ik_foot", "PoleLeg": "knee_aim",
    "RollHeel": "roll_heel", "RollToes": "roll_toes", "RollToesEnd": "roll_toe_tip", "FKIKArm": "arm_ik_fk_switch", "FKIKLeg": "leg_ik_fk_switch",
    "FKIKSpine_M": "spine_ik_fk_switch", "Fingers": "fingers"}
MIDDLE_ROLE = re.compile(r"^FK(spine|chest|neck|head|jaw)_?0*([1-9]\d*)?_M$", re.I)  # any count and any spelling of the middle controls


def _as_role(name):
    """What an AdvancedSkeleton control does, or None."""
    if name in AS_ROLES:
        return AS_ROLES[name]
    middle = MIDDLE_ROLE.match(name)
    if middle:
        part, number = middle.group(1).lower(), middle.group(2)
        return "%s_%s" % (part, number or 1) if part == "spine" else part if number in (None, "1") else "%s_%s" % (part, number)
    base, _, side = name.rpartition("_")
    return "%s_%s" % (AS_ROLES[base], side) if base in AS_ROLES and side in ("L", "R") else None


NAME_ROLES = (  # other rigs: words in the name, most exact first
    ("switch", r"(ik_?fk|fk_?ik|switch)"), ("elbow_aim", r"(pole|pv|pvec|aim).*(elbow|arm|hand)|(elbow|arm).*(pole|pv)"),
    ("knee_aim", r"(pole|pv|pvec|aim).*(knee|leg|foot)|(knee|leg).*(pole|pv)"), ("ik_hand", r"ik.*(hand|wrist|arm)|(hand|wrist|arm).*ik"),
    ("ik_foot", r"ik.*(foot|leg|ankle)|(foot|leg|ankle).*ik"), ("finger", r"(thumb|index|middle|ring|pinky|finger)"),
    ("clavicle", r"(clav|scapula|collar)"), ("fk_elbow", r"(elbow|forearm|lowerarm|lower_arm|loarm)"), ("fk_hand", r"(wrist|hand)"),
    ("fk_upper_arm", r"(shoulder|upperarm|uparm|upper_arm|arm)"), ("fk_knee", r"(knee|shin|calf|lowerleg|lower_leg|loleg)"),
    ("fk_toes", r"(toe|ball)"), ("fk_foot", r"(ankle|foot)"), ("fk_upper_leg", r"(thigh|upperleg|upleg|upper_leg|leg|hip_?[lr]\b)"),
    ("jaw", r"jaw"), ("eyes", r"eye"), ("head", r"head"), ("neck", r"neck"), ("chest", r"(chest|spine_?0?[3-9])"), ("spine", r"(spine|torso|waist)"),
    ("hips", r"(cog|hips?|pelvis|body|root)"), ("main", r"(main|master|global|world|all|trs|move)"), ("tail", r"tail"),
    ("cloth", r"(cloth|cape|skirt|coat|hair|strap|belt)"))
SIDE_WORDS = (("L", r"(?i:(^|_)(l|lf|lt)(_|\d|$))|(?i:left)|[a-z0-9]L$"), ("R", r"(?i:(^|_)(r|rt|rgt)(_|\d|$))|(?i:right)|[a-z0-9]R$"))


def _side(name):
    for side, pattern in SIDE_WORDS:
        if re.search(pattern, name):
            return side
    return ""


def _upstream_control(node, controls, depth=4):
    """The control that moves a node: itself, a parent, or the target of a constraint or connection that drives it."""
    seen, queue = set(), [(node, 0)]
    while queue:
        now, level = queue.pop(0)
        if now in seen or level > depth:
            continue
        seen.add(now)
        path = now
        while path:
            if path in controls:
                return path
            path = path.rsplit("|", 1)[0]
        for kid in cmds.listRelatives(now, children=True, type="constraint", fullPath=True) or []:
            for src in cmds.listConnections(kid + ".target", source=True, destination=False) or []:
                long_name = (cmds.ls(src, long=True) or [src])[0]
                if long_name != now:
                    queue.append((long_name, level + 1))
        for src in cmds.listConnections(now, source=True, destination=False, type="transform") or []:
            queue.append(((cmds.ls(src, long=True) or [src])[0], level + 1))
    return None


def _roles(who):
    """role -> control, from AdvancedSkeleton's own names, or on any other rig from its IK handles first, then names."""
    roles, how = {}, {}
    if who["type"] == "AdvancedSkeleton":
        for path in who["controls"]:
            role = _as_role(_short(path))
            if role:
                roles[role] = path
        return roles, "AdvancedSkeleton"
    controls = set(who["controls"])
    boxes = [cmds.xform(c, query=True, worldSpace=True, translation=True) for c in who["controls"]]
    up = 2 if cmds.upAxis(query=True, axis=True) == "z" else 1
    low, high = min(b[up] for b in boxes), max(b[up] for b in boxes)
    centre = sum(b[0] for b in boxes) / len(boxes)
    for handle in cmds.ls(type="ikHandle", long=True) or []:
        if handle.split("|")[1] != who["top"] or cmds.nodeType(handle) != "ikHandle":
            continue
        chain = cmds.ikHandle(handle, query=True, jointList=True) or []
        driver = _upstream_control(handle, controls)
        if len(chain) not in (2, 3) or not driver or driver in roles.values():
            continue
        spot = cmds.xform(handle, query=True, worldSpace=True, translation=True)
        limb = "foot" if (spot[up] - low) < 0.3 * max(high - low, 1e-3) else "hand"
        side = _side(_short(driver)) or ("L" if spot[0] > centre else "R")
        roles["ik_%s_%s" % (limb, side)] = driver
        how[driver] = "connections"
        for constraint in cmds.listRelatives(handle, children=True, type="poleVectorConstraint", fullPath=True) or []:
            for target in cmds.poleVectorConstraint(constraint, query=True, targetList=True) or []:
                pole = _upstream_control((cmds.ls(target, long=True) or [target])[0], controls)
                if pole:
                    roles["%s_aim_%s" % ("knee" if limb == "foot" else "elbow", side)] = pole
                    how[pole] = "connections"
    for path in who["controls"]:
        if path in how:
            continue
        name = _short(path)
        for role, pattern in NAME_ROLES:
            if re.search(pattern, name, re.I):
                side = _side(name)
                key = role + ("_" + side if side else "")
                if role == "finger":
                    roles.setdefault("fingers" + ("_" + side if side else ""), path)
                elif key not in roles:
                    roles[key] = path
                break
    return roles, "connections and names" if how else "names"


def _switches(who):
    """IK/FK switches: which attribute, its value now, and which side is active."""
    found = []
    for path in who["controls"]:
        for attribute in cmds.listAttr(path, userDefined=True, keyable=True) or []:
            low = attribute.lower()
            if not ("ik" in low and "fk" in low):
                continue
            plug = "%s.%s" % (path, attribute)
            try:
                value = float(cmds.getAttr(plug))
                top = cmds.attributeQuery(attribute, node=path, maximum=True)[0] if cmds.attributeQuery(attribute, node=path, maxExists=True) else 1.0
            except Exception:
                continue
            entry = {"switch": "%s.%s" % (path.split("|")[-1], attribute), "value": round(value, 2), "max": top}
            if who["type"] == "AdvancedSkeleton":  # 0 is FK, 10 is IK
                entry["active"] = "FK" if value <= 0.01 else "IK" if value >= top - 0.01 else "mixed"
            found.append(entry)
    return found


def _idle_keys(who):
    """AdvancedSkeleton: keys on the side of a limb that is switched off, so they do nothing on screen."""
    if who["type"] != "AdvancedSkeleton":
        return []
    names = {_short(c): c for c in who["controls"]}
    limbs = {"FKIKArm": (("FKShoulder", "FKElbow", "FKWrist"), ("IKArm", "PoleArm")),
             "FKIKLeg": (("FKHip", "FKKnee", "FKAnkle", "FKToes"), ("IKLeg", "PoleLeg", "RollHeel", "RollToes"))}
    found = []
    for base, (fk, ik) in limbs.items():
        for side in "LR":
            switch = names.get("%s_%s" % (base, side))
            if not switch or cmds.listConnections(switch + ".FKIKBlend", source=True, destination=False):
                continue
            value = cmds.getAttr(switch + ".FKIKBlend")
            off, mode = (fk, "IK") if value >= 9.99 else (ik, "FK") if value <= 0.01 else ((), "")
            keyed = [names["%s_%s" % (n, side)] for n in off if "%s_%s" % (n, side) in names
                     and cmds.keyframe(names["%s_%s" % (n, side)], query=True, keyframeCount=True)]
            shown = [names["%s_%s" % (n, side)] for n in (ik if mode == "IK" else fk) if "%s_%s" % (n, side) in names]
            both = any(cmds.keyframe(c, query=True, keyframeCount=True) for c in shown)  # a matched retarget keys IK and FK alike
            if keyed and not both:
                found.append("%s is in %s mode, but these %s controls have keys that do not show: %s"
                             % (_short(switch), mode, "FK" if mode == "IK" else "IK", ", ".join(_short(k) for k in keyed)))
    return found


JOB_ROUTES = (  # words in the request -> guide topic and the route to take
    (("retarget", "mocap", "motion capture"), "retarget", "maya_detect_tools, then its retarget_route"),
    (("weight paint", "skin", "weights", "bind"), "rigging", "maya_check_rig what=skin, then topic skinning"),
    (("joint", "bone", "rig ", "rigging", "orient", "control"), "rigging", "maya_check_rig what=joints, then topic joints"),
    (("texture", "texturing", "material", "shader", "uv", "unwrap", "look dev", "substance", "roughness", "normal map"), "texturing", "UVs first, then materials; then maya_check_asset what=textures"),
    (("fx", "vfx", "effect", "smoke", "fire", "explosion", "explode", "particle", "spark", "dust", "splash", "water", "liquid", "ncloth", "cloth sim", "simulat", "bifrost", "destruction", "shatter", "magic"), "fx", "maya_check_asset what=fx before playing; low resolution first"),
    (("trail", "arc", "trajectory"), "motion_trail", "Agora first, then Animo, then Maya"),
    (("clean", "jitter", "smooth", "extra keys", "pops", "euler"), "cleanup", "maya_suggest, then maya_fix_animation"),
    (("walk", "run", "idle", "attack", "punch", "kick", "jump", "flip", "emote", "dance", "cycle", "loop"), "recipes", "hips and feet first, then the rest; then maya_check_quality until it passes"),
    (("tangent", "crop", "bake", "merge layer", "redundant"), "animo", "maya_run_animo when Animo is installed"),
    (("pose", "finger", "hand shape", "expression"), "find_reference", "pose with the controls, then maya_view_sheet"),
    (("advanced skeleton", "advancedskeleton"), "advanced_skeleton", "maya_guide topic advanced_skeleton"),
    (("model", "mesh", "topology", "sculpt", "retopo", "prop", "low poly", "bevel"), "modeling", "block-out first, look, then detail; then maya_check_asset what=model"),
    (("light", "render", "arnold"), "lighting_render", "maya_guide topic lighting_render"))


JOB_SKILLS = (  # the skill that fits best comes first
    (r"\b(finger|hand pose|fist|grip|hold(ing)? )", "finger poses"),
    (r"\b(rig|skin|weight|joint|bone|bind)", "rigging basics"),
    (r"\b(realis|flip|jump|leap|attack|punch|kick|slash|sword|fight|fall|land|emote|dance|stunt|mocap|retarget|stiff|robotic|weak|flat|improve|polish|better|heavy|game|cinematic|camera|loop)", "advanced animation"),
    (r"\b(anim|walk|run|idle|pose|act|move|gesture|wave|tail|cloth|bird|dog|horse|creature)", "animation basics"))


MOVES = ("walk", "run", "sprint", "jog", "sneak", "dance", "emote", "jump", "land", "fall", "attack", "punch", "kick", "slash", "sword", "shoot", "reload",
         "throw", "swing", "dodge", "roll", "climb", "swim", "fly", "flap", "idle", "sit", "stand up", "gesture", "wave", "clap", "salute", "acting", "expression",
         "cry", "laugh", "angry", "sad", "happy", "tired", "pose", "finger", "hand", "grip", "hold", "stunt", "flip", "creature", "horse", "dog", "bird", "tail",
         "chal", "daud", "naach", "nach", "kood", "maar", "baith", "haath")
MAKES = r"\b(model|sculpt|build|create|make|design|banao|bana do)\b"
MADE = (r"\b(model|prop|weapon|sword|katana|gun|rifle|axe|shield|armou?r|helmet|chair|table|house|building|room|car|vehicle|robot|tree|character|creature|monster|face|head|"
        r"texture|material|smoke|fire|explosion|splash|magic|effect|fx)")
HAS_REFERENCE = ("http", "www.", "reference", "ref ", "mocap", "motion capture", "attached", "this video", "this image", "this photo", "screenshot", "exactly like")
TECHNICAL = ("retarget", "bake", "clean", "euler", "jitter", "snap", "undo", "check", "weights", "skin", "export", "import", "playblast", "save", "fix the key", "delete", "rig ", "rigging", "unwrap")


def _reference_hint(task):
    """A creative job without any reference: tell the AI to find one itself instead of guessing."""
    low = " %s " % (task or "").lower()
    if re.search(r"\b(no|without|don'?t|do not) (search|google|youtube|browse)|save (my |the )?(credit|token)", low):
        return None
    low = re.sub(r"\b(no|without|don'?t have|do not have|not have|not given)( any| a| the)? (ref|refs|reference|references|video|mocap)\b", " ", low)
    if any(w in low for w in HAS_REFERENCE) or any(re.search(r"\b%s" % re.escape(w), low) for w in TECHNICAL):
        return None
    if re.search(MAKES, low) and re.search(MADE, low):
        return ("None given. A plain simple shape: just build it. Otherwise look at two or three pictures first (topic pinterest): "
                "front or side for the proportions, three-quarter for the depth.")
    if any(re.search(r"\b%s" % re.escape(w), low) for w in MOVES):
        return ("None given. The working notes hold a real take or measured numbers for this move: use those. Otherwise do not guess and do not ask for one: "
                "read maya_guide topic find_reference and find it yourself first.")
    return None


def _situation(who, start, end):
    """What is already there, so the way of working is chosen from facts: nothing, a few poses, hand keys or dense keys."""
    curves = (cmds.keyframe(who["controls"], query=True, name=True) or [])[:1500] if who["controls"] else []
    counts, moving, half = [], 0, 0
    for curve in curves:
        times = cmds.keyframe(curve, query=True, timeChange=True, time=(start, end)) or []
        if len(times) < 2:
            continue
        values = cmds.keyframe(curve, query=True, valueChange=True, time=(start, end)) or [0]
        if max(values) - min(values) < 1e-4:
            continue
        moving += 1
        counts.append(len(times))
        half += any(abs(t - round(t)) > 1e-3 for t in times)
    span = max(1.0, end - start)
    if not counts:
        return "Nothing is animated in this range. Realistic: start from their mocap or a real take with all body parts. Else key poses, hips and feet first."
    keys = sorted(counts)[len(counts) // 2]
    if keys > 0.7 * span and keys > 10:
        return ("Dense keys, about one on every frame (mocap or baked): do not re-key it. Clean the clear faults, put changes on a layer or "
                "over a short range, keep the timing.")
    if keys <= 5 or keys < 0.06 * span:
        return "A few key poses, %d moving channels: keep these poses, add breakdowns, then spacing and delay." % moving
    return "Hand keys, about %d on a channel, %d moving channels: keep the poses, change timing, curves and offsets first.%s" % (
        keys, moving, " Some keys lie between frames." if half else "")


# What to repair first: a fault higher up often makes the ones below it.
ROOTS = (r"jump from key|jumps in one frame|flip|pop|spike", r"level|wrong time|foot lifts before|both feet|not step|leave the floor|feet do not",
         r"sliding|under the floor|slide", r"weight|balance|falls|floats|clean arc|push|lands|direction or speed|stops on the frame|away from",
         r"trunk|block|sway|bounce|same side|different time|frozen|freezes|dead still", r"stretch|wrong way|fold|inside|sideways", r"arc|overlap|copies|faster")


def _root_first(issues):
    """The same list, root causes first."""
    def rank(item):
        text = str(item.get("problem", ""))
        return next((k for k, words in enumerate(ROOTS) if re.search(words, text, re.I)), len(ROOTS))
    return sorted(issues, key=rank)


def _start(task=""):
    """One read-only call at the start of a job: scene, characters, Safety, tools, limits and the best route."""
    people, limits = _characters(), _limits()
    _job.update(task=task or "", rounds=0)
    info = {"may_go_online": _update_check_on(), "bridge_version": VERSION, "update_available": _latest[0], "maya": cmds.about(version=True),
            "scene": cmds.file(query=True, sceneName=True) or "not saved yet", "fps": cmds.currentUnit(query=True, time=True),
            "range": [cmds.playbackOptions(query=True, minTime=True), cmds.playbackOptions(query=True, maxTime=True)],
            "selected": [n.split("|")[-1] for n in (cmds.ls(selection=True) or [])][:12],
            "safety": "on: bones can be selected, not changed" if _lock_on() else "OFF: the person unlocked bones and skin",
            "characters": [], "frames_per_second": round(om.MTime(1, om.MTime.kSeconds).asUnits(om.MTime.uiUnit()), 3)}
    for who in people[:8]:
        entry = {"name": who["name"], "type": who["type"], "controls": len(who["controls"])}
        if len(people) <= 2:
            entry["switches"] = _switches(who)[:8]
            try:
                entry["now"] = _situation(who, info["range"][0], info["range"][1])
                spots, axis = {p: _place(n) for p, n in _body(who).items() if p in ("head", "foot_L", "foot_R", "toe_L", "toe_R")}, 2 if cmds.upAxis(query=True, axis=True) == "z" else 1
                if "head" in spots and len(spots) > 1:
                    entry["height"] = round((spots["head"][axis] - min(v[axis] for p, v in spots.items() if p != "head")) * 1.12, 2)
            except Exception:
                pass
            entry["warnings"] = _idle_keys(who)
        info["characters"].append(entry)
    if len(people) > 1:
        try:
            info["work_on"] = _character(None, people)["name"]
        except ValueError:
            info["ask"] = "Which character: %s?" % ", ".join(c["name"] for c in people)
    loose = [r["root"] for r in _detect_rigs() if r["type"] == "MixamoStyleSkeleton"]
    if loose:
        info["mocap_skeletons"] = loose[:5]
    wrapline = _wrapline_tools()
    info["wrapline_tools"] = [t["id"] for t in wrapline["tools"]]
    info["other_tools"] = [label.split(" (")[0] for module, label in OUTSIDE_MODULES if _has_module(module)]
    free = _free_memory()
    info["one_script_may"] = limits
    if free is not None and free < 2500:
        info["memory_warning"] = "Only %d MB of memory is free: very small steps, save often." % free
    if not cmds.file(query=True, sceneName=True):
        info["note"] = "The scene has no file yet, so there is no backup and no auto-save. Ask the person once to save it before big work."
    low = " %s " % (task or "").lower()
    routes = [{"read": topic, "do": route} for words, topic, route in JOB_ROUTES if any(re.search(r"\b%s" % re.escape(w), low) for w in words)]
    if not routes and re.search(MAKES, low) and re.search(MADE, low):
        routes = [{"read": topic, "do": route} for words, topic, route in JOB_ROUTES if topic == "modeling"]
    if routes:
        info["route"] = routes[:3]
    if re.search(r"\banim|" + "|".join(r"\b%s" % w for w in MOVES), low):
        info["style"] = ("CARTOON, as asked: strong poses, squash and stretch, big overlap, snappy timing and holds; physics is not checked." if re.search(CARTOON, low, re.I) else
                         "REALISTIC (also when no style is named): real weight, real timing, small overshoot, no squash and stretch, nothing snappy.")
        info["limbs"] = ("Read the rig first (switches above, what each hand follows). A hand that touches nothing: always FK. "
                         "Contact with an object, ground, body or person: IK, only while it lasts. Standing feet: IK. Leg in the air: FK. More: maya_guide ik_or_fk.")
    skills = [name for words, name in JOB_SKILLS if re.search(words, low)][:2]
    if skills:
        info["open_skills"] = "Open now, if this app has them: " + ", ".join(skills)
    if _job["unchecked"]:
        info["unfinished_check"] = "The last animation was not checked yet: maya_check_quality."
    if _job["learned"] and "style" in info:
        info["avoid_this_time"] = ["%s. %s" % (p, x) for p, x in list(_job["learned"].items())[-6:]]  # mistakes found in earlier work today
    hint = _reference_hint(task)
    if hint:
        info["reference"] = hint
    try:
        plan = _plan("show")
        if isinstance(plan, dict) and any(s.get("status") == "pending" for s in plan.get("steps", []) if isinstance(s, dict)):
            info["unfinished_plan"] = True
    except Exception:
        pass
    return info


# ---------------------------------------------------------------- Animation quality: measured, without moving the time slider
def _place(node):
    m = cmds.getAttr(node + ".worldMatrix[0]")
    return m[12], m[13], m[14]


def _gap(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def _body(who):
    """Bones used for measuring. Falls back to the controls when the bones have no known names."""
    words = {"foot": r"^(ankle|foot|.*foot$|.*ankle$|foot_[lr]$)", "toe": r"(toes?|ball)(_?[lr])?$", "hand": r"^(wrist|hand|.*hand$|.*wrist$)",
             "head": r"^head", "chest": r"^(chest|spine_?0?[23])", "hips": r"^(root|hips|pelvis)", "elbow": r"^(elbow|.*forearm$|lowerarm)",
             "shoulder": r"^(shoulder|upperarm|arm$)", "knee": r"^(knee|calf|shin|lowerleg|leg$)", "thigh": r"^(hip$|thigh|upleg|upperleg)"}
    found = {}
    skinned = set()
    for skin in cmds.ls(type="skinCluster") or []:
        skinned.update(cmds.ls(cmds.skinCluster(skin, query=True, influence=True) or [], long=True) or [])
    for path in cmds.ls(type="joint", long=True) or []:
        leaf = path.split("|")[-1]
        space = leaf.rsplit(":", 1)[0] if ":" in leaf else ""
        if path.split("|")[1] != who["top"] or space != who["namespace"] or (skinned and path not in skinned):
            continue
        name = _short(path)
        base = re.sub(r"_(L|R|M)$|^(Left|Right|L_|R_)", "", name)
        side = _side(name)
        for part, pattern in words.items():
            if re.search(pattern, base, re.I):
                found.setdefault(part + ("_" + side if side else ""), path)
    for side in "LR":
        tip = cmds.listRelatives(found.get("toe_" + side) or [], children=True, type="joint", fullPath=True) if "toe_" + side in found else None
        if tip:
            found["tip_" + side] = tip[0]
    roles, _ = _roles(who)
    for part, role in (("foot", "ik_foot"), ("hand", "ik_hand")):
        for side in "LR":
            if "%s_%s" % (part, side) not in found and "%s_%s" % (role, side) in roles:
                found["%s_%s" % (part, side)] = roles["%s_%s" % (role, side)]
    for part in ("head", "chest", "hips"):
        if part not in found and part in roles:
            found[part] = roles[part]
    return found


WALKS = r"\b(walk|run|jog|sprint|sneak|march|limp|chal|daud)"
CARTOON = r"\b(cartoon|toon|exaggerat|squash|stylis|stylized|funny walk|snappy)"
HELD_UP = re.compile(r"\b(sit|sits|sitting|seat|chair|stool|lean|leans|leaning|climb|hang|hold on|wall|ladder|ride|riding|baith)", re.I)
LEAPS = r"\b(jump|flip|leap|hop|somersault|kood)"


BODY_WEIGHT = ((0.50, "hips", "chest"), (0.08, "head", "head"), (0.10, "thigh_L", "knee_L"), (0.10, "thigh_R", "knee_R"), (0.06, "knee_L", "foot_L"),
               (0.06, "knee_R", "foot_R"), (0.03, "elbow_L", "elbow_L"), (0.03, "elbow_R", "elbow_R"), (0.02, "hand_L", "hand_L"), (0.02, "hand_R", "hand_R"))


def _weight_centre(tracks, count):
    """Where the body's weight sits on every frame: trunk, head, arms and legs by their share of the weight."""
    parts = [(w, tracks[a], tracks[b]) for w, a, b in BODY_WEIGHT if a in tracks and b in tracks]
    if "hips" not in tracks or sum(w for w, _, _ in parts) < 0.5:
        return None
    total = sum(w for w, _, _ in parts)
    return [[sum(w * (a[k][i] + b[k][i]) / 2.0 for w, a, b in parts) / total for i in range(3)] for k in range(count)]


def _path_corners(frames, spots, size, rate):
    """Frames where a path turns a hard corner while it is moving fast on both sides: a broken arc."""
    steps, found = [[y - x for x, y in zip(a, b)] for a, b in zip(spots, spots[1:])], []
    for i in range(1, len(steps)):
        a, b = steps[i - 1], steps[i]
        x, y = sum(c * c for c in a) ** 0.5, sum(c * c for c in b) ** 0.5
        if min(x, y) > 0.045 * size * rate and sum(p * q for p, q in zip(a, b)) < 0.45 * x * y:
            found.append(frames[i])
    return found


def _motion_faults(frames, tracks, up, size, fps, job=""):
    """Every frame, every tracked part: what a lead animator sees on playback. Plain numbers, no Maya calls.
    Returns the faults, and how far each part travels (as a share of the body height)."""
    faults, count, toon = [], len(frames), bool(re.search(CARTOON, job, re.I))
    if count < 4 or not size:
        return faults, {}
    flat, rate = [i for i in range(3) if i != up], 30.0 / max(fps, 1.0)
    per = float(frames[1] - frames[0]) or 1.0
    speed = {p: [0.0] + [_gap(a, b) / per for a, b in zip(t, t[1:])] for p, t in tracks.items()}
    reach = {p: max(max(q[i] for q in t) - min(q[i] for q in t) for i in range(3)) / size for p, t in tracks.items()}
    # 1 one part jumps for a single frame, then goes on as before
    if per == 1:
        jumps = {}
        watch = dict(tracks)
        if "head" in tracks and "chest" in tracks:
            watch["head against the chest"] = [[h[i] - c[i] for i in range(3)] for h, c in zip(tracks["head"], tracks["chest"])]
        for part, spots in watch.items():
            v = [_gap(a, b) for a, b in zip(spots, spots[1:])]
            for i in range(1, len(v) - 1):
                if v[i] > 0.06 * size * rate and v[i] > 2.2 * max(v[i - 1], v[i + 1]):
                    jumps.setdefault(part, []).append(frames[i + 1])
        if sum(len(j) for j in jumps.values()) > max(8, 0.25 * count):
            faults.append({"problem": "poses jump from key to key", "part": "whole body", "fix": "Fine while blocking in steps. For a finished clip set the keys to auto or spline tangents."})
        else:
            for part, at in jumps.items():
                if part == "head" and "head against the chest" in jumps:
                    continue
                faults.append({"problem": "jumps in one frame", "part": part, "frames": _ranges(at),
                               "fix": "Find the control that flips there. If the body turns over (flip, roll, cartwheel), a half Global or follow setting on the neck, head or arms flips with it: key it to 0 for the turn."})
    # the arc of every part, one at a time
    if per == 1:
        for part, spots in tracks.items():
            if part.split("_")[0] in ("hips", "chest", "head", "elbow", "hand", "knee", "foot"):
                corners = _path_corners(frames, spots, size, rate)
                if corners and len(corners) < 0.15 * count:
                    faults.append({"problem": "broken arc: the path turns a hard corner", "part": part, "frames": _ranges(corners),
                                   "fix": "Smooth the path with one clean curve (spline tangents, or take out the key that breaks it). Fine only where something is hit."})
    # 2 under the floor, against the height this part has while it stands
    for part, spots in tracks.items():
        if part.split("_")[0] not in ("foot", "toe", "tip"):
            continue
        if part.startswith("foot") and part.replace("foot", "toe") in tracks:
            continue  # the ankle sinks when the foot rolls
        rest = sorted(p[up] for p, v in zip(spots, speed[part]) if v < 0.0035 * size)
        if len(rest) >= 4:
            level = rest[len(rest) // 10]  # a rolling foot sinks and rises while it stands: its low resting place counts
            spread = rest[len(rest) * 4 // 5] - level  # clean contacts are measured strictly, uneven recordings loosely
            under = [f for f, p in zip(frames, spots) if p[up] < level - 0.009 * size - 1.5 * spread]
            under = [f for run in _runs(under) if len(run) >= 3 for f in run] if per == 1 else under
            if under:
                faults.append({"problem": "goes under the floor", "part": part, "frames": _ranges(under), "deepest": round(level - min(p[up] for p in spots), 2),
                               "fix": "Lift the IK foot on these frames, or roll less."})
    # broken-looking body: limbs that stretch, knees that bend the wrong way, a back or neck folded too far
    for side in "LR":
        for a, b, name in (("thigh", "knee", "upper leg"), ("knee", "foot", "lower leg"), ("shoulder", "elbow", "upper arm"), ("elbow", "hand", "forearm")):
            one, two = tracks.get("%s_%s" % (a, side)), tracks.get("%s_%s" % (b, side))
            if one and two and not toon:
                long = [_gap(p, q) for p, q in zip(one, two)]
                usual = sorted(long)[count // 2] or 1.0
                off = [f for f, v in zip(frames, long) if abs(v / usual - 1) > 0.06]
                if off:
                    faults.append({"problem": "the %s stretches or shrinks" % name, "part": side, "frames": _ranges(off),
                                   "fix": "The hand or foot is out of reach: bring the hips or the IK control closer, or turn stretch off."})
        limb = [tracks.get("%s_%s" % (p, side)) for p in ("thigh", "knee", "foot")]
        if all(limb) and all(p in tracks for p in ("thigh_L", "thigh_R", "hips", "chest")):
            wrong = []
            for k in range(count):
                wide = [x - y for x, y in zip(tracks["thigh_L"][k], tracks["thigh_R"][k])]
                tall = [x - y for x, y in zip(tracks["chest"][k], tracks["hips"][k])]
                front = [wide[1] * tall[2] - wide[2] * tall[1], wide[2] * tall[0] - wide[0] * tall[2], wide[0] * tall[1] - wide[1] * tall[0]]
                long = sum(x * x for x in front) ** 0.5 or 1.0
                a, b, c = (t[k] for t in limb)
                line = [y - x for x, y in zip(a, c)]
                along = sum((b[i] - a[i]) * line[i] for i in range(3)) / max(sum(x * x for x in line), 1e-9)
                off = [b[i] - a[i] - line[i] * along for i in range(3)]  # a bent knee points forward, or up to the chest when the leg is raised
                trunk = sum(x * x for x in tall) ** 0.5 or 1.0
                if sum(x * y for x, y in zip(off, front)) / long + max(0.0, sum(x * y for x, y in zip(off, tall)) / trunk) < -0.03 * size:
                    wrong.append(frames[k])
            if wrong:
                faults.append({"problem": "the knee bends the wrong way", "part": "knee_" + side, "frames": _ranges(wrong), "fix": "Move the knee aim (pole) control back in front of the leg."})
    if all(p in tracks for p in ("hips", "chest", "head")):
        folded = []
        for k in range(count):
            low_part = [x - y for x, y in zip(tracks["chest"][k], tracks["hips"][k])]
            top_part = [x - y for x, y in zip(tracks["head"][k], tracks["chest"][k])]
            both = (sum(x * x for x in low_part) * sum(x * x for x in top_part)) ** 0.5 or 1.0
            if sum(x * y for x, y in zip(low_part, top_part)) / both < 0.17:  # more than about 80 degrees
                folded.append(frames[k])
        if folded:
            faults.append({"problem": "back and neck fold too far, it looks broken", "part": "chest and head", "frames": _ranges(folded), "fix": "Share the bend between hips, spine, neck and head."})
    # 3 a hand inside a leg
    for side in "LR":
        hand = tracks.get("hand_" + side)
        for leg in "LR":
            limb = [tracks.get("%s_%s" % (p, leg)) for p in ("thigh", "knee", "foot")]
            if not hand or not all(limb) or HELD_UP.search(job):
                continue
            inside = []
            for i, spot in enumerate(hand):
                for a, b in ((limb[0][i], limb[1][i]), (limb[1][i], limb[2][i])):
                    line = [y - x for x, y in zip(a, b)]
                    along = max(0.0, min(1.0, sum((spot[k] - a[k]) * line[k] for k in range(3)) / max(sum(x * x for x in line), 1e-9)))
                    if _gap(spot, [a[k] + line[k] * along for k in range(3)]) < 0.02 * size:
                        inside.append(frames[i])
                        break
            if inside:
                faults.append({"problem": "hand may be inside the leg", "part": "hand_%s, leg_%s" % (side, leg), "frames": _ranges(inside), "fix": "Look with maya_view_sheet, then move the upper arm outward."})
    # 4 faster than a person can move the hand (about 12.5 m/s at 1.8 m)
    for side in "" if toon else "LR":
        fast = [f for f, v in zip(frames, speed.get("hand_" + side, [])) if v > 0.232 * size * rate]
        if fast:
            faults.append({"problem": "moves faster than a person can", "part": "hand_" + side, "frames": _ranges(fast), "fix": "Start the swing earlier or make it smaller, unless the style wants it."})
    # 5 off the ground: gravity and push
    lows = [min(tracks[p][i][up] for p in tracks if p.split("_")[0] in ("toe", "foot")) if any(p.split("_")[0] in ("toe", "foot") for p in tracks) else 0 for i in range(count)]
    ground = sorted(lows)[count // 10]
    centre, air, i = _weight_centre(tracks, count), [], 0
    # in the air: every foot part is up and none of them rests (a foot on a step, a seat or its toes is not in the air)
    lower = [p for p in tracks if p.split("_")[0] in ("toe", "foot", "tip")]
    rests = [False] * count
    for p in lower:  # a real rest lasts; the top of a jump is only a moment
        for run in _runs([k for k in range(count) if speed[p][k] < 0.0045 * size * rate]):
            if len(run) >= 0.3 * fps / per:
                for k in run:
                    rests[k] = True
    seat = max(p[up] for p in tracks["hips"]) - ground if "hips" in tracks else 0
    off = [lows[k] > ground + 0.03 * size and not rests[k] for k in range(count)]
    while i < count:
        if off[i]:
            j = i
            while j + 1 < count and off[j + 1]:
                j += 1
            if j - i >= 5 and i > 1 and j < count - 1:
                air.append((i, j))
            i = j
        i += 1
    real = 9.81 / 1.75 * size  # gravity, in units per second squared, for a body of this height
    calm = re.search(r"\b(walk|march|sneak|limp|chal|idle|wait|stand|sit|sitting|turn in place|breath)", job, re.I) or HELD_UP.search(job)
    if calm and not re.search(LEAPS + r"|\b(run|jog|sprint|attack|skip)", job, re.I):
        air = []  # nobody flies here: a lifted heel is not a jump
    if centre and not toon:
        for a, b in air:
            n, span = b - a, _ranges(frames[a:b + 1])
            high = [c[up] for c in centre[a:b + 1]]
            # best parabola through all flight frames: x runs from -1 to 1
            xs = [2.0 * k / n - 1 for k in range(n + 1)]
            m, x2, x4 = n + 1.0, sum(x * x for x in xs), sum(x ** 4 for x in xs)
            y0, y1, y2 = sum(high), sum(x * y for x, y in zip(xs, high)), sum(x * x * y for x, y in zip(xs, high))
            bend = (m * y2 - x2 * y0) / (m * x4 - x2 * x2)
            base, slope = (y0 - bend * x2) / m, y1 / x2
            fall = -8.0 * bend / (n * per) ** 2 * fps ** 2
            if fall < 0.6 * real:
                faults.append({"problem": "floats: falls with %d%% of real gravity" % max(0, round(100 * fall / real)), "part": "whole body", "frames": span,
                               "fix": "Fewer frames in the air, or a higher jump: height decides air time."})
            elif fall > 1.7 * real:
                faults.append({"problem": "falls with %d%% of real gravity" % round(100 * fall / real), "part": "whole body", "frames": span,
                               "fix": "More frames in the air, or a lower jump."})
            bump = max(abs(y - (base + slope * x + bend * x * x)) for x, y in zip(xs, high))
            if bump > 0.032 * size:
                faults.append({"problem": "the path in the air is not one clean arc", "part": "whole body", "frames": span, "off_by": round(bump, 1),
                               "fix": "In the air nothing can push: hips follow one arc up and down, with no extra keys that lift or drop them."})
            drift = max(_gap([centre[k][q] for q in flat], [centre[a][q] + (centre[b][q] - centre[a][q]) * (k - a) / float(n) for q in flat]) for k in range(a, b + 1))
            if drift > 0.07 * size:
                faults.append({"problem": "changes direction or speed in the air", "part": "whole body", "frames": span, "fix": "Travel at one constant speed from take-off to landing."})
            before, after = centre[a - 1][up] - centre[a - 2][up], centre[a + 1][up] - centre[a][up]
            if after > 0.015 * size * rate and before < 0.45 * after:
                faults.append({"problem": "push is weaker than the jump", "part": "hips", "frames": _ranges([frames[a - 2], frames[a - 1], frames[a]]),
                               "fix": "Let the hips speed up all the way to take-off, reaching the flying speed as the feet leave."})
            touch = next((k for k in range(b + 1, count) if lows[k] < ground + 0.01 * size), None)
            if touch and touch + 4 < count and centre[b - 1][up] - centre[b][up] > 0.02 * size * rate and min(c[up] for c in centre[touch:touch + 9]) > centre[touch][up] - 0.02 * size:
                faults.append({"problem": "lands without weight", "part": "hips", "frames": _ranges([frames[b]]),
                               "fix": "Let the hips go on sinking 4 to 6 frames after contact, chest and head later."})
        # standing still with the weight outside the feet: a person would fall over
        fall_over = []
        for k in range(1, count):
            down = [tracks[p][k] for p in tracks if p.split("_")[0] in ("foot", "toe", "tip") and tracks[p][k][up] < ground + 0.06 * size]
            if len(down) >= 2 and _gap(centre[k], centre[k - 1]) / per < 0.0016 * size and tracks["hips"][k][up] - ground > 0.8 * seat and not HELD_UP.search(job):
                outside = max(max(min(p[q] for p in down) - centre[k][q], centre[k][q] - max(p[q] for p in down)) for q in flat)
                if outside > 0.05 * size:
                    fall_over.append(frames[k])
        fall_over = [f for run in _runs(fall_over) if len(run) >= 5 for f in run]
        if fall_over:
            faults.append({"problem": "out of balance: the weight is not over the feet", "part": "hips", "frames": _ranges(fall_over), "fix": "Move the hips so the body's weight sits over the feet that carry it."})
    # 6 robotic: frozen body, mirrored arms
    big = [p for p in tracks if reach[p] > 0.03]
    if big:
        dead = [f for k, f in enumerate(frames[1:], 1) if all(speed[p][k] < 0.0003 * size for p in tracks)]
        runs = _runs(dead)
        moving = [f for k, f in enumerate(frames[1:], 1) if any(speed[p][k] > 0.004 * size for p in tracks)]
        held = [r for r in runs if len(r) >= 4 and moving and moving[0] < r[0] and r[-1] < moving[-1]]
        if held:
            faults.append({"problem": "whole body freezes in the middle", "part": "whole body", "frames": _ranges([f for r in held for f in r]), "fix": "Keep a moving hold: hips, chest and head settle at different times."})
    left, right = tracks.get("hand_L"), tracks.get("hand_R")
    if left and right and reach["hand_L"] > 0.15 and reach["hand_R"] > 0.15:
        a, b = speed["hand_L"], speed["hand_R"]
        if sum(abs(x - y) for x, y in zip(a, b)) < 0.05 * sum(a):
            faults.append({"problem": "left and right move as exact copies", "part": "arms", "fix": "Give one side 1 to 3 frames of delay and a slightly different size."})
    # 7 it does not do what was asked
    steps = {p[-1]: reach[p] for p in reach if p.startswith("foot_")}
    if re.search(WALKS, job, re.I) and steps and count > 12 and min(steps.values()) < 0.05:
        faults.append({"problem": "asked for a walk or run, but the feet do not step", "part": ", ".join("foot_" + k for k, v in steps.items() if v < 0.05), "fix": "Animate hips and feet first, then the rest."})
    if re.search(LEAPS, job, re.I) and steps and count > 12 and max(lows) <= ground + 0.03 * size:
        faults.append({"problem": "asked for a jump, but the feet never leave the floor together", "part": "feet", "fix": "Animate hips and feet first, then the rest."})
    return faults, {p: round(v * 100) for p, v in sorted(reach.items(), key=lambda x: -x[1])}


# ---------------------------------------------------------------- Walks, runs, standing, starts and stops: plain numbers, no Maya calls
def _peaks(v, apart):
    out = []
    for i in range(1, len(v) - 1):
        if v[i] >= v[i - 1] and v[i] > v[i + 1]:
            if out and i - out[-1] < apart:
                if v[i] > v[out[-1]]:
                    out[-1] = i
            else:
                out.append(i)
    return out


def _soften(v, r=2):
    n = len(v)
    return [sum(v[max(0, i - r):i + r + 1]) / len(v[max(0, i - r):i + r + 1]) for i in range(n)]


def _middle(v):
    s = sorted(v)
    return s[len(s) // 2] if s else None


def _gait(T, up, size, fps):
    n = len(T["hips"])
    flat = [i for i in range(3) if i != up]
    # facing: along the thighs, turned a quarter; smoothed over about a stride
    side = []
    for k in range(n):
        d = [T["thigh_L"][k][i] - T["thigh_R"][k][i] for i in flat]
        side.append(d)
    r = int(0.5 * fps)
    side = list(zip(*[_soften([s[j] for s in side], r) for j in (0, 1)]))
    side = [(a / ((a * a + b * b)**.5 or 1), b / ((a * a + b * b)**.5 or 1)) for a, b in side]      # points to the body's left
    # front = left x up
    front = [(b, -a) for a, b in side] if up == 2 else [(-b, a) for a, b in side]
    def rel(p, k, axis, ref="hips"): return sum((T[p][k][i] - T[ref][k][i]) * axis[k][j] for j, i in enumerate(flat))
    F = {s: [rel("foot_" + s, k, front) for k in range(n)] for s in "LR"}
    hips = [T["hips"][k][up] for k in range(n)]
    apart = max(3, int(0.35 * fps))
    hits = []
    for s in "LR":
        f = _soften(F[s], 1)
        for i in _peaks(f, apart):
            lo = min(f[max(0, i - int(1.2 * fps)):i + int(1.2 * fps)])
            if f[i] - lo > 0.10 * size:
                hits.append((i, s))
    hits.sort()
    steps = []
    for (a, s), (b, t) in zip(hits, hits[1:]):
        if s == t or not 0.15 * fps <= b - a <= 2.2 * fps:
            continue
        o = t
        m = b - a
        h = hips[a:b + 1]
        e = {"a": a, "b": b, "lead": s, "n": m, "sec": m / fps, "len": (F[t][b] - F[s][b]) / size}
        e["low"] = h.index(min(h)) / m
        e["high"] = h.index(max(h)) / m
        e["bob"] = (max(h) - min(h)) / size
        mid = range(a + max(1, round(.3 * m)), a + max(2, round(.75 * m)) + 1)
        sg = 1 if s == "L" else -1
        def lat(p, k): return rel(p, k, side)
        # how far the standing foot lies beside the hips in the middle, and at contact
        e["foot_out"] = _middle([sg * lat("foot_" + s, k) for k in mid]) / size
        e["speed"] = sum((T["hips"][b][i] - T["hips"][a][i]) * front[(a + b) // 2][j] for j, i in enumerate(flat)) / size / (m / fps)
        e["yaw_h"] = sg * (rel("thigh_L", a, front) - rel("thigh_R", a, front)) / size
        if "shoulder_L" in T:
            e["yaw_s"] = sg * (rel("shoulder_L", a, front, "shoulder_R")) / size
        e["swing_lift"] = (max(T["foot_" + t][k][up] for k in range(a, b + 1)) - min(T["foot_" + t][k][up] for k in range(max(0, a - m), b + 1))) / size
        steps.append(e)
    arms = {}
    for s, o in ("LR", "RL"):
        if "hand_" + s in T and "shoulder_" + s in T:
            h = [rel("hand_" + s, k, front, "shoulder_" + s) for k in range(n)]
            f = F[o]

            def cor(x, y):
                mx, my = sum(x) / n, sum(y) / n
                sx = sum((a - mx)**2 for a in x)**.5
                sy = sum((b - my)**2 for b in y)**.5
                return sum((a - mx) * (b - my) for a, b in zip(x, y)) / ((sx * sy) or 1)
            arms[s] = (cor(h, f), (sorted(h)[int(.95 * n) - 1] - sorted(h)[int(.05 * n)]) / size)
    return steps, arms


UNEVEN = r"limp|hurt|injur|wound|drag|drunk|stagger|zombie|langda|clumsy|tired|old"
BOUNCY = r"bounc|sneak|creep|crouch|tiptoe|on toes|march|skip|wild|mickey|stealth"


def _walk_faults(T, up, size, fps, job="", raw=False):
    steps, arms = _gait(T, up, size, fps)
    steps = steps[1:-1] if len(steps) >= 5 else steps
    if len(steps) < 3:
        return [], {"steps": len(steps)}
    flat = [i for i in range(3) if i != up]
    n = len(T["hips"])
    def m(k): return _middle([e[k] for e in steps])
    hips = [T["hips"][k][up] for k in range(n)]
    ground = sorted(min(T[p][k][up] for p in ("foot_L", "foot_R")) for k in range(n))[n // 10]
    c = s_ = 0.0
    for e in steps:     # where in the step the hips are high: first wave of the height, without the slow drift
        h = hips[e["a"]:e["b"] + 1]
        N = len(h) - 1
        h = [v - (h[0] + (h[-1] - h[0]) * i / N) for i, v in enumerate(h)][:N]
        mean = sum(h) / N
        c += sum((v - mean) * math.cos(2 * math.pi * i / N) for i, v in enumerate(h)) * 2 / N / size
        s_ += sum((v - mean) * math.sin(2 * math.pi * i / N) for i, v in enumerate(h)) * 2 / N / size
    c /= len(steps)
    s_ /= len(steps)
    amp = 2 * math.hypot(c, s_)
    peak = (math.atan2(s_, c) / (2 * math.pi)) % 1
    air = 0
    for e in steps:
        air += sum(1 for k in range(e["a"], e["b"]) if min(T["foot_L"][k][up], T["foot_R"][k][up]) > ground + 0.022 * size) / e["n"]
    air /= len(steps)
    # side shift of the hips between the two standing legs, against the line between

    def lat(k, e):
        d = [T["thigh_L"][k][i] - T["thigh_R"][k][i] for i in flat]
        q = math.hypot(*d) or 1
        return [x / q for x in d]
    shift = []
    for x, y, z in zip(steps, steps[1:], steps[2:]):
        mids = [(e["a"] + e["b"]) // 2 for e in (x, y, z)]
        ax = [sum(lat(k, None)[j] for k in range(y["a"], y["b"] + 1)) for j in (0, 1)]
        q = math.hypot(*ax) or 1
        p = [sum(T["hips"][k][i] * ax[j] / q for j, i in enumerate(flat)) for k in mids]
        w = (mids[1] - mids[0]) / float(mids[2] - mids[0])
        v = p[1] - (p[0] + (p[2] - p[0]) * w)
        shift.append(v * (1 if y["lead"] == "L" else -1) / size / 2)
    shift = _middle(shift)

    def turn(a, b, k, ref=None):
        d = [T[a][k][i] - T[b][k][i] for i in flat]
        return math.atan2(d[1], d[0])
    tw = []
    if "shoulder_L" in T:
        for k in range(steps[0]["a"], steps[-1]["b"] + 1):
            v = turn("shoulder_L", "shoulder_R", k) - turn("thigh_L", "thigh_R", k)
            tw.append(math.degrees((v + math.pi) % (2 * math.pi) - math.pi))
    tw = sorted(tw)
    twist = tw[int(.95 * len(tw)) - 1] - tw[int(.05 * len(tw))] if tw else None
    tl = [e["n"] for e in steps if e["lead"] == "L"]
    tr = [e["n"] for e in steps if e["lead"] == "R"]
    un = abs(_middle(tl) - _middle(tr)) / (sum(tl + tr) / len(tl + tr)) if len(tl) > 1 and len(tr) > 1 else 0
    M = dict(steps=len(steps), amp=amp, peak=peak, air=air, shift=shift, twist=twist, uneven=un, sec=m("sec"), len=m("len"),
             speed=m("speed"), arm=max((a[1] for a in arms.values()), default=0), armcor=max((a[0] for a in arms.values()), default=0))
    M["bob"] = m("bob")
    out = []
    job = job.lower()
    limp = re.search(UNEVEN, job)
    loose = re.search(BOUNCY, job)
    run = bool(re.search(r"\b(run|jog|sprint|daud)", job)) or (not re.search(r"walk|march|sneak|chal|limp", job) and air > .25 and M["len"] > .35)
    def add(p, part, fix): out.append({"problem": p, "part": part, "fix": fix})
    if run:
        if air < .01:
            add("asked for a run, but one foot is always on the floor", "feet",
                "A run has a moment with both feet off the floor between the steps: lift the hips a little and let the back foot leave earlier.")
        elif amp > .012 and .30 < peak < .60:
            add("run: hips go up and down at the wrong time", "hips", "In a run the hips are lowest in the middle of each step, with the foot under the body, and highest in the air.")
    else:
        if amp > .006 and (peak < .28 or peak > .955) and not loose and air < .35:
            add("walk: hips go up and down at the wrong time", "hips",
                "In a walk the hips are lowest just after the foot lands and highest about the middle of the step, when the other leg passes.")
        if M["len"] > .2 and M["bob"] < .004:
            add("walk: hips stay level, no weight", "hips", "Let the hips sink just after each contact and rise as the other leg passes, about 0.017 of the height in all.")
        if amp > .06 and not loose:
            add("walk: hips bounce too much", "hips", "A real walk goes up and down only about 0.014 to 0.021 of the height.")
        if M["speed"] > 1.72 and air < .25:
            add("walk: faster than a person can walk", "whole body", "More frames for each step or shorter steps, or make it a run.")
        if abs(shift) < .002 and M["len"] > .2 and _side_range(T, flat, steps) < .007 * size:
            add("walk: weight never moves over the standing foot", "hips", "Move the hips to the side of the standing foot in the middle of each step, about 0.012 of the height.")
        elif shift < -.006 and len(steps) >= 6 and not limp and not loose:
            add("walk: hips move away from the standing foot", "hips", "The hips go to the side of the foot that carries, not to the lifted one.")
    if twist is not None and twist < 3.5 and M["len"] > .2:
        add("stiff trunk: chest and hips turn as one block", "chest", "Turn the chest against the hips: 13 to 19 degrees from end to end in a normal walk.")
    if arms and M["armcor"] < -.5 and M["arm"] > .08:
        add("arms swing with the leg of the same side", "arms", "The left arm goes forward with the right leg: swap the arms, or move their keys by half a cycle.")
    if un > .4 and len(steps) >= 5 and not limp and not loose and not re.search(r"start|stop|turn|search|careful", job):
        add("left and right steps take a different time", "feet", "Give both steps the same number of frames, unless it is a limp.")
    return out, M


def _side_range(T, flat, steps):
    a, b = steps[0]["a"], steps[-1]["b"]
    ax = [sum(T["thigh_L"][k][i] - T["thigh_R"][k][i] for k in range(a, b + 1)) for i in flat]
    q = math.hypot(*ax) or 1
    v = [sum(T["hips"][k][i] * ax[j] / q for j, i in enumerate(flat)) for k in range(a, b + 1)]
    N = len(v) - 1
    v = [x - (v[0] + (v[-1] - v[0]) * i / N) for i, x in enumerate(v)]
    return max(v) - min(v)


STAND = r"\b(idle|wait|waiting|stand|standing|breath|breathing|bored|loiter|khada)"


def _still_runs(T, up, size, fps):
    """Frames where a foot is on its way."""
    out = {}
    for s in "LR":
        p = "toe_" + s if "toe_" + s in T else "foot_" + s
        v = [0.0] + [sum((a - b)**2 for a, b in zip(x, y))**.5 * fps / size for x, y in zip(T[p], T[p][1:])]
        v = _soften(v, 1)
        out[s] = [x > .17 for x in v]          # faster than about 30 cm a second
    return out


def _stand_faults(T, up, size, fps, frames, job="", loop=False):
    n = len(T["hips"])
    out = []
    flat = [i for i in range(3) if i != up]
    def add(p, part, fr, fix, page): return out.append((p, part, fr, fix, page))
    if n < 20:
        return out
    go = _still_runs(T, up, size, fps)
    moving = [a or b for a, b in zip(go["L"], go["R"])]
    def span(p, ref=None): return max(max(v) - min(v) for v in zip(*[[a - b for a, b in zip(x, y)] for x, y in zip(T[p], T[ref])] if ref else T[p])) / size
    def travel(a, b): return sum((T["hips"][b][i] - T["hips"][a][i])**2 for i in flat)**.5 / size
    if re.search(STAND, job, re.I) and not any(moving) and n >= 1.5 * fps:
        if span("hips") < .0008 and ("chest" not in T or span("chest") < .0012) and ("head" not in T or span("head") < .0015):
            add("frozen: nothing moves", "whole body", None,
                "Nobody stands dead still: breath from the ribs, hips 0.006 to 0.009 of the height of slow uneven sway, head a little more, hands late.", "idles")
        else:
            h = [p for p in ("hand_L", "hand_R") if p in T and span(p) < .0015]
            if h:
                add("hands are dead still while the body lives", ", ".join(h), None, "Let the hands follow the chest, small and 2 to 4 frames late, not both the same.", "idles")
            if "chest" in T and "head" in T and span("hips") > .006 and span("chest", "hips") < .0012 and span("head", "hips") < .0012:
                add("hips, chest and head sway as one block", "hips, chest, head", None,
                    "The sway starts at the ankles: the head travels more than the hips and later, the chest breathes on its own time.", "idles")
        if loop and span("hips") > .17:
            add("the sway is too large for a loop", "hips", None, "Keep the base loop small. A step to the other leg belongs in its own clip.", "idles")
        w = [T["hips"][k] for k in range(n)]
        for ax in range(3):   # how fast it swings: turns of the slow path
            v = _soften([p[ax] for p in w], 2)
            big = max(v) - min(v)
            if big < .006 * size:
                continue
            turns = []
            last = v[0]
            d = 0
            for k, x in enumerate(v):
                if d >= 0 and x > last or d <= 0 and x < last:
                    if d == 0:
                        d = 1 if x > last else -1
                    last = x
                    ls = k
                elif abs(x - last) > .4 * big:
                    turns.append(ls)
                    d = -d
                    last = x
                    ls = k
            if len(turns) >= 4 and _middle([b - a for a, b in zip(turns, turns[1:])]) < .45 * fps:
                add("sways too quickly", "hips", None, "Real sway takes 2 seconds and more from side to side, uneven.", "idles")
                break
    # from standing to moving, and back. A foot must rest first, then really travel
    first = next((k for k, m in enumerate(moving) if m), None)
    if first is not None and first >= .25 * fps and not loop:
        end = min(n - 1, first + int(1.2 * fps))
        base = max(0, first - int(.8 * fps))
        if travel(first, end) > .25 and first + int(.5 * fps) < n and travel(base, first) < .004:
            add("the foot lifts before the hips have moved", "hips", [frames[max(0, first - 3)], frames[first]],
                "Move the hips over the standing leg and forward 6 to 15 frames before the foot leaves the floor.", "transitions")
    last = next((k for k in range(n - 1, -1, -1) if moving[k]), None)
    if last is not None and n - 1 - last >= .5 * fps and not loop:
        before = max(0, last - int(1.2 * fps))
        q = min(n - 1, last + int(.8 * fps))
        if travel(before, last) > .25 and sum((T["hips"][k][i] - T["hips"][k - 1][i])**2 for k in (last,) for i in flat)**.5 * fps / size >= 0:
            reach = max(travel(last + 1, k) for k in range(last + 1, q + 1))
            up_ = [T["hips"][k][up] for k in range(last + 1, q + 1)]
            if reach < .004 and (max(up_) - min(up_)) / size < .003:
                add("the body stops on the frame the last foot lands", "hips", [frames[last], frames[min(
                    n - 1, last + 4)]], "Let the hips go on for 12 to 17 frames after the last foot stands, forward and back; chest, head and arms later.", "transitions")
    return out


def _fps():
    return om.MTime(1, om.MTime.kSeconds).asUnits(om.MTime.uiUnit())


def _moving_or_standing(frames, tracks, up, size, fps, job, loop=False):
    """The checks that fit what the feet really do. Returns the faults and the craft page with the right numbers."""
    need = ("hips", "thigh_L", "thigh_R", "foot_L", "foot_R")
    found, page = [], None
    if not all(p in tracks for p in need):
        return found, page
    for problem, part, at, fix, where in _stand_faults(tracks, up, size, fps, frames, job, loop):
        found.append(dict({"problem": problem, "part": part, "fix": fix}, **({"frames": _ranges([int(f) for f in at])} if at else {})))
        page = page or where
    walk, asked = tracks, bool(re.search(WALKS, job, re.I))
    if loop and asked:  # one closed cycle, laid end to end
        flat = [i for i in range(3) if i != up]
        first, last = tracks["hips"][0], tracks["hips"][-1]
        go = [last[i] - first[i] if i in flat else 0.0 for i in range(3)]
        walk = {p: [[x + go[i] * turn for i, x in enumerate(spot)] for turn in range(4) for spot in t[:-1]] for p, t in tracks.items()}
    if asked and not re.search(r"\b(dog|cat|horse|wolf|lion|tiger|bear|dragon|creature|animal|spider|insect|monster|stairs?|climb|crawl|swim|jump|turn|start|stop|idle)", job, re.I):
        steps = _walk_faults(walk, up, size, fps, job)[0]
        if steps:
            page = page or "walk_run"
        found += steps
    return found, page


def _runs(numbers):
    """1 2 3 7 8 -> [[1, 2, 3], [7, 8]]"""
    out = []
    for n in numbers:
        if out and n - out[-1][-1] <= 1.0001:
            out[-1].append(n)
        else:
            out.append([n])
    return out


def _free_hand_frames(frames, hand, others, floor, up, size, in_ik):
    """Frames where the hand is moved by IK although it touches nothing: away from the floor and from the
    body parts in others, and moving. A hand that stands still may be holding on to something, so it is left out."""
    free = []
    for i, f in enumerate(frames):
        a, b = max(0, i - 1), min(len(frames) - 1, i + 1)
        speed = _gap(hand[a], hand[b]) / max(frames[b] - frames[a], 1e-6)
        if in_ik[i] and speed > 0.002 * size and hand[i][up] > floor + 0.07 * size and all(_gap(hand[i], o[i]) > 0.13 * size for o in others):
            free.append(f)
    return free


def _free_hands(who, frames, tracks, up, size):
    """AdvancedSkeleton: hands left in IK while they touch nothing, for more than a third of a second."""
    if who["type"] != "AdvancedSkeleton" or not size:
        return []
    names, found = {_short(c): c for c in who["controls"]}, []
    floor = min(p[up] for k in tracks if k.startswith(("foot", "toe")) for p in tracks[k])
    for side in "LR":
        switch, hand, control = names.get("FKIKArm_" + side), tracks.get("hand_" + side), names.get("IKArm_" + side)
        if not switch or not hand or not control or cmds.listConnections(control, source=True, destination=False, type="constraint"):
            continue  # tied to a prop: that is contact
        in_ik = [cmds.getAttr(switch + ".FKIKBlend", time=f) >= 9.99 for f in frames]
        others = [tracks[k] for k in tracks if k != "hand_" + side and not k.startswith(("foot", "toe"))]
        runs = [x for x in _runs([i for i, f in enumerate(frames) if f in set(_free_hand_frames(frames, hand, others, floor, up, size, in_ik))]) if len(x) > _fps() / 3.0]
        if runs:
            found.append({"question": "hand in IK while it seems to touch nothing", "part": "hand_" + side, "frames": _ranges([frames[i] for x in runs for i in x]),
                          "fix": "If it touches or holds nothing here, use FK: store the pose while IK is on, switch, put FK on it, elbow on its one bend axis, key. If it holds a prop, ground or person, IK is right."})
    return found


def _check_quality(character=None, start=None, end=None, loop=False):
    """Every frame: jumps, floor, hands, gravity, frozen or mirrored motion, foot sliding, hands inside the body or head, hinge joints bending sideways, pops, hidden keys and loop ends."""
    who = _character(character)
    start = cmds.playbackOptions(query=True, minTime=True) if start is None else start
    end = cmds.playbackOptions(query=True, maxTime=True) if end is None else end
    if end <= start:
        raise ValueError("The end frame must be after the start frame.")
    began, issues, skipped = time.time(), [], []
    body = _body(who)
    step = int((end - start) // 480) + 1  # every frame, up to 480 in one check
    wanted = [start + i * step for i in range(int((end - start) / step) + 1)]
    up = 2 if cmds.upAxis(query=True, axis=True) == "z" else 1
    flat = [i for i in range(3) if i != up]
    seen, order = {}, sorted(range(len(wanted)), key=lambda i: (i % 4 != 0, i % 2 != 0, i))  # coarse first, so a slow rig is still covered
    with _visit_frames():
        for i in order:
            if time.time() - began > 18:
                skipped.append("%d of %d frames (heavy rig, stopped after 18 seconds): check again in two halves" % (len(wanted) - len(seen), len(wanted)))
                break
            cmds.currentTime(wanted[i])
            seen[wanted[i]] = {part: _place(node) for part, node in body.items()}
    visited = time.time() - began
    frames = sorted(seen)
    tracks = {part: [seen[f][part] for f in frames] for part in body}
    size = 0.0
    feet = [k for k in ("foot_L", "foot_R", "toe_L", "toe_R") if k in tracks]
    if "head" in tracks and feet:
        size = max(1e-3, (max(p[up] for p in tracks["head"]) - min(p[up] for k in feet for p in tracks[k])) * 1.12)
    hips = tracks.get("hips")
    travel = _gap([hips[0][i] for i in flat], [hips[-1][i] for i in flat]) if hips else 0
    if size:
        for part in feet:
            if part.startswith("foot") and part.replace("foot", "toe") in tracks:
                continue  # the toe stays down longest, so it shows sliding best
            spots, floor, bad, most = tracks[part], min(p[up] for p in tracks[part]), [], 0.0
            edge = max(1, int(round(0.1 * _fps() / step)))  # landing and lifting are not sliding
            slow = [0.0] + [_gap([a[q] for q in flat], [b[q] for q in flat]) / (f - e) for a, b, e, f in zip(spots, spots[1:], frames, frames[1:])]
            for run in _runs([i for i, p in enumerate(spots) if p[up] < floor + 0.012 * size]):
                core = run[edge:len(run) - edge]
                if len(core) < 2:
                    continue
                gone = _gap([spots[core[0]][q] for q in flat], [spots[core[-1]][q] for q in flat])
                over = [i for i in core[1:] if slow[i] > 0.0035 * size]
                if len(over) >= 3 / step and gone > 0.015 * size:
                    bad += [frames[i] for i in over]
                    most = max([most] + [slow[i] for i in over])
            if bad:
                issues.append({"problem": "foot sliding", "part": part, "frames": _ranges(bad), "worst_per_frame": round(most, 3),
                               "fix": "Hold the IK foot control still on these frames (same translate and rotate on every contact key, flat tangents)."
                               + (" The hips do not travel, so if this is an in-place cycle the slide is expected." if travel < 0.05 * size else "")})
        for side in "LR":
            hand = tracks.get("hand_" + side)
            if not hand:
                continue
            in_head = [f for f, p, h in zip(frames, hand, tracks.get("head", [])) if _gap(p, [h[i] + (0.055 * size if i == up else 0) for i in range(3)]) < 0.065 * size]
            if in_head:
                issues.append({"problem": "hand may be inside the head", "part": "hand_" + side, "frames": _ranges(in_head), "fix": "Look with maya_view_sheet, then move the arm out with the upper arm or IK hand control."})
            if hips and "chest" in tracks:
                inside = []
                for f, p, a, b in zip(frames, hand, hips, tracks["chest"]):
                    line = [b[i] - a[i] for i in range(3)]
                    along = sum((p[i] - a[i]) * line[i] for i in range(3)) / max(sum(x * x for x in line), 1e-6)
                    if 0 <= along <= 1.1 and _gap(p, [a[i] + line[i] * along for i in range(3)]) < 0.06 * size:
                        inside.append(f)
                if inside:
                    issues.append({"problem": "hand may be inside the body", "part": "hand_" + side, "frames": _ranges(inside), "fix": "Look with maya_view_sheet, then move the hand away from the body."})
    else:
        skipped.append("feet and hands (the head or foot bones were not recognised)")
    if step > 1:
        skipped.append("every %d. frame only: check again in parts of 480 frames" % step)
    even = [f for i, f in enumerate(frames) if i == 0 or abs(f - frames[i - 1] - step) < 1e-6]
    faults, moves = _motion_faults(frames, tracks, up, size, om.MTime(1, om.MTime.kSeconds).asUnits(om.MTime.uiUnit()), _job["task"]) if len(even) == len(frames) else ([], {})
    page = None
    if len(even) == len(frames) and size and step == 1 and not re.search(CARTOON, _job["task"], re.I):
        try:
            more, page = _moving_or_standing(frames, tracks, up, size, om.MTime(1, om.MTime.kSeconds).asUnits(om.MTime.uiUnit()), _job["task"], loop)
            faults = faults + more
        except Exception:
            skipped.append("walk and standing details (unusual rig)")
    issues = faults + issues
    hands = []
    try:
        hands = _free_hands(who, frames, tracks, up, size)  # a question, not a fault: a prop or a partner cannot be seen here
    except Exception:
        skipped.append("IK or FK of the hands (unusual rig)")
    if len(frames) >= 3:
        _note_frame_cost(visited, len(frames))
    roles, _ = _roles(who)
    for role in ("fk_elbow_L", "fk_elbow_R", "fk_knee_L", "fk_knee_R"):
        control = roles.get(role)
        if not control:
            continue
        spread = {}
        for axis in "XYZ":
            values = cmds.keyframe("%s.rotate%s" % (control, axis), query=True, valueChange=True) or [cmds.getAttr("%s.rotate%s" % (control, axis))]
            spread[axis] = max(abs(v) for v in values)
        main = max(spread, key=spread.get)
        side_way = {a: round(v, 1) for a, v in spread.items() if a != main and v > 12}
        if side_way:
            issues.append({"problem": "hinge joint bends sideways", "part": _short(control), "axes": side_way, "main_axis": main,
                           "fix": "Keep the bend on rotate%s; turn the limb with the control above it." % main})
    same = {}  # curves that share exactly the same key frames
    for curve in cmds.keyframe(who["controls"], query=True, name=True) or []:
        times = tuple(cmds.keyframe(curve, query=True, timeChange=True, time=(start, end)) or [])
        if len(times) >= 3 and len(times) < 0.5 * (end - start):
            same[times] = same.get(times, 0) + 1
    if sum(same.values()) >= 12 and max(same.values()) > 0.5 * sum(same.values()):
        issues.append({"problem": "no overlap: most controls are keyed on the same frames, so everything starts and stops together", "part": "whole body",
                       "fix": "Give delay where it belongs: hips lead, chest 1 to 3 frames later, head 2 to 4, elbow 1 to 2 after the shoulder, wrist 2 to 3, fingers, cloth and tail last. Keep contacts (feet, a hit) on their frames."})
    pops = _check_animation(who["controls"], start, end)
    for p in pops["issues"][:12]:
        issues.append({"problem": p["issue"], "part": "%s.%s" % (_short(p["node"]), p["attribute"]), "frames": p["frames"], "fix": "maya_fix_animation on this control, or fix the key."})
    for text in _idle_keys(who):
        issues.append({"problem": "keys that do not show", "part": text, "fix": "Key the active controls, or switch that limb."})
    if loop:
        off = []
        for c in who["controls"]:
            for curve in cmds.keyframe(c, query=True, name=True) or []:
                a, b = (cmds.keyframe(curve, query=True, eval=True, time=(f, f)) or [0] for f in (start, end))
                if abs(a[0] - b[0]) > 0.05:
                    off.append((cmds.listConnections(curve + ".output", plugs=True) or [curve])[0])
        if off:
            issues.append({"problem": "loop does not close", "part": ", ".join(off[:8]) + (" and %d more" % (len(off) - 8) if len(off) > 8 else ""),
                           "fix": "First and last frame must match, except the travel direction of a moving cycle."})
    keyed = len(cmds.keyframe(who["controls"], query=True, name=True) or [])
    if issues:
        issues = _root_first(issues)
        _job["rounds"] += 1
        for item in issues:  # kept until Maya closes, never written to disk: the next job starts with it
            _job["learned"][re.sub(r"\d+%", "too little or too much", item["problem"])] = item["fix"]
        after = ("Not done. The list starts with the root cause: fix that one first, on the controls, then check again. It often clears the ones below it. Skip what the person asked for on purpose." if _job["rounds"] < 4 else
                 "Fourth round with faults left: stop here and tell the person exactly what is still wrong.")
    else:
        _job.update(unchecked=False, rounds=0)
        after = "The numbers are clean. Now look before you say it is done: maya_view_sheet with motion=[first, last frame] shows the whole motion and the path of every part; then the key poses."
    return {"next": after, "character": who["name"], "moves_percent_of_height": moves, "frames_checked": "%d frames, %g-%g" % (len(frames), frames[0], frames[-1]), "animated_channels": keyed,
            "issues": issues[:30], "passed": not issues, "not_checked": skipped, "seconds": round(time.time() - began, 1),
            "note": "Measured, not seen: 'may be' items need a look.", **({"decide_ik_or_fk": hands} if hands else {}), **({"page": page} if page and issues else {})}


def _motion_sheet(who, span):
    """The whole motion in one small picture, drawn from measured positions: the body as sticks on the frames that matter,
    and below it the path of every main part, one dot per frame. The scene, the view and the time are not touched."""
    _, QtGui, _, _ = _qt()
    start, end = min(span), max(span)
    body, step = _body(who), int((max(span) - min(span)) // 240) + 1
    frames = [start + i * step for i in range(int((end - start) / step) + 1)]
    if len(frames) < 3 or "hips" not in body:
        raise ValueError("A motion sheet needs at least three frames and a character whose hips are known.")
    tracks = {part: [] for part in body}
    with _visit_frames():
        for f in frames:
            cmds.currentTime(f)
            for part, node in body.items():
                tracks[part].append(_place(node))
    up = 2 if cmds.upAxis(query=True, axis=True) == "z" else 1
    across = [1.0, 0.0, 0.0]
    for pair in ("thigh", "shoulder", "foot"):
        if pair + "_L" in tracks and pair + "_R" in tracks:
            across = [a - b for a, b in zip(tracks[pair + "_L"][0], tracks[pair + "_R"][0])]
            break
    ahead = [-across[2], 0.0, across[0]] if up == 1 else [across[1], -across[0], 0.0]  # where the character looks
    long = sum(a * a for a in ahead) ** 0.5 or 1.0
    ahead = [a / long for a in ahead]
    flat = {p: [(-sum(a * b for a, b in zip(q, ahead)), -q[up]) for q in t] for p, t in tracks.items()}  # looks to the left, like a side view
    # frames for the poses: equal shares of all movement, so fast parts get more poses
    total, sums = 0.0, [0.0]
    for i in range(1, len(frames)):
        total += sum(_gap(t[i], t[i - 1]) for t in tracks.values())
        sums.append(total)
    picks = sorted(set([0, len(frames) - 1] + [min(range(len(frames)), key=lambda i: abs(sums[i] - total * k / 13.0)) for k in range(1, 13)]))
    wide, tall = 1400, 800
    sheet = QtGui.QImage(wide, tall, QtGui.QImage.Format_RGB32)
    sheet.fill(QtGui.QColor(24, 26, 30))
    painter = QtGui.QPainter(sheet)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setFont(_font(QtGui, 13, 500))
    low, high = max(q[1] for t in flat.values() for q in t), min(q[1] for t in flat.values() for q in t)
    cell = wide / float(len(picks))
    reach = max(max(abs(t[i][0] - flat["hips"][i][0]) for t in flat.values()) for i in picks) or 1.0
    scale = min(330.0 / max(low - high, 1e-3), cell * 0.62 / reach)
    sticks = [("hips", "chest", None), ("chest", "head", None)] + [(a + "_" + s, b + "_" + s, s) for s in "LR" for a, b in
              (("shoulder", "elbow"), ("elbow", "hand"), ("thigh", "knee"), ("knee", "foot"), ("foot", "toe"))]
    tint = {None: QtGui.QColor(240, 240, 240), "L": QtGui.QColor(90, 170, 255), "R": QtGui.QColor(255, 150, 80)}
    for column, i in enumerate(picks):
        middle, base = cell * (column + 0.5), 375.0
        spot = lambda q: (int(middle + (q[0] - flat["hips"][i][0]) * scale), int(base + (q[1] - low) * scale))
        painter.setPen(QtGui.QPen(QtGui.QColor(80, 80, 80), 1))
        painter.drawLine(int(cell * column) + 3, int(base), int(cell * (column + 1)) - 3, int(base))
        for a, b, side in sticks:
            if a in flat and b in flat:
                painter.setPen(QtGui.QPen(tint[side], 3))
                painter.drawLine(*(spot(flat[a][i]) + spot(flat[b][i])))
        if "head" in flat:
            painter.setPen(QtGui.QPen(tint[None], 3))
            x, y = spot(flat["head"][i])
            painter.drawEllipse(x - 5, y - 5, 10, 10)
        painter.setPen(QtGui.QColor(255, 255, 255))
        painter.drawText(int(cell * column) + 6, 20, "%g" % frames[i])
    parts = [p for p in ("hips", "chest", "head", "hand_L", "hand_R", "elbow_L", "elbow_R", "knee_L", "knee_R", "foot_L", "foot_R") if p in flat][:12]
    cell = wide / 6.0
    for n, part in enumerate(parts):
        track, left, top = flat[part], cell * (n % 6), 395 + 200 * (n // 6)
        x0, x1, y0, y1 = min(q[0] for q in track), max(q[0] for q in track), min(q[1] for q in track), max(q[1] for q in track)
        zoom = min((cell - 30) / max(x1 - x0, 1e-3), 160 / max(y1 - y0, 1e-3), 400.0 / max(low - high, 1e-3))
        at = lambda q: (int(left + cell / 2 + (q[0] - (x0 + x1) / 2) * zoom), int(top + 108 + (q[1] - (y0 + y1) / 2) * zoom))
        for i in range(1, len(track)):
            painter.setPen(QtGui.QPen(QtGui.QColor.fromHsv(int(280.0 * i / len(track)), 200, 255), 2))
            painter.drawLine(*(at(track[i - 1]) + at(track[i])))
            x, y = at(track[i])
            painter.drawEllipse(x - 1, y - 1, 3, 3)
        painter.setPen(QtGui.QColor(255, 255, 255))
        painter.drawText(int(left) + 8, int(top) + 16, part)
    painter.end()
    folder = tempfile.mkdtemp(prefix="wrapline_")
    try:
        path = os.path.join(folder, "motion.png")
        sheet.save(path)
        with open(path, "rb") as handle:
            data = base64.b64encode(handle.read()).decode("ascii")
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return {"png_base64": data, "character": who["name"], "frames": [frames[i] for i in picks],
            "how_to_read": "Top: side view poses, left side blue, right side orange. Below: the path of each part, a dot per frame, red first, violet last. "
                           "Look at every path: clean curves, dots wide apart where fast and close together where slow, no corner, no stop everywhere at once."}


def _view_sheet(frames=None, character=None, views=None, motion=None, nodes=None):
    """One small picture: rows are frames, columns are front, side, back and the game camera."""
    QtC, QtGui, QtW, _ = _qt()
    things = cmds.ls(nodes or [], long=True, objectsOnly=True) or []
    if nodes and not things:
        raise ValueError("Not in the scene: %s" % ", ".join(nodes[:5]))
    who = {"name": ", ".join(_short(t) for t in things[:4]), "top": ""} if things else _character(character)
    if motion and len(motion) == 2:
        return _motion_sheet(who, [float(f) for f in motion])
    frames = [float(f) for f in (frames or [cmds.currentTime(query=True)])][:6]
    panel = next((p for p in [cmds.getPanel(withFocus=True)] + (cmds.getPanel(visiblePanels=True) or [])
                  if p and cmds.getPanel(typeOf=p) == "modelPanel"), None)
    if not panel:
        raise ValueError("No 3D view is open in Maya, so no picture was taken.")
    games = [c for c in (cmds.listRelatives(cmds.ls(type="camera") or [], parent=True, fullPath=True) or [])
             if _short(c) not in ("persp", "top", "front", "side", "bottom", "back", "left")]
    views = [v for v in (views or ["front", "side", "back", "camera"]) if v in ("front", "side", "back") or (v == "camera" and games)] or ["front"]
    cell, picks = 300 if len(frames) <= 3 else 220, cmds.ls(selection=True, long=True) or []
    old_camera = cmds.modelEditor(panel, query=True, camera=True)
    shown = {f: cmds.modelEditor(panel, query=True, **{f: True}) for f in ("nurbsCurves", "joints", "locators", "ikHandles", "grid", "cameras", "handles")}
    folder, made, cells = tempfile.mkdtemp(prefix="wrapline_"), [], []
    visit = _visit_frames(draw=True)
    visit.__enter__()
    alone, sets = False, set(cmds.ls(type="objectSet") or [])
    try:
        tops = things or ["|" + who["top"].lstrip("|")]
        if (not cmds.isolateSelect(panel, query=True, state=True) and cmds.objExists(tops[0])
                and (things or cmds.listRelatives(tops[0], allDescendents=True, type="mesh"))):  # only this character in the picture
            cmds.isolateSelect(panel, state=1)
            alone = True
            for top in tops:
                cmds.isolateSelect(panel, addDagObject=top)
        cmds.select(clear=True)
        cmds.modelEditor(panel, edit=True, nurbsCurves=False, joints=False, locators=False, ikHandles=False, grid=False, cameras=False, handles=False)
        z_up = cmds.upAxis(query=True, axis=True) == "z"
        joints = [] if things else [b for b in _body(who).values()]
        camera = cmds.camera(orthographic=True, name="wraplineView")[0]
        made.append(camera)
        for row, frame in enumerate(frames):
            cmds.currentTime(frame)
            box = cmds.exactWorldBoundingBox(things) if things else None
            spots = [box[:3], box[3:]] if box else [cmds.xform(j, query=True, worldSpace=True, translation=True) for j in joints] or [[0, 0, 0], [0, 180, 0]]
            low, high = [min(p[i] for p in spots) for i in range(3)], [max(p[i] for p in spots) for i in range(3)]
            mid = [(a + b) / 2.0 for a, b in zip(low, high)]
            wide = max(max(b - a for a, b in zip(low, high)) * 1.35, 1.0)
            for column, view in enumerate(views):
                use, label = camera, view
                if view == "camera":
                    use = games[0]
                    label = _short(use)
                else:
                    turn = {"front": 0, "side": 90, "back": 180}[view]
                    import math
                    away = wide * 5
                    if z_up:
                        spot = [mid[0] + math.sin(math.radians(turn)) * away, mid[1] - math.cos(math.radians(turn)) * away, mid[2]]
                        cmds.xform(camera, worldSpace=True, translation=spot, rotation=[90, 0, turn])
                    else:
                        spot = [mid[0] + math.sin(math.radians(turn)) * away, mid[1], mid[2] + math.cos(math.radians(turn)) * away]
                        cmds.xform(camera, worldSpace=True, translation=spot, rotation=[0, turn, 0])
                    shape = cmds.listRelatives(camera, shapes=True)[0]
                    cmds.setAttr(shape + ".orthographicWidth", wide)
                    cmds.setAttr(shape + ".farClipPlane", away * 10)
                cmds.modelEditor(panel, edit=True, camera=use)
                path = os.path.join(folder, "%d_%d.png" % (row, column))
                cmds.playblast(frame=[frame], format="image", compression="png", completeFilename=path, viewer=False, offScreen=True,
                               percent=100, widthHeight=[cell, cell], showOrnaments=False, editorPanelName=panel)
                cells.append((row, column, path, "%s  f%g" % (label, frame)))
        sheet = QtGui.QImage(cell * len(views), cell * len(frames), QtGui.QImage.Format_RGB32)
        painter = QtGui.QPainter(sheet)
        painter.setPen(QtGui.QColor(255, 255, 255))
        painter.setFont(_font(QtGui, 15, 600))
        for row, column, path, label in cells:
            painter.drawImage(column * cell, row * cell, QtGui.QImage(path))
            painter.drawText(column * cell + 8, row * cell + 20, label)
        painter.end()
        out = os.path.join(folder, "sheet.png")
        sheet.save(out)
        with open(out, "rb") as handle:
            data = base64.b64encode(handle.read()).decode("ascii")
    finally:
        if alone:
            try:
                cmds.isolateSelect(panel, state=0)
                made += [n for n in cmds.ls(type="objectSet") or [] if n not in sets and "ViewSelectedSet" in n]
            except Exception:
                pass
        try:
            cmds.modelEditor(panel, edit=True, camera=old_camera, **shown)
        except Exception:
            pass
        for node in made:
            if cmds.objExists(node):
                cmds.delete(node)
        if picks:
            cmds.select(picks)
        visit.__exit__(None, None, None)
        shutil.rmtree(folder, ignore_errors=True)
    return {"png_base64": data, "views": views, "frames": frames, "character": who["name"]}


# ---------------------------------------------------------------- Bones and skin: read always, change only when Safety is off
def _skin_weights(skin):
    import maya.api.OpenMayaAnim as oma
    node = om.MSelectionList().add(skin).getDependNode(0)
    fn = oma.MFnSkinCluster(node)
    shape = (cmds.skinCluster(skin, query=True, geometry=True) or [None])[0]
    if not shape or cmds.nodeType(shape) != "mesh":
        raise ValueError("%s does not deform a polygon mesh." % skin)
    path = om.MSelectionList().add(shape).getDagPath(0)
    weights, count = fn.getWeights(path, om.MObject())
    names = [p.partialPathName() for p in fn.influenceObjects()]
    return shape, weights, count, names


def _vertex_list(shape, ids, limit=6):
    return ["%s.vtx[%d]" % (shape.split("|")[-1], i) for i in ids[:limit]]


def _check_rig(what="roles", character=None, skin=None, frames=None, max_influences=4):
    """Read only. what: roles, joints, skin, or stretch (how the skin holds up at the given frames)."""
    if what == "roles":
        who = _character(character)
        roles, how = _roles(who)
        return {"character": who["name"], "type": who["type"], "found_by": how, "roles": {r: c.split("|")[-1] for r, c in sorted(roles.items())},
                "switches": _switches(who)[:12], "warnings": _idle_keys(who), "controls_total": len(who["controls"]),
                "note": "Roles found by names can be wrong on an unusual rig: test one control before keying many."}
    if what == "joints":
        who = _character(character) if _characters() else None
        joints = [j for j in cmds.ls(type="joint", long=True) or [] if not who or j.split("|")[1] == who["top"]]
        names, problems = {}, []
        for j in joints:
            names.setdefault(j.split("|")[-1], []).append(j)

        def add(kind, items):
            if items:
                problems.append({"problem": kind, "count": len(items), "examples": items[:6]})
        add("same name used twice", [n for n, p in names.items() if len(p) > 1])
        add("scale is not 1", [_short(j) for j in joints if any(abs(v - 1) > 1e-3 for v in cmds.getAttr(j + ".scale")[0])])
        add("rotate axis is not zero", [_short(j) for j in joints if any(abs(v) > 1e-3 for v in cmds.getAttr(j + ".rotateAxis")[0])])
        add("zero length (sits on its parent)", [_short(j) for j in joints if (cmds.listRelatives(j, parent=True, type="joint")
            and max(abs(v) for v in cmds.getAttr(j + ".translate")[0]) < 1e-4)])
        straight = []
        for handle in cmds.ls(type="ikHandle") or []:
            chain = cmds.ikHandle(handle, query=True, jointList=True) or []
            if len(chain) != 2 or any(abs(v) > 0.05 for v in cmds.getAttr(chain[1] + ".preferredAngle")[0]):
                continue
            a, b = (cmds.xform(j, query=True, worldSpace=True, translation=True) for j in chain)
            tip = (cmds.listRelatives(chain[1], children=True, type="joint", fullPath=True) or [None])[0]
            if tip:
                c = cmds.xform(tip, query=True, worldSpace=True, translation=True)
                if _gap(a, b) + _gap(b, c) - _gap(a, c) < 1e-4 * _gap(a, c):  # dead straight: the solver cannot know where to bend
                    straight.append(chain[1])
        add("IK chain has no preferred bend", straight)
        pairs, spots = [], {}
        for j in joints:
            if _side(_short(j)):
                spots[_short(j)] = cmds.xform(j, query=True, worldSpace=True, translation=True)
        size = max([p[1] for p in spots.values()] or [1]) - min([p[1] for p in spots.values()] or [0]) or 1
        for name, spot in spots.items():
            other = spots.get(re.sub(r"_L$", "_R", name) if name.endswith("_L") else name.replace("Left", "Right") if "Left" in name else "")
            if other and (abs(spot[0] + other[0]) > 0.01 * size or _gap(spot[1:], other[1:]) > 0.01 * size):
                pairs.append(name)
        add("left and right do not mirror in this pose", pairs)
        return {"joints": len(joints), "problems": problems, "note": "Read only. The mirror check only means something in the bind pose."}
    skins = [skin] if skin else (cmds.ls(type="skinCluster") or [])
    if not skins:
        raise ValueError("There is no skinned mesh in this scene.")
    if what == "skin":
        report = []
        for name in skins[:12]:
            try:
                shape, weights, count, names = _skin_weights(name)
            except Exception as exc:
                report.append({"skin": name, "error": str(exc)[:120]})
                continue
            none, off, many, tiny, used = [], [], [], 0, set()
            for v in range(len(weights) // count):
                row = weights[v * count:(v + 1) * count]
                live = [(i, w) for i, w in enumerate(row) if w > 1e-5]
                total = sum(w for _, w in live)
                if not live:
                    none.append(v)
                elif abs(total - 1) > 1e-3:
                    off.append(v)
                if len(live) > max_influences:
                    many.append(v)
                tiny += sum(1 for _, w in live if w < 0.01)
                used.update(i for i, _ in live)
            report.append({"skin": name, "mesh": shape.split("|")[-1], "vertices": len(weights) // count, "influences": count,
                           "no_weight": {"count": len(none), "examples": _vertex_list(shape, none)},
                           "does_not_add_to_1": {"count": len(off), "examples": _vertex_list(shape, off)},
                           "more_than_%d_influences" % max_influences: {"count": len(many), "examples": _vertex_list(shape, many)},
                           "tiny_weights_under_0.01": tiny, "influences_doing_nothing": [names[i] for i in range(count) if i not in used][:12]})
        return {"skins": report, "to_fix": "maya_fix_skin, only after the person unlocks Safety."}
    if what == "stretch":
        frames = [float(f) for f in (frames or [])][:4]
        if len(frames) < 2:
            raise ValueError("Give 2 to 4 frames: first a relaxed pose, then the poses to test.")
        report = []
        with _visit_frames():
            for name in skins[:3]:
                shape, weights, count, names = _skin_weights(name)
                mesh = om.MFnMesh(om.MSelectionList().add(shape).getDagPath(0))
                if mesh.numEdges > 80000:
                    report.append({"mesh": shape.split("|")[-1], "skipped": "too dense for this check"})
                    continue
                edges = [mesh.getEdgeVertices(e) for e in range(mesh.numEdges)]
                rest = None
                for frame in frames:
                    cmds.currentTime(frame)
                    p = om.MFnMesh(om.MSelectionList().add(shape).getDagPath(0)).getPoints()
                    lengths = [p[a].distanceTo(p[b]) for a, b in edges]
                    if rest is None:
                        rest = lengths
                        continue
                    where = {}
                    for (a, b), was, now_long in zip(edges, rest, lengths):
                        if was > 1e-4 and (now_long < 0.3 * was or now_long > 2.2 * was):
                            row = weights[a * count:(a + 1) * count]
                            joint = names[max(range(count), key=row.__getitem__)]
                            entry = where.setdefault(joint, [0, 0])
                            entry[0 if now_long < was else 1] += 1
                    worst = sorted(where.items(), key=lambda x: -sum(x[1]))[:8]
                    report.append({"mesh": shape.split("|")[-1], "frame": frame, "compared_with": frames[0],
                                   "worst": [{"near": j, "pinched_edges": c, "stretched_edges": s} for j, (c, s) in worst if c + s >= 4]})
        return {"result": report, "note": "Edges under 30% or over 220% of their relaxed length, grouped by the bone that holds them."}
    raise ValueError("what must be roles, joints, skin or stretch.")


def _fix_skin(skin, fix, vertices=None, max_influences=4, confirmed=False):
    """Measured skin fixes, as one undo step. Refused while Safety is on."""
    if _lock_on():
        raise ValueError(LOCKED)
    if not cmds.objExists(skin) or cmds.nodeType(skin) != "skinCluster":
        raise ValueError("%s is not a skin cluster. maya_check_rig what=skin lists them." % skin)
    if not confirmed:
        raise ValueError("Nothing was changed. Tell the person exactly what will change (%s on %s) and call again with confirmed=true after a yes." % (fix, skin))
    shape, weights, count, names = _skin_weights(skin)
    total = len(weights) // count
    ids = sorted({int(v) for v in (vertices or []) if 0 <= int(v) < total})
    chunk = "Claude skin %d" % time.time_ns()
    changed = 0
    cmds.undoInfo(openChunk=True, chunkName=chunk)
    _stamp_bump()
    try:
        if fix == "normalize":
            cmds.skinCluster(skin, edit=True, forceNormalizeWeights=True)
            changed = total
        elif fix == "prune":
            cmds.skinPercent(skin, shape, pruneWeights=0.01)
            changed = total
        elif fix == "limit":
            todo = [v for v in (ids or range(total)) if sum(1 for w in weights[v * count:(v + 1) * count] if w > 1e-5) > max_influences]
            if len(todo) > 3000:
                raise ValueError("%d vertices need this, more than 3000 in one step. Pass vertices in parts." % len(todo))
            for v in todo:
                row = weights[v * count:(v + 1) * count]
                keep = sorted(range(count), key=lambda i: -row[i])[:max_influences]
                whole = sum(row[i] for i in keep) or 1.0
                values = [(names[i], row[i] / whole if i in keep else 0.0) for i in range(count) if row[i] > 1e-5]
                cmds.skinPercent(skin, "%s.vtx[%d]" % (shape, v), transformValue=values, normalize=False)
            changed = len(todo)
        elif fix == "smooth":
            if not ids or len(ids) > 800:
                raise ValueError("smooth needs vertices: 1 to 800 vertex numbers of the area to soften.")
            mesh = om.MItMeshVertex(om.MSelectionList().add(shape).getDagPath(0))
            for v in ids:
                mesh.setIndex(v)
                near = list(mesh.getConnectedVertices())
                row = [0.5 * weights[v * count + i] + 0.5 * sum(weights[n * count + i] for n in near) / len(near) for i in range(count)]
                whole = sum(row) or 1.0
                values = [(names[i], row[i] / whole) for i in range(count) if row[i] > 1e-5 or weights[v * count + i] > 1e-5]
                cmds.skinPercent(skin, "%s.vtx[%d]" % (shape, v), transformValue=values, normalize=False)
            changed = len(ids)
        elif fix == "mirror_left_to_right" or fix == "mirror_right_to_left":
            cmds.copySkinWeights(sourceSkin=skin, destinationSkin=skin, mirrorMode="YZ", mirrorInverse=fix.endswith("to_left"),
                                 surfaceAssociation="closestPoint", influenceAssociation=["label", "closestJoint"])
            changed = total
        else:
            raise ValueError("fix must be normalize, prune, limit, smooth, mirror_left_to_right or mirror_right_to_left.")
    finally:
        cmds.undoInfo(closeChunk=True)
    _, after, _, _ = _skin_weights(skin)
    really = sum(1 for v in range(total) if any(abs(after[v * count + i] - weights[v * count + i]) > 1e-5 for i in range(count))) if len(after) == len(weights) else None
    return {"fix": fix, "skin": skin, "vertices_considered": changed, "vertices_really_changed": really,
            "next": "Check again with maya_check_rig what=skin, then look at a bent pose. One maya_undo takes it back."}


def _perform(request):
    args = {k: v for k, v in request.items() if k not in ("action", "token")}
    action = request.get("action")
    if action == "python":
        backup = _auto_backup()
        reply = _run_python(args.get("code", ""), args.get("character"))
        reply["auto_backup"] = backup
        return reply
    actions = {
        "scene_info": _scene_info,
        "object_info": _object_info,
        "command_help": _command_help,
        "screenshot": _screenshot,
        "save": _save,
        "find_nodes": _find_nodes,
        "get_attributes": _get_attributes,
        "get_animation": _get_animation,
        "set_keyframes": _set_keyframes,
        "write_animation": _write_animation,
        "preview_frames": _preview_frames,
        "check_scene": _check_scene,
        "check_asset": _check_asset,
        "backup": _backup,
        "undo": _undo,
        "plan": _plan,
        "rig_controls": _rig_controls,
        "check_animation": _check_animation,
        "suggest": _suggest,
        "fix": _fix_animation,
        "detect": _detect_tools,
        "hotkeys": _hotkeys,
        "animo": _animo,
        "start": _start,
        "quality": _check_quality,
        "view_sheet": _view_sheet,
        "check_rig": _check_rig,
        "fix_skin": _fix_skin,
        "delete_files": _delete_files,
        "close_windows": _close_windows,
        "tool_window": _tool_window,
        "tool_run": _run_tool_window,
        "studio_info": _studio_info,
        "studio_save": _studio_save,
    }
    if action not in actions:
        raise ValueError("Unknown action: %s" % action)
    return actions[action](**args)


def _plain_error(exc):
    """What went wrong in one line; the long version only for a fault in this tool itself."""
    if isinstance(exc, (ValueError, RuntimeError)) and str(exc).strip():
        return str(exc).strip()
    return "%s: %s\n%s" % (type(exc).__name__, exc, "".join(traceback.format_tb(exc.__traceback__)[-2:]))


def _script_error(exc, code):
    """A script's mistake: the line it is on, and what Maya said."""
    if isinstance(exc, SyntaxError):
        return "Line %s: %s\nSyntaxError: %s" % (exc.lineno, (exc.text or "").strip(), exc.msg)
    lines, shown = code.splitlines(), []
    for step in traceback.extract_tb(exc.__traceback__):
        if step.filename == SCRIPT_NAME:
            shown.append("Line %d: %s" % (step.lineno, lines[step.lineno - 1].strip()[:160] if 0 < step.lineno <= len(lines) else ""))
    return "\n".join(shown[-4:] + ["%s: %s" % (type(exc).__name__, str(exc).strip()[:1500])])


_job = {"task": "", "unchecked": False, "rounds": 0, "learned": {}}  # what was asked, and whether the animation was checked since the last change
MODELS = re.compile(r"\bpoly(?!Evaluate|Info|ListComponentConversion|ColorPerVertex|UVOverlap|Select|Options)[A-Z]\w+\s*\(")
SHADES = re.compile(r"shadingNode|colorSpace|fileTextureName|\bhyperShade\s*\(")
ANIMATES = re.compile(r"setKeyframe|pasteKey|cutKey|keyTangent|\bkeyframe\s*\([^)]*(edit|\be)\s*=\s*True")


def _after_change(request, data):
    """Remember that animation changed, and say in the reply that the job is not finished until it was checked."""
    action = request.get("action")
    if not isinstance(data, dict) or action not in ("python", "set_keyframes", "write_animation", "fix", "animo"):
        return data
    if data.get("error"):
        if "undone" in str(data["error"]):
            data["next"] = "That step was undone. If earlier steps of this job make no sense without it, take them out too with maya_undo, and tell the person."
        return data
    if action != "python" or (data.get("changed", {}).get("scene_edited") and ANIMATES.search(str(request.get("code", "")))):
        _job["unchecked"] = True
        data["next"] = "Not finished: when the parts are in, run maya_check_quality on the frames you animated. It plays every frame."
    elif action == "python" and data.get("changed", {}).get("scene_edited"):
        code = str(request.get("code", ""))
        kind = "model" if MODELS.search(code) else "textures" if SHADES.search(code) else None
        if kind:
            data["next"] = "When this part is ready: maya_check_asset what=%s, fix, check again." % kind
    return data


def _safe_handle(request):
    try:
        return {"ok": True, "data": _after_change(request, _handle(request))}
    except BaseException as exc:
        return {"ok": False, "error": _plain_error(exc)}


START_WAIT = 10  # seconds for Maya to pick a command up
RUN_WAIT = 60    # seconds before reporting that it is still working
_guard = threading.Lock()
_state = {"running": None, "since": 0.0, "last": None, "late": None}  # late: the full answer of a job that took long


def _status():
    """Answered without Maya's main thread, so it works while Maya is busy."""
    with _guard:
        running, since, last = _state["running"], _state["since"], _state["last"]
    tool_run = {k: v for k, v in _tool_state.items() if k in ("state", "tool", "button", "seconds", "error", "maya_says") and v not in (None, [])}
    if _tool_state.get("state") == "running":
        tool_run["seconds"] = int(time.time() - _tool_state.get("started", time.time()))
    if last and last.get("action") == "tool_run":
        last = {"action": "tool_run", "ok": last["ok"]}  # tool_run below has the real state
    return {"bridge_version": VERSION, "update_available": _latest[0], "running": running,
            "running_seconds": int(time.time() - since) if running else 0,
            "last_finished": last, "tool_run": tool_run, "delete_question": _delete_state.get("state")}


def _run_guarded(request):
    """Run on Maya's main thread, but never leave Claude waiting on a stuck Maya."""
    action = request.get("action")
    if _tool_state.get("state") == "running":
        return {"ok": False, "error": "A Wrapline tool (%s) is still running inside Maya, so nothing new was sent. "
                "Call maya_status and wait until tool_run.state is done." % _tool_state.get("tool")}
    started, done = threading.Event(), threading.Event()
    job = {"cancelled": False, "reply": None}
    with _guard:
        if _state["running"]:
            return {"ok": False, "error": "Maya is still running the previous command (%s, %ds). Nothing new was run."
                    % (_state["running"], time.time() - _state["since"])}

    def on_main_thread():
        with _guard:
            if job["cancelled"]:
                return
            _state["running"], _state["since"], _state["late"] = action, time.time(), None
            started.set()
        try:
            job["reply"] = _safe_handle(request)
        finally:
            reply = job["reply"] or {"ok": False, "error": "The command was interrupted."}
            summary = {"action": action, "ok": reply["ok"],
                       "detail": json.dumps(reply.get("data", reply.get("error")), default=str)[:2000]}
            with _guard:
                _state["running"], _state["last"] = None, summary
                if job.get("left"):  # nobody is waiting any more: keep the answer until it is fetched
                    _state["late"] = {"action": action, "reply": reply}
            done.set()

    # Maya commands must run on the main thread.
    threading.Thread(target=maya.utils.executeInMainThreadWithResult, args=(on_main_thread,),
                     daemon=True).start()
    if not started.wait(START_WAIT):
        with _guard:
            if not started.is_set():
                job["cancelled"] = True
        if job["cancelled"]:
            return {"ok": False, "error": "Maya did not respond in %ds, so nothing was run. It may be busy, "
                    "playing back, or waiting on a pop-up window." % START_WAIT}
    if not done.wait(RUN_WAIT):
        with _guard:
            job["left"] = _state["running"] is not None
        if not job["left"]:
            return job["reply"]
        return {"ok": False, "still_working": True, "error": "Maya is still working on this after %ds. Do not send it again. "
                "Esc in Maya may stop it." % RUN_WAIT}
    return job["reply"]


def _asleep_total():
    """Seconds this computer has spent asleep or hibernating since it was switched on."""
    if os.name == "nt":
        kernel = ctypes.windll.kernel32
        kernel.GetTickCount64.restype = ctypes.c_ulonglong  # counts sleep
        awake = ctypes.c_ulonglong()
        kernel.QueryUnbiasedInterruptTime(ctypes.byref(awake))  # does not count sleep
        return kernel.GetTickCount64() / 1000.0 - awake.value / 1e7
    return time.time() - time.monotonic()


def _slept():
    """True if the computer slept or hibernated while the bridge was running."""
    start = getattr(builtins, "_claude_maya_asleep", None)
    return start is not None and _asleep_total() - start > 15


def _client(conn, token):
    with conn:
        try:
            conn.settimeout(30)
            line = conn.makefile("rb").readline()
            request = json.loads(line.decode("utf-8"))
            if not secrets.compare_digest(str(request.get("token", "")), token):
                reply = {"ok": False, "error": "Wrong token."}
            elif _slept():
                maya.utils.executeDeferred(stop_bridge)
                reply = {"ok": False, "error": "The computer slept, so the bridge stopped. "
                                               "Ask the person to choose Wrapline MCP > Start bridge."}
            elif request.get("action") == "late":
                with _guard:
                    late, _state["late"] = _state["late"], None
                reply = {"ok": True, "data": late}
            elif request.get("action") == "status":
                reply = {"ok": True, "data": _status()}
            else:
                reply = _run_guarded(request)
        except Exception:
            reply = {"ok": False, "error": traceback.format_exc()}
        try:
            conn.sendall((json.dumps(reply, default=str) + "\n").encode("utf-8"))
        except OSError:
            pass


def _serve(server, token):
    while True:
        try:
            conn, _ = server.accept()
        except OSError:
            return  # socket closed by stop_bridge()
        threading.Thread(target=_client, args=(conn, token), daemon=True).start()


def _hide_dot():
    dot = getattr(builtins, "_claude_maya_dot", None)
    builtins._claude_maya_dot = None
    if dot is not None:
        try:
            dot.hide()
            dot.deleteLater()
        except RuntimeError:  # Maya already removed it
            pass


def _menu_bar(window, QtWidgets):
    """Maya's menu bar that holds the Wrapline MCP menu, or None while the menu is not there yet."""
    for bar in window.findChildren(QtWidgets.QMenuBar):
        if any(action.text().split()[:2] == ["Wrapline", "MCP"] for action in bar.actions()):
            return bar
    return None


def _drop(widget):
    try:
        widget.hide()
        widget.deleteLater()
    except RuntimeError:  # Maya already removed it
        pass


def _show_dot(running):
    """Dot beside the Wrapline MCP menu: blinking green when on, steady red when off."""
    _hide_dot()
    try:
        if cmds.about(batch=True):
            return
        try:
            from PySide6 import QtCore, QtWidgets
            from shiboken6 import wrapInstance
        except ImportError:
            from PySide2 import QtCore, QtWidgets
            from shiboken2 import wrapInstance
        import maya.OpenMayaUI as omui
        # keep this wrapper alive: if it is dropped, PySide drops the widgets taken from it
        window = wrapInstance(int(omui.MQtUtil.mainWindow()), QtWidgets.QWidget)
        dot = QtWidgets.QLabel(window)
        dot.hide()
        found = [None]
        dot.setFixedSize(8, 8)
        dot.setToolTip("Wrapline MCP for Maya is running" if running
                       else "Wrapline MCP for Maya is off. Use Wrapline MCP > Start bridge.")
        badge = QtWidgets.QLabel("UPDATE", window)
        badge.hide()
        badge.setAlignment(QtCore.Qt.AlignCenter)
        badge.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)  # a click opens the menu under it
        badge.setFixedSize(50, 15)
        badge.setStyleSheet("background: #E5484D; color: #FFFFFF; border-radius: 7px; font-size: 9px; font-weight: 700;")
        dot.destroyed.connect(lambda *_: _drop(badge))
        dot.wrapline_badge = badge
        timer = QtCore.QTimer(dot)
        bright = [False]
        title = [None]
        painted = [None]

        def blink():
            wanted = MENU_TITLE + (" " * 20 if _latest[0] and sys.platform != "darwin" else "")
            if running and _slept():
                stop_bridge()  # turns the dot red
                return
            if cmds.play(query=True, state=True):  # nothing is redrawn while the animation plays
                return
            bright[0] = not bright[0]
            colour = ("#35d065" if bright[0] else "#1e6b39") if running else "#e5484d"
            if painted[0] != colour:
                dot.setStyleSheet("border-radius: 4px; background: %s;" % colour)
                painted[0] = colour
            try:
                bar = found[0] or _menu_bar(window, QtWidgets)  # searched once, then remembered
                found[0] = bar
                for action in bar.actions() if bar else []:  # follow the menu across menu sets
                    if action.text().split()[:2] == ["Wrapline", "MCP"]:
                        if bar.isNativeMenuBar() is True:  # macOS top bar: mark goes in the title
                            mark = (u"\U0001F7E2" if bright[0] else u"\u26AA") if running else u"\u26AB"
                            mark += u"  \U0001F534 UPDATE" if _latest[0] else ""
                            if title[0] != mark:
                                cmds.menu(MENU, edit=True, label=u"Wrapline MCP " + mark)
                                title[0] = mark
                            dot.hide()
                            return
                        if action.text().replace("&", "") != wanted:
                            action.setText(wanted)
                        area = bar.actionGeometry(action)
                        if area.width():
                            if badge.parentWidget() != bar:
                                badge.setParent(bar)
                            badge.move(area.right() - 72, area.center().y() - 7)
                            badge.setVisible(bool(_latest[0]))
                            if dot.parentWidget() != bar:
                                dot.setParent(bar)
                            dot.move(area.right() - 11, area.center().y() - 3)
                            dot.show()
                            return
                found[0] = None
                dot.hide()
            except RuntimeError:  # Maya rebuilt the menu bar; find it again next time
                found[0] = None

        timer.timeout.connect(blink)
        timer.start(600)
        blink()
        builtins._claude_maya_dot = dot
    except Exception:  # the dot must never stop the bridge from working
        traceback.print_exc()


def stop_bridge():
    scene = cmds.file(query=True, sceneName=True)
    if (scene in _backed_up or scene in _recovered) and not cmds.file(query=True, modified=True):
        _clean_copies(finished=True)  # the main file is up to date
    builtins._claude_maya_asleep = None
    _show_dot(False)
    server = getattr(builtins, "_claude_maya_server", None)
    if server:
        try:
            server.shutdown(socket.SHUT_RDWR)  # wakes accept() so the port is freed
        except OSError:
            pass
        server.close()
        builtins._claude_maya_server = None
        print("Claude bridge stopped.")


def start_bridge():
    stop_bridge()
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name != "nt":  # allow quick restart; on Windows this would let two Mayas share the port
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind((HOST, PORT))
        server.listen(4)
    except OSError as exc:
        server.close()
        cmds.warning("Claude bridge not started: port %d is busy (another Maya open?). %s" % (PORT, exc))
        return
    builtins._claude_maya_server = server
    builtins._claude_maya_asleep = _asleep_total()
    threading.Thread(target=_serve, args=(server, _token()), daemon=True).start()
    _show_dot(True)
    scene = cmds.file(query=True, sceneName=True)
    if scene:
        _tidy(_backup_folder(scene))
    _tell_about_crash()
    print("Claude bridge listening on %s:%d" % (HOST, PORT))


MENU = "claudeBridgeMenu"
MENU_TITLE = "Wrapline MCP    "  # the spaces leave room for the status dot, clear of the next menu
START_ITEM, STOP_ITEM, CHECK_ITEM = "wraplineStartItem", "wraplineStopItem", "wraplineCheckItem"
AUTO_ITEM, AUTO_VAR = "wraplineAutoItem", "wraplineStartWithMaya"
_line_jobs = {}  # menu item name: what it runs
_ORIGIN = "WL-AEF79264803E-wrapline-maya-mcp"  # proof of origin, not used by the code
VERSION = "1.6.2"
TEST_COPY = False  # the build switches this on in copies made for testing only
CONTACT_URL = "https://wrapline.in/contact"
ISSUES_URL = "https://github.com/imajoy/wrapline-maya-mcp/issues"


LOGO = (
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAALM0lEQVR42uWbeYxU9R3AP9/fezOzs7vueiwoClhBVLBqBa8quF5UrdrGtliPpk2jtlGbNIgK"
    "jWm2G9NaxStao0k1qU1rW9YmTT3wVhSUWmmjolFADSJQwAOWvWbmvd+3f3zn8WYPYFfYzbL+ksnsvt8x3/v8PaHPoTJrAa7lIokBTr5TDw895yucqXAEnv1F"
    "ySMIw2d0IKwVxzL1PFbYyqOvNUsrwKxZGrS0GC49R28EmtTRLB5g+nw9UQLmoJwbZKhFwcegHlCG1xBwDiQ0+DTmfeC+9lbuW9YsHbMWaJAwdLsEaGpS19ws"
    "/qTZms8exK04rgmySNwF3hMjiCgyzDhfIbioCh6QIMQFOYgLvBUVuHrJPFnc2KThomaJ+iZAmfMzbtJxUsMjYY4TSh2oKl4E16e0DO/hVfFhjtB7Il/i6sU3"
    "yO97EkEqkT/pdj0oAy8EWSbFnZQQMuzhQ5VYHC7MIaUOrl08V+6sJIKgKrMuwq05iWxGeTnMMS0aIchXqgaOOMgRltq5bMk8eTixCW5WC66lReIw4tZMNdNK"
    "Iw15Y7Oo4nwJH+R4YPp8ndJykcRNTeoE4ORb9LhMltd8jEf3SH3vtzqEVQRRgVfPvI7p/AocgHPMcxlE/XZc40gRBCGICkSZar7+wnwubm4WL6feopPU8YYI"
    "VaojmwBmDojDLC4q8GZnPcc7L1wY5Mh7b/6TET4EgrgALuSY6i2c7hDOQM1Q8CUZCt6FgPA9J8IRPgbRLw8BRBC1oPjkEGWU+qGXAJFU39Qs9FAO540A40OU"
    "/BDqH86B91CMIDavQ+AgG6RzOkR6gFIbDhXnnUDkobUD8lk4sB72qbG5z9thfSt0dkFNDkIHXocmQAp3RYT7K7aBg7YuqM/DrGlw1hEwYRTky/FmZwk+2ATP"
    "vQv/fAO2dEJtVSohuxOWXntnzB/YVifGnchDphwz7uiEwEFrF5xwMMw7Bw7eb8fnr/4Ubn4S/r0a6nZCBBET5ZI3qUlgGxA+A0W+o2S63FBrRChGZUB2gPyp"
    "k+Duiw352BuQqvZd+Xfsbc09F0PjJNsbuO0jX4wMhoZag6mjZDAOigQ4MVH96oEw92w4cG9YsQF+vRDWbYZs2F0SnEAhMl1/6MdQmzMEg7J+9wQ0eZasaSvA"
    "j/5gZ+fC7pxNkD9wb7jxmzBpNKzfDLc8DcvXmmr1VxJcf613rFAVQtP5cNj+UJ2FqePh+pkGtPSxqRjBVY3dkdcK5Fdtsk9CMFVbE3vbc1WjndHzcMHWXD8T"
    "po6DmqzB1HSeESvW/oe0YX/9VxTBuH1gTH1ZbMtcO6QB6vLQVYJA7LkIdBXh0NHQeFiKmKrNLV8Htz4FH35ixx/SADecbdJVubZxkp2x+lPIZcr7MbGvy9u+"
    "SljG1MMBdbDmc5PI/vhTx4DrTMYtSQzidtSlEMGx4yATGOBq4TYbW+G6R4wIztln+Tp7tnFralRVbe+08XZWX7rt6QHLF/AEbqCxg+y0rJyOQxrSfb7MvSff"
    "gfVbYN+aFNF9qu3Zk2/bmoSrsGOvMRBYdpsEDCROyPdRV1q/JdXzSqkKHPxvS+/1+cz2vcxuCdAGryQLW7t6P5/Y0NtoJkZtwqjeEre1YOHxHkcAJ6mFl3LT"
    "QoGzjzS3lfjsJLY4dDScPcXWOJcmS6s22v97FAG8h6oM/Ocj6ChWZH0Ke1XB7LMgqujRRDHMPtPmklhCsL3LPrKzBksK3BdJovqzJhfCR5/DE28ZN71PA51T"
    "JsK3jrZgp6MIFxwN0w+1OVdeKwKPv2UuLRcOXoY4qDagOgMPLDH35iqCIFX42ekWwtbm4OdnlL1Eec452NQGDy6xMwYzM3SDWIImGxrydz+fujcp++t9a+Da"
    "s2DDVnh9dUqYxF3e/TxsaO0dYu8xBKBs2evysHA5vLgizQMCZ+HqN6bAzMnQ/Bhs7jDiBA4WrYAnlkN9df9T4qEhgH5xSbjrWcvukmflTJZfnGOR3u3PmBS0"
    "dsKdz1mFaChKQ47B78aQz8Dqz+D+RWnImhi7/essu/zL66YKf1wKH24aWEa3KyNkCEaSvDzyXzhzssX3iSp4he8cC0+9A7MXmLTUVdueISnVDbIGdC+ICtzx"
    "jGWOleeJmBR4hWI8BGI5lCpQSbxsYMHRQ6+mKpDEBhNHweXTLXx2boQRwAm0F2DKGLhiOtz7IqzcWFEdKn//4EQ4+iBb62QEESCJ7685DebMhLH7wE2Pp0ZO"
    "youygc076Z+6yVASYFsRMu7+4/V5K0mp9g1R6KzMfclxcNRB9qz5Alj6Ifzt9VQFXDlFPmYsfP942xO6vrFWtd+sy3eHpRSbfRlI+uz668pCB5s7y1WbiiJH"
    "PmNxfGuXVXCkB/LtRZjQAD+ZYefEHo7/CvzwJPP9H2/uXij1amsnNNjeSiII9hutXXDKoamrTKRlY5vBGLr+R4/9loDAmYF6c22PYEbh8lNMvzduTUNZSMva"
    "N55rHZ+kXujV4v9caLXBbnV+jLs3npuW1RPkvVpJ7cgxcOX07jAAvLHGYAzcIKhAUqNbuLyiuVkGeN8auPcSuPBrUJWFqMzNqePh/kth2sEph5OE6KWVRpDF"
    "q+DRNytUoUygaQfb3qnjy201tbMvPBZ+d4mV0XrCsfDttAY5KJ0hJ5bCzv8unH64BSthRbUX4JM2y+Rqc1ZFriykJt+b2uCyB1NrX52FP10Oo2p7rwVLidsK"
    "Nt9QWyGBksLwwntw/d/tdwcSQQ44EMqGcNvTlqmFzgCQikyuoRYmH2DIaw/kEyLdvBA+a7ezwgA+bYffPJFytHKPYmdNPsDOTjpJlchvaIXbnilnjoMaCZZd"
    "1aY2uLbFUtmkk5vovq9oeSXQJKKtau7vxRVW/Ym9ffaqgkUrbU4rOkTbrnNo37+RIH9tC2zaarANNHUecHN0W7e3YG2vOTOt97ez8f4muONZePUDc50909xA"
    "YEsXnDzBSmYTR+38zJdWmidZtyXtPg16d7hn8yMpcZ13FBw1Fhpqyp0dLLVdsQGefReefsda5Dtqeydt9JoqK5CeNRkOG23+Pqkcf9IOb30Mjy+HJatsT8/e"
    "4ZAQoPKaS1vBRG+/Whi9lxm1YpQaxFJsri3ox8WHRPzbi2bRE8OXDa1+uHGr2QzBuL6r12tkxq3qd/WWSGKtI2/IJkYsdGbkksRHB3qVRi3yjHx6ZiZIg6Pd"
    "US8IEdoQ9tqVXDcBJBAIMz2u4aiVvwbqbRI1CQNDutIQ75ZCiRnlLoeyxgXbeo27nPT4HhcfdkdFqduZu+n2uDhA2eAUXhFzH0NQgBoeQwUtM/1dJ9DiI3vl"
    "hi8NBVAshH7OddTzgka8EZhFjb8M6DuHiwt0iucfbtlPpYRjvoTbKtUjG3vFB1WIwhMvzZWVrqlJ3QH/4q+ldpaGOULVES0FioO4hCLcvC0XaGmRWD1X+JhO"
    "FyC6GzzCMOV+lK0m8EXuXXydLJu1QAMBSF4gOuW3emm2hj9HBSI8wYi6Qq+UgjyZuMCykjBj3FKKLQvwJgEXSdzYpOGSefJwsZPZYY4Qy/PjkYS8L7GqJHx7"
    "6RzpbJmCIqLbXN+iZokamzRccoPcFXVwpQuIwhyBKhF7pkpomYGaqSXjI17Tds5YOkfWVr4e3M33J0R4ea484GNO8zFvZmsIXYhLbrMynAMmLQeOSiyCZKoJ"
    "XIhEndxT9Jz28i9lTVMF8tstrSc2obFJq+J6rnLKNRIwURxoVL6uosPvZSBx4AL7Oy7ShrDQwR2L5shSoNuL4TvtLVS+cn5Ck9ZV1XE+ygUoUxXGAtXD7D2g"
    "LhHW4XhXhOeiIo+/MlfeSxmKB+nFtv8DEAFKcriTHWQAAAAASUVORK5CYII="
)


def _qt():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
        from shiboken6 import wrapInstance
    except ImportError:
        from PySide2 import QtCore, QtGui, QtWidgets
        from shiboken2 import wrapInstance
    import maya.OpenMayaUI as omui
    window = wrapInstance(int(omui.MQtUtil.mainWindow()), QtWidgets.QMainWindow)
    return QtCore, QtGui, QtWidgets, window


MENU_STYLE = """
QMenu { background: #2A2C30; border: 1px solid #42454B; border-radius: 10px; padding: 8px; color: #E3E7EE;
        font-family: "Segoe UI"; font-size: 13px; }
QMenu::item { padding: 9px 28px 9px 30px; border-radius: 6px; background: transparent; color: #E3E7EE; }
QMenu::item:selected { background: #3A3D43; color: #FFFFFF; }
QMenu::separator { height: 1px; background: #42454B; margin: 5px 8px; }
QMenu::indicator { width: 10px; height: 10px; left: 9px; border-radius: 3px; border: 1px solid #7C828D; }
QMenu::indicator:checked { background: #48D1C9; border-color: #48D1C9; }
"""


def _menu_head(menu, QtCore, QtGui, QtWidgets):
    """The top of the menu: logo, name, version, state, and a red button when an update is out."""
    Qt = QtCore.Qt

    class Head(QtWidgets.QWidget):
        def __init__(self):
            super(Head, self).__init__(menu)
            self.setStyleSheet("background: transparent;")
            body = QtWidgets.QVBoxLayout(self)
            body.setContentsMargins(10, 6, 10, 8)
            body.setSpacing(10)
            row = QtWidgets.QHBoxLayout()
            row.setSpacing(10)
            logo = QtGui.QPixmap()
            logo.loadFromData(base64.b64decode(LOGO))
            icon = QtWidgets.QLabel()
            icon.setFixedSize(32, 32)
            icon.setPixmap(logo.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            row.addWidget(icon)
            names = QtWidgets.QVBoxLayout()
            names.setSpacing(1)
            title = QtWidgets.QLabel("Wrapline MCP")
            title.setFont(_font(QtGui, 14, 600))
            title.setStyleSheet("color: #F4F6FA; font-size: 14px;")
            small = QtWidgets.QLabel("Version %s%s" % (VERSION, " test copy" if TEST_COPY else ""))
            small.setFont(_font(QtGui, 11))
            small.setStyleSheet("color: #8F96A3; font-size: 11px;")
            names.addWidget(title)
            names.addWidget(small)
            row.addLayout(names)
            row.addStretch(1)
            self.state = QtWidgets.QLabel()
            self.state.setAlignment(Qt.AlignCenter)
            self.state.setFont(_font(QtGui, 11, 600))
            self.state.setFixedHeight(22)
            row.addWidget(self.state, 0, Qt.AlignVCenter)
            body.addLayout(row)
            self.update_button = QtWidgets.QPushButton()
            self.update_button.setCursor(Qt.PointingHandCursor)
            self.update_button.setFont(_font(QtGui, 12, 600))
            self.update_button.setFixedHeight(32)
            self.update_button.setStyleSheet(
                "QPushButton { background: #E5484D; color: #FFFFFF; border: none; border-radius: 8px; font-size: 12px; }"
                "QPushButton:hover { background: #F2666A; } QPushButton:pressed { background: #C93A3F; }")
            self.update_button.clicked.connect(lambda *_: (self.window().close(), _open_update_page()))
            body.addWidget(self.update_button)
            self.setMinimumWidth(248)

        def enterEvent(self, event):
            self.parentWidget().setActiveAction(None)  # no line stays lit while the cursor is up here

        def show_state(self, on, newer):
            self.state.setText("On" if on else "Off")
            self.state.setFixedWidth(44)
            self.state.setStyleSheet("border-radius: 11px; font-size: 11px; %s" % (
                "background: #17352A; color: #4ADE80;" if on else "background: #3A3D43; color: #9AA0AA;"))
            self.update_button.setText("Update to %s" % newer if newer else "")
            self.update_button.setVisible(bool(newer))
            self.adjustSize()

    return Head()


def _mix(QtGui, start, end, part):
    one, two = QtGui.QColor(start), QtGui.QColor(end)
    return QtGui.QColor(*[int(round(a + (b - a) * part)) for a, b in
                          ((one.red(), two.red()), (one.green(), two.green()), (one.blue(), two.blue()))])


def _glide(motion, start, end):
    """Start an animation cleanly: setting new values on a used one would first send its old end value, a flicker."""
    motion.stop()
    motion.blockSignals(True)
    motion.setStartValue(float(start))
    motion.setEndValue(float(end))
    motion.setCurrentTime(0)
    motion.blockSignals(False)
    motion.start()


def _menu_line(menu, QtCore, QtGui, QtWidgets, text, press=None, read=None, write=None):
    """One line of the menu, drawn here so every line looks the same in every Maya. With read and write it has an
    on/off button; with press as well, the words run it and only the button switches."""
    Qt = QtCore.Qt

    class Row(QtWidgets.QWidget):
        def __init__(self):
            super(Row, self).__init__(menu)
            self.on, self.hover = bool(read and read()), False
            self.line = None  # this row's place in the menu
            self.place = 1.0 if self.on else 0.0  # where the knob is, 0 to 1
            self.slide = QtCore.QVariantAnimation(self)
            self.slide.setDuration(180)
            self.slide.setEasingCurve(QtCore.QEasingCurve.InOutCubic)
            self.slide.valueChanged.connect(self.moved)
            self.glow = 0.0  # how strong the highlight is, 0 to 1
            self.fade = QtCore.QVariantAnimation(self)
            self.fade.setEasingCurve(QtCore.QEasingCurve.OutCubic)
            self.fade.valueChanged.connect(self.shade)
            self.setFixedHeight(35)
            self.setMinimumWidth(248)
            self.setCursor(Qt.PointingHandCursor)
            self.setFont(_font(QtGui, 13))

        def shade(self, value):
            self.glow = float(value)
            self.update()

        def moved(self, value):
            self.place = float(value)
            self.update()

        def show_state(self, slide=False):
            if read is None:
                return
            self.on = bool(read())
            goal = 1.0 if self.on else 0.0
            self.slide.stop()
            if slide and self.place != goal:
                _glide(self.slide, self.place, goal)
            else:
                self.moved(goal)

        def light(self, action):
            """Lit only while the menu's own highlight is on this row, so two lines are never lit together."""
            lit = action is not None and action == self.line
            if lit != self.hover:
                self.hover = lit
                self.fade.stop()
                self.fade.blockSignals(True)
                self.fade.setDuration(130 if lit else 220)  # comes quickly, leaves softly
                _glide(self.fade, self.glow, 1.0 if lit else 0.0)

        def hideEvent(self, event):  # a closed menu never opens with an old highlight
            self.fade.stop()
            self.hover = False
            self.shade(0.0)

        def enterEvent(self, event):
            self.parentWidget().setActiveAction(self.line)  # asked for each time: a kept menu object can go stale
            self.light(self.line)

        def leaveEvent(self, event):
            menu = self.parentWidget()
            if menu.activeAction() == self.line:
                menu.setActiveAction(None)
            self.light(None)

        def mousePressEvent(self, event):
            event.accept()

        def mouseReleaseEvent(self, event):
            if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
                if press and (read is None or event.pos().x() < self.width() - 56):
                    self.parentWidget().close()
                    _later(press, 0)  # after the menu is gone
                else:
                    write(not self.on)
                    self.show_state(True)
            event.accept()

        def paintEvent(self, event):
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            if self.glow > 0:
                colour = QtGui.QColor("#3A3D43")
                colour.setAlphaF(min(1.0, self.glow))
                painter.setBrush(colour)
                painter.drawRoundedRect(QtCore.QRectF(self.rect()), 7, 7)
            painter.setPen(_mix(QtGui, "#E3E7EE", "#FFFFFF", self.glow))
            painter.drawText(self.rect().adjusted(34, 0, -56 if read else -8, 0), Qt.AlignVCenter | Qt.AlignLeft, text)
            if read is None:
                painter.end()
                return
            pill = QtCore.QRectF(self.width() - 46, self.height() / 2.0 - 9, 34, 18)
            painter.setPen(Qt.NoPen)
            painter.setBrush(_mix(QtGui, "#4A4E56", "#48D1C9", self.place))
            painter.drawRoundedRect(pill, 9, 9)
            painter.setPen(Qt.NoPen)
            painter.setBrush(_mix(QtGui, "#C3C9D4", "#FFFFFF", self.place))
            painter.drawEllipse(QtCore.QRectF(pill.left() + 2 + 16 * self.place, pill.top() + 2, 14, 14))
            painter.end()

    return Row()


def _style_menu():
    try:
        QtCore, QtGui, QtWidgets, window = _qt()
        bar = _menu_bar(window, QtWidgets)
        for action in bar.actions() if bar else []:
            menu = action.menu() if action.text().split()[:2] == ["Wrapline", "MCP"] else None
            if menu:
                menu.setWindowFlags(menu.windowFlags() | QtCore.Qt.FramelessWindowHint
                                    | QtCore.Qt.NoDropShadowWindowHint)
                menu.setAttribute(QtCore.Qt.WA_TranslucentBackground)
                menu.setCursor(QtCore.Qt.PointingHandCursor)
                menu.setFont(_font(QtGui, 13))
                plain = QtWidgets.QStyleFactory.create("Fusion")  # Maya's own style paints grey blocks behind the items
                if plain is not None:
                    plain.setParent(menu)  # lives exactly as long as the menu
                    menu.setStyle(plain)
                colours = menu.palette()
                colours.setColor(QtGui.QPalette.Highlight, QtGui.QColor("#3A3D43"))
                menu.setPalette(colours)
                menu.setStyleSheet(MENU_STYLE.replace('font-family: "Segoe UI"; ', "") if sys.platform == "darwin"
                                   else MENU_STYLE)
                fade = QtCore.QPropertyAnimation(menu, b"windowOpacity", menu)
                fade.setDuration(120)
                fade.setStartValue(0.0)
                fade.setEndValue(1.0)
                menu.aboutToShow.connect(fade.start)
                if sys.platform != "darwin":  # the macOS menu bar cannot hold widgets; it has a plain update item
                    head = _menu_head(menu, QtCore, QtGui, QtWidgets)
                    holder = QtWidgets.QWidgetAction(menu)
                    holder.setDefaultWidget(head)
                    first = menu.actions()[0] if menu.actions() else None
                    menu.insertAction(first, holder)
                    menu.insertSeparator(first)
                    builtins._claude_maya_head = head
                    rows, lines = [], {}
                    switches = {AUTO_ITEM: (_auto_on, _set_auto), LOCK_ITEM: (_lock_on, _set_lock), CHECK_ITEM: (_update_check_on, _update_notice)}
                    for item, job in _line_jobs.items():
                        text = cmds.menuItem(item, query=True, label=True)
                        old = [a for a in menu.actions() if a.text() == text]
                        if not old:
                            continue
                        row = _menu_line(menu, QtCore, QtGui, QtWidgets, text, job, *switches.get(item, (None, None)))
                        holder = QtWidgets.QWidgetAction(menu)
                        holder.setDefaultWidget(row)
                        row.line = holder
                        if job:
                            holder.triggered.connect(lambda *_, job=job: _later(job, 0))  # Enter on the keyboard
                        menu.hovered.connect(row.light)
                        menu.insertAction(old[0], holder)
                        cmds.menuItem(item, edit=True, visible=False)  # the drawn line takes its place
                        rows.append(row)
                        lines[item] = holder
                    builtins._claude_maya_rows = rows
                    builtins._claude_maya_lines = lines
    except Exception:  # keep Maya's plain menu if styling is not possible
        traceback.print_exc()


def _close_dialog():
    dialog = getattr(builtins, "_claude_maya_dialog", None)
    builtins._claude_maya_dialog = None
    if dialog is not None:
        try:
            dialog.close()
            dialog.deleteLater()
        except RuntimeError:  # Maya already removed it
            pass


def _font(QtGui, size, weight=400):
    """Segoe UI on Windows, the system font on macOS; smoothed so letters keep their shape."""
    if sys.platform == "darwin":
        font = QtGui.QFont()  # the application's own font
        if weight >= 600:
            font.setWeight(QtGui.QFont.DemiBold)
    else:
        font = QtGui.QFont("Segoe UI Semibold" if weight >= 600 else "Segoe UI")
        font.setHintingPreference(QtGui.QFont.PreferNoHinting)
    font.setPixelSize(size)
    font.setStyleStrategy(QtGui.QFont.PreferAntialias)
    return font


def _card(subtitle, message, buttons, on_close=None, on_top=False, alert=False):
    """Wrapline pop-up: a dark frameless card. It never blocks Maya or the bridge."""
    QtCore, QtGui, QtWidgets, window = _qt()
    Qt = QtCore.Qt

    class Button(QtWidgets.QAbstractButton):
        def __init__(self, text, kind):
            super(Button, self).__init__()
            self.setText(text)
            self.kind, self.glow = kind, 0.0
            self.setCursor(Qt.PointingHandCursor)
            self.setFont(_font(QtGui, 13, 600))
            if kind == "close":
                self.setFixedSize(24, 24)
            else:
                self.setFixedSize(max(96, self.fontMetrics().boundingRect(text).width() + 44), 36)
            self.fade = QtCore.QVariantAnimation(self)
            self.fade.setDuration(150)
            self.fade.setEasingCurve(QtCore.QEasingCurve.OutCubic)
            self.fade.valueChanged.connect(self.shade)

        def shade(self, value):
            self.glow = float(value)
            self.update()

        def animate(self, end):
            self.fade.stop()
            self.fade.setStartValue(float(self.glow))
            self.fade.setEndValue(float(end))
            self.fade.start()

        def enterEvent(self, event):
            self.animate(1.0)

        def leaveEvent(self, event):
            self.animate(0.0)

        def paintEvent(self, event):
            low, high = {"primary": ("#3D8BFF", "#5AA0FF"), "danger": ("#E5484D", "#F2666A"), "plain": ("#17181A", "#3A3D43"),
                         "close": ("#2A2C30", "#42454B")}[self.kind]
            a, b = QtGui.QColor(low), QtGui.QColor(high)
            fill = QtGui.QColor(*[int(x + (y - x) * self.glow) for x, y in
                                  ((a.red(), b.red()), (a.green(), b.green()), (a.blue(), b.blue()))])
            if self.isDown() and self.kind == "primary":
                fill = QtGui.QColor("#2F6FDB")
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(QtGui.QPen(QtGui.QColor("#42454B")) if self.kind == "plain" else Qt.NoPen)
            radius = 12 if self.kind == "close" else 8
            painter.setBrush(fill)
            painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), radius, radius)
            painter.setPen(QtGui.QColor("#FFFFFF" if self.kind in ("primary", "danger") else "#E3E7EE"))
            painter.drawText(self.rect(), Qt.AlignCenter, self.text())
            painter.end()

    def label(text, colour, size, weight=400):
        widget = QtWidgets.QLabel(text)
        widget.setFont(_font(QtGui, size, weight))
        widget.setStyleSheet("color: %s; background: transparent; font-family: '%s'; font-size: %dpx;"
                             % (colour, widget.font().family(), size))
        return widget

    class Card(QtWidgets.QDialog):
        def __init__(self):
            flags = Qt.Tool | Qt.FramelessWindowHint | (Qt.WindowStaysOnTopHint if on_top else Qt.Widget)
            super(Card, self).__init__(None if on_top and window.isMinimized() else window, flags)
            if on_top:
                self.setAttribute(Qt.WA_ShowWithoutActivating)
                self.setAttribute(Qt.WA_MacAlwaysShowToolWindow)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.grab_at, self.leaving = None, False
            outer = QtWidgets.QVBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            frame = QtWidgets.QFrame()
            frame.setObjectName("wraplineCard")
            frame.setStyleSheet("#wraplineCard { background: #2A2C30; border: 1px solid #42454B;"
                                " border-radius: 16px; }")
            outer.addWidget(frame)
            body = QtWidgets.QVBoxLayout(frame)
            body.setContentsMargins(24, 22, 22, 22)
            body.setSpacing(0)
            head = QtWidgets.QHBoxLayout()
            head.setSpacing(14)
            logo = QtGui.QPixmap()
            logo.loadFromData(base64.b64decode(LOGO))
            icon = QtWidgets.QLabel()
            icon.setPixmap(logo.scaled(40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            head.addWidget(icon)
            titles = QtWidgets.QVBoxLayout()
            titles.setSpacing(2)
            titles.addWidget(label("Wrapline MCP for Maya", "#F4F6FA", 15, 600))
            titles.addWidget(label(subtitle, "#F2666A" if alert else "#8F96A3", 12, 600 if alert else 400))
            head.addLayout(titles)
            head.addStretch(1)
            close = Button(u"✕", "close")
            close.clicked.connect(lambda *_: self.leave(on_close))
            head.addWidget(close, 0, Qt.AlignTop)
            body.addLayout(head)
            parts = "".join('<p style="line-height: 145%%; margin: 0 0 %dpx 0;">%s</p>'
                            % (10, html.escape(part).replace("\n", "<br>"))
                            for part in message.split("\n\n"))
            text = label(parts, "#C3C9D4", 13)
            text.setTextFormat(Qt.RichText)
            text.setWordWrap(True)
            text.setFixedWidth(320)
            text.setFixedHeight(text.heightForWidth(320))
            body.addSpacing(20)
            body.addWidget(text)
            body.addSpacing(12)
            row = QtWidgets.QHBoxLayout()
            row.setSpacing(10)
            row.addStretch(1)
            for name, primary, action in buttons:
                button = Button(name, "danger" if primary == "danger" else "primary" if primary else "plain")
                button.clicked.connect(lambda *_, run=action: self.leave(run))
                row.addWidget(button)
            body.addLayout(row)

        def move_and_fade(self, start, end, rise, drop, time, curve):
            self.motion = QtCore.QParallelAnimationGroup(self)
            here = self.pos()
            for prop, first, last in ((b"windowOpacity", start, end),
                                      (b"pos", here + QtCore.QPoint(0, rise), here + QtCore.QPoint(0, drop))):
                step = QtCore.QPropertyAnimation(self, prop)
                step.setDuration(time)
                step.setEasingCurve(curve)
                step.setStartValue(first)
                step.setEndValue(last)
                self.motion.addAnimation(step)
            self.motion.start()

        def appear(self):
            self.adjustSize()
            self.setFixedSize(self.sizeHint())
            place = window.frameGeometry()
            if on_top and window.isMinimized():
                screen = QtGui.QGuiApplication.primaryScreen()
                place = screen.availableGeometry() if screen else place
            self.move(place.center() - self.rect().center())
            self.setWindowOpacity(0.0)
            self.show()
            self.move_and_fade(0.0, 1.0, 18, 0, 280, QtCore.QEasingCurve.OutCubic)

        def leave(self, run=None):
            if self.leaving:
                return
            self.leaving = True
            self.move_and_fade(1.0, 0.0, 0, 14, 190, QtCore.QEasingCurve.InCubic)
            self.motion.finished.connect(self.close)
            if run:
                run()

        def keyPressEvent(self, event):
            pass  # Esc and Enter must not close it

        def mousePressEvent(self, event):
            if event.button() == Qt.LeftButton and event.pos().y() < 70:
                self.grab_at = _screen_pos(event) - self.pos()

        def mouseMoveEvent(self, event):
            if self.grab_at is not None:
                self.move(_screen_pos(event) - self.grab_at)

        def mouseReleaseEvent(self, event):
            self.grab_at = None

    return Card()


def _screen_pos(event):
    return event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()


def _dialog(subtitle, message, buttons, on_close=None, on_top=False, alert=False, question=False):
    """Show a Wrapline pop-up. buttons: (name, look, action or None); look is False, True (blue) or "danger" (red).
    on_top: above other programs, with a flash in the taskbar, for a question that is waiting for the person."""
    if not question and _delete_state.get("state") == "waiting" and getattr(builtins, "_claude_maya_dialog", None) is not None:
        return  # a delete question is open: nothing else may cover or replace it
    _close_dialog()
    try:
        card = _card(subtitle, message, buttons, on_close, on_top, alert)
        card.appear()
        builtins._claude_maya_dialog = card
        if on_top:
            QtWidgets.QApplication.alert(_qt()[3], 0)
            QtWidgets.QApplication.beep()
    except Exception:  # fall back to Maya's own pop-up
        traceback.print_exc()
        names = [b[0] for b in buttons]
        choice = cmds.confirmDialog(title="Wrapline MCP for Maya", message=message, button=names,
                                    dismissString=names[0])
        for name, _, action in buttons:
            if name == choice and action:
                action()


def _report_problem():
    """Open the contact page or GitHub. Nothing is sent until the person sends it."""
    _dialog("Report a problem",
            "Tell us what you did and what happened.\n\nMaya %s, version %s" % (cmds.about(version=True), VERSION),
            [("Close", False, None), ("GitHub", False, lambda: webbrowser.open(ISSUES_URL)),
             ("Contact", True, lambda: webbrowser.open(CONTACT_URL))])


# --- Update notice: reads one small public version file from GitHub, when Maya opens, sends nothing about the person ---
UPDATE_VAR = "wraplineUpdateCheck"
UPDATE_URL = "https://raw.githubusercontent.com/imajoy/wrapline-maya-mcp/main/version.json"
UPDATE_API = "https://api.github.com/repos/imajoy/wrapline-maya-mcp/contents/version.json"  # the same file, for networks that block the first address
RELEASE_URL = "https://wrapline.in/maya-mcp#download"  # the Download section of the MCP page on the Wrapline site
UPDATE_ITEM = "wraplineUpdateItem"
_latest = [None]  # newer version number found, or None


def _update_check_on():
    """On unless the person switched it off with the button beside Check for updates."""
    return not cmds.optionVar(exists=UPDATE_VAR) or bool(cmds.optionVar(query=UPDATE_VAR))


def _version_tuple(text):
    return tuple(int(x) for x in re.findall(r"\d+", str(text))[:3])


def _is_newer(found):
    """A test copy also counts the final release of the same number as newer."""
    return _version_tuple(found) > _version_tuple(VERSION) or (TEST_COPY and _version_tuple(found) == _version_tuple(VERSION))


_update_told = [False]


def _known_update():
    """A newer version seen earlier on this computer, so the red mark is there at once when Maya opens, also offline."""
    found = cmds.optionVar(query="wraplineLatest") if cmds.optionVar(exists="wraplineLatest") else ""
    return found if found and _update_check_on() and _is_newer(found) else None


def _open_update_page():
    webbrowser.open(RELEASE_URL)


def _show_update(found, ask=False):
    """On Maya's main thread: the red mark in the menu, and a pop-up once each time Maya is opened."""
    try:
        _latest[0] = found
        cmds.optionVar(stringValue=("wraplineLatest", found))
        if cmds.menuItem(UPDATE_ITEM, exists=True):
            cmds.menuItem(UPDATE_ITEM, edit=True, label="Update to %s" % found, visible=sys.platform == "darwin")
        if ask or not _update_told[0]:
            _update_told[0] = True
            _dialog("Update available", "Version %s is out. You have %s%s." % (found, VERSION, " (test copy)" if TEST_COPY else ""),
                    [("Later", False, None), ("Update", "danger", _open_update_page)], alert=True)
    except Exception:
        traceback.print_exc()


def _check_update(ask=False, second=False):
    """Each time Maya opens, or when the person asks. Asks the system's own curl program (a separate process, not a Python thread) and polls it
    with a Qt timer on Maya's main thread. Nothing blocks and nothing runs in the background inside Maya; it never
    fails loudly: offline, blocked or no curl means no notice."""
    try:
        if not ask and not _update_check_on():
            return
        curl = shutil.which("curl") or shutil.which("curl.exe")
        if not curl:
            return
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen([curl, "-s", "-f", "-L", "-m", "8", "-H", "accept: application/vnd.github.raw+json", "-A", "wrapline-maya-mcp", UPDATE_API if second else UPDATE_URL], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                stdin=subprocess.DEVNULL, creationflags=flags)
        try:
            from PySide2 import QtCore
        except Exception:
            from PySide6 import QtCore
        started = time.time()

        def poll():
            try:
                if proc.poll() is None:
                    if time.time() - started > 11:
                        proc.kill()
                        if not second:
                            _check_update(ask, True)
                        elif ask:
                            _dialog("Check for updates", "Could not check right now. Is this computer online?", [("OK", True, None)])
                        return
                    QtCore.QTimer.singleShot(700, poll)
                    return
                found = ""
                try:
                    found = str(json.loads(proc.stdout.read().decode("utf-8")).get("version", ""))
                except Exception:
                    found = ""
                if not found and not second:
                    _check_update(ask, True)
                    return
                if found and _is_newer(found):
                    _show_update(found, ask)
                elif found:
                    _latest[0] = None
                    cmds.optionVar(remove="wraplineLatest")
                    if ask:
                        _dialog("Check for updates", "You have the newest version, %s." % VERSION, [("OK", True, None)])
                elif ask:
                    _dialog("Check for updates", "Could not check right now. Is this computer online?", [("OK", True, None)])
            except Exception:
                pass

        QtCore.QTimer.singleShot(700, poll)
    except Exception:
        pass


def _about():
    _dialog("Version %s" % VERSION,
            "Connects Maya to your AI assistant, Claude or ChatGPT.\n\nFor Maya 2022 or newer. Not made by Autodesk.",
            [("Close", True, None)])


def _uninstall():
    """Ask first, then take the bridge out of this Maya."""
    _dialog("Remove from Maya",
            "Remove the Wrapline MCP menu and bridge from Maya %s?\n\n"
            "Your scenes and backups stay." % cmds.about(version=True),
            [("Cancel", False, None), ("Remove", True, lambda: maya.utils.executeDeferred(_start_removal))])


def _start_removal():
    """Run the removal from a fresh copy of this code, so it survives unloading the plug-in."""
    path = cmds.pluginInfo("claude_bridge.py", query=True, path=True)
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    fresh = {"__name__": "wrapline_remove"}
    exec(compile(source, "wrapline_remove", "exec"), fresh)
    fresh["_remove_files"](path)


def _remove_files(path):
    try:
        cmds.pluginInfo(path, edit=True, autoload=False)
        cmds.unloadPlugin("claude_bridge.py", force=True)
        cmds.pluginInfo(savePluginPrefs=True)
        os.remove(path)
        cache = os.path.join(os.path.dirname(path), "__pycache__")
        for compiled in glob.glob(os.path.join(cache, "claude_bridge.*.pyc")):
            os.remove(compiled)
        setup_file = os.path.join(cmds.internalVar(userScriptDir=True), "userSetup.py")
        if os.path.exists(setup_file):  # the one-click setup added a small start-up line; take it out too
            with open(setup_file, encoding="utf-8") as handle:
                text = handle.read()
            cleaned = re.sub(r"# >>> Wrapline MCP for Maya.*?# <<< Wrapline MCP for Maya <<<\r?\n?", "", text, flags=re.S)
            if cleaned != text:
                with open(setup_file, "w", encoding="utf-8", newline="") as handle:
                    handle.write(cleaned)
        if cmds.optionVar(exists=LOCK_VAR):
            cmds.optionVar(remove=LOCK_VAR)
        others = os.path.join(cmds.internalVar(userAppDir=True), "*", "plug-ins", "claude_bridge.py")
        if not glob.glob(others):  # no other Maya version still uses these
            for leftover in (TOKEN_FILE, PLAN_FILE):
                if os.path.exists(leftover):
                    os.remove(leftover)
    except Exception as exc:
        traceback.print_exc()
        _dialog("Remove from Maya", "Could not remove it:\n%s" % exc, [("Close", True, None)])
        return
    _dialog("Removed from Maya",
            "To finish, uninstall it in the Claude desktop app.\n\nSettings > Extensions",
            [("Done", True, None)])


def _remove_menu():
    builtins._claude_maya_head = None
    builtins._claude_maya_rows = None
    builtins._claude_maya_lines = None
    if cmds.menu(MENU, exists=True):
        cmds.deleteUI(MENU)


def _bridge_on():
    return getattr(builtins, "_claude_maya_server", None) is not None


def _add_menu():
    _remove_menu()
    window = maya.mel.eval("$claudeTmp = $gMainWindow")
    cmds.menu(MENU, label=MENU_TITLE, parent=window, tearOff=False, postMenuCommand=lambda *_: _refresh_menu())
    cmds.menuItem(UPDATE_ITEM, label="Update to %s" % _latest[0], visible=bool(_latest[0]) and sys.platform == "darwin",
                  command=lambda *_: _open_update_page())
    _line_jobs.clear()

    def line(item, label, job):
        cmds.menuItem(item, label=label, command=lambda *_: job())
        _line_jobs[item] = job
    line(START_ITEM, "Start bridge", start_bridge)
    line(STOP_ITEM, "Stop bridge", stop_bridge)
    cmds.menuItem(AUTO_ITEM, label="Start with Maya", checkBox=_auto_on(), command=lambda on, *_: _set_auto(on))
    _line_jobs[AUTO_ITEM] = None
    cmds.menuItem(divider=True)
    cmds.menuItem(LOCK_ITEM, label="Safety for bones and skin", checkBox=_lock_on(),
                  command=lambda on, *_: _set_lock(on))
    _line_jobs[LOCK_ITEM] = None  # only a switch
    cmds.menuItem(divider=True)
    line(CHECK_ITEM, "Check for updates", lambda: _check_update(True))
    cmds.menuItem(divider=True)
    line("wraplineAboutItem", "About", _about)
    line("wraplineReportItem", "Report a problem", _report_problem)
    line("wraplineRemoveItem", "Remove from Maya...", _uninstall)
    _style_menu()
    _refresh_menu()


def _auto_on():
    """Start with Maya: off until the person switches it on."""
    return bool(cmds.optionVar(exists=AUTO_VAR) and cmds.optionVar(query=AUTO_VAR))


def _set_auto(on):
    cmds.optionVar(intValue=(AUTO_VAR, int(bool(on))))


def _start_with_maya():
    if _auto_on() and not _bridge_on():
        start_bridge()


def _update_notice(on):
    cmds.optionVar(intValue=(UPDATE_VAR, int(on)))
    if on:
        _check_update()
    else:
        _latest[0] = None


def _refresh_menu():
    """Before the menu opens: only the button that makes sense, the real state and any update."""
    try:
        on = _bridge_on()
        lines = getattr(builtins, "_claude_maya_lines", None) or {}
        for item, shown in ((START_ITEM, not on), (STOP_ITEM, on)):
            if item in lines:
                lines[item].setVisible(shown)
                lines[item].defaultWidget().setVisible(shown)  # else its words stay behind under the other line
            else:
                cmds.menuItem(item, edit=True, visible=shown)
        head = getattr(builtins, "_claude_maya_head", None)
        if head is not None:
            head.show_state(on, _latest[0])
        for row in getattr(builtins, "_claude_maya_rows", None) or []:
            row.show_state()
    except Exception:
        pass


def maya_useNewAPI():
    pass


# aTools "Animation Crash Recovery" asks "You have newer animation. Do you want to load?" - the answer is always Maybe Later.
_popup_timer = [None]
POPUP_ANSWERS = (("animation crash recovery", "maybe later"),)


def _answer_popups():
    try:
        if cmds.play(query=True, state=True):  # keep playback smooth
            return
        for w in QtWidgets.QApplication.topLevelWidgets():
            if not w.isVisible():
                continue
            title = (w.windowTitle() or "").lower()
            for needle, label in POPUP_ANSWERS:
                if needle in title:
                    for b in w.findChildren(QtWidgets.QAbstractButton):
                        if b.isEnabled() and b.text().strip().lower() == label:
                            b.click()
                            break
    except Exception:
        pass


def _popup_watch_start():
    if QtWidgets is None or _popup_timer[0] is not None:
        return
    timer = QtCore.QTimer()
    timer.setInterval(1500)
    timer.timeout.connect(_answer_popups)
    timer.start()
    _popup_timer[0] = timer


def _popup_watch_stop():
    if _popup_timer[0] is not None:
        try:
            _popup_timer[0].stop()
        except Exception:
            pass
        _popup_timer[0] = None


def initializePlugin(plugin):
    om.MFnPlugin(plugin, "Wrapline", VERSION)
    if cmds.about(batch=True):
        return
    _set_lock(True)  # Safety is on again every time Maya opens
    _install_file_guard()
    _show_dot(False)  # off every time Maya opens; the person starts it from the menu
    maya.utils.executeDeferred(_add_menu)
    maya.utils.executeDeferred(_popup_watch_start)
    _later(_start_with_maya, 3.0)  # only when the person switched it on
    _latest[0] = _known_update()
    _later(_check_update, 8.0)  # after start-up, so it never slows Maya opening


def uninitializePlugin(plugin):
    _popup_watch_stop()
    stop_bridge()
    _unwatch_saves()
    _hide_dot()
    _close_dialog()
    if not cmds.about(batch=True):
        _remove_menu()
