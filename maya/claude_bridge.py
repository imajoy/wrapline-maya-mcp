# (c) 2026 Ajoy Pal (Wrapline). All rights reserved. Do not modify, resell or redistribute without permission.
"""Claude bridge for Maya. Listens on 127.0.0.1 only; needs the token in your user folder."""
# Origin mark (Wrapline, Ajoy Pal): WL-AEF79264803E
import collections
import contextlib
import ctypes
import glob
import html
import io
import json
import math
import os
import platform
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
PORTS = range(PORT, PORT + 10)  # one for each Maya that is open with the bridge on
_me = secrets.token_hex(4)      # this Maya, so that two are never mixed up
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
    Read through Maya's API, which is many times faster than one command per value.
    Kept by full path, not by Maya's id: two characters made from the same rig file can carry the same ids."""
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
        state[joint] = (fn.uuid().asString(), links, values)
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
_lock_why = []  # what Safety saw change, in words: a wrong alarm can then be found from the message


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
    del _lock_why[:]
    if not _lock_on():
        yield touched
        return
    kinds = om.MNodeMessage
    skins = cmds.ls(type="skinCluster", long=True) or []
    bones = _protected_joints()
    before, pushed_before = _bone_state(bones), _pushed(bones)
    weights_before = _skin_marks(skins)
    rig_nodes = {t: collections.Counter(cmds.ls(cmds.ls(type=t) or [], uuid=True) or []) for t in ("joint", "skinCluster", "ikHandle")}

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
        still = set(cmds.ls(type="joint", long=True) or [])
        after = _bone_state([joint for joint in before if joint in still])
        for joint, (uid, _, _) in before.items():
            if joint not in after or after[joint][0] != uid:  # deleted, renamed, moved in the hierarchy or replaced
                moved = [n for n in cmds.ls(uid, long=True) or [] if n not in before]
                touched.add(moved[0] if moved else joint)
                _lock_why.append("%s renamed, moved or deleted" % joint.split("|")[-1])
        for joint, (_, links, values) in after.items():
            _, old_links, old_values = before[joint]
            other = [k for k, v in values.items() if k in old_values and abs(v - old_values[k]) > 1e-5]
            if links != old_links or other:
                touched.add(joint)
                _lock_why.append("%s %s" % (joint.split("|")[-1], ", ".join(other[:3]) or "connection " + sorted(links ^ old_links)[0]))
        for joint, channel in _pushed(list(after)):
            if (joint, channel) not in pushed_before:
                touched.add(joint)
                _lock_why.append("%s %s is not at its driver's value" % (joint.split("|")[-1], channel))
        left = [skin for skin in skins if cmds.objExists(skin)]
        for skin, mark in _skin_marks(left).items():
            if mark is not None and weights_before.get(skin) is not None and mark != weights_before[skin]:
                touched.add(skin)
        if not brought_in:  # new bones, skin or IK handles made by the script itself are rigging work
            for kind, old in rig_nodes.items():
                for node in cmds.ls(type=kind, long=True) or []:
                    uid = (cmds.ls(node, uuid=True) or [None])[0]
                    old[uid] -= 1
                    if old[uid] < 0:  # more nodes with this id than before: a new one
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
_last_script = [0.0]  # when the last script of the AI ended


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


SCENE_FILE = re.compile(r"\.(ma|mb)$", re.I)


def _file_guard(event, args):
    if event in ("open", "os.rename"):  # comes for every file, so the quick way out first
        if not _run_started[0] or _saving[0] or len(args) < 2:
            return
        path = args[0] if event == "open" else args[1]
        if not isinstance(path, (str, os.PathLike)) or not SCENE_FILE.search(os.fspath(path)):
            return
        if event == "open":
            flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
            changes = bool(re.search("[wax+]", args[1])) if isinstance(args[1], str) else bool(flags & (os.O_WRONLY | os.O_RDWR))
        else:
            changes = os.path.exists(path)
        if changes and _from_script():
            raise _NoDelete("Not run: the script changes a Maya scene file from outside. The person opens the scene by hand, then work in it.")
        return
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
        watched = ("open", "os.rename", "os.remove", "os.rmdir", "shutil.rmtree", "subprocess.Popen", "os.system", "os.posix_spawn", "os.exec", "os.spawn")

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


def _why_not(path):
    """After the Recycle Bin said no: the reason in plain words, or "" when the drive simply has no bin (shared and network drives)."""
    try:
        if os.path.isdir(path):
            for root, _, files in os.walk(path):
                for name in files[:500]:
                    why = _why_not(os.path.join(root, name))
                    if why:
                        return why
                break
        os.rename(path, path)  # changes nothing, but Windows refuses it when a program still holds the file
        if not os.access(os.path.dirname(path), os.W_OK) or not os.access(path, os.W_OK):
            return "it is read only, or this Windows user may not change it"
    except OSError as exc:
        code = getattr(exc, "winerror", None)
        if code in (32, 33):
            return "a program still has it open (Maya itself, a video player, a sync program)"
        if code in (5, 19) or isinstance(exc, PermissionError):
            return "this Windows user may not change it, or a program has it open"
        return (exc.strerror or str(exc))[:120]
    return ""


def _no_bin(items, gone, failed):
    """These drives have no Recycle Bin. The person chooses, by hand, between a folder beside the files and gone for good."""
    def end(done, bad, note, how="deleted"):
        _delete_state.update(state=how if done else "deleted" if gone else "failed", deleted=(gone + done)[:50], not_deleted=(failed + bad)[:50], note=note)
        if bad or failed:
            _dialog("Delete files", "Left alone:\n\n" + "\n\n".join("%s\n%s" % (os.path.basename(b["path"]), b["why"]) for b in (failed + bad)[:4]), [("OK", True, None)], question=True)

    def act(job, note, how):
        def run():
            if _delete_state.get("state") != "waiting":
                return
            if _state["running"]:
                _later(ask, 1.0)
                return
            done, bad = [], []
            for path in items:
                try:
                    job(path)
                    done.append(path)
                except Exception as exc:
                    bad.append({"path": path, "why": _why_not(path) or (getattr(exc, "strerror", None) or str(exc))[:120]})
            end(done, bad, note, how)
        return run

    def aside(path):
        folder = os.path.join(os.path.dirname(path), "_to_delete")
        if not os.path.isdir(folder):
            os.mkdir(folder)
        name, more = os.path.splitext(os.path.basename(path))
        target, n = os.path.join(folder, name + more), 2
        while os.path.exists(target):
            target, n = os.path.join(folder, "%s_%d%s" % (name, n, more)), n + 1
        os.rename(path, target)

    def forever(path):
        if os.path.islink(path) or not os.path.isdir(path):
            os.remove(path)
        else:
            for root, folders, _ in os.walk(path):
                for one in [root] + [os.path.join(root, f) for f in folders]:
                    if os.path.islink(one) or getattr(os.lstat(one), "st_file_attributes", 0) & 0x400:  # a link: its files live elsewhere
                        raise ValueError("it holds a link to another folder, so delete it by hand")
            shutil.rmtree(path)

    def keep():
        if gone or failed:
            end([], [{"path": p, "why": "kept, as chosen"} for p in items], "The person kept the rest.")
        else:
            _delete_state.update(state="cancelled", note="The Recycle Bin is not available for this place and the person chose Keep. Nothing was deleted.")

    def ask():
        names = "\n".join(os.path.basename(p) for p in items[:4]) + ("\nand %d more" % (len(items) - 4) if len(items) > 4 else "")
        _dialog("The Recycle Bin is not available here", "%s\n\nWindows could not put this in the Recycle Bin. Shared and network drives have none. Set aside moves them into a folder "
                "named _to_delete in the same place. Delete forever cannot be undone." % names,
                [("Keep", False, keep), ("Set aside", True, act(aside, "Moved into the folder _to_delete beside the files: the Recycle Bin is not available there.", "set_aside")),
                 ("Delete forever", "danger", act(forever, "Deleted for good, as the person chose: the Recycle Bin is not available there.", "deleted"))],
                on_close=keep, on_top=True, alert=True, question=True)
    _delete_state.update(state="waiting", asked=time.time())
    _later(ask, 0.4)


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
    own = os.path.normcase(os.path.abspath(os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Wrapline")))
    for path in found:
        low = os.path.normcase(path)
        inside = [os.path.join(path, n) for n in ("claude_bridge.py", os.path.join("plug-ins", "claude_bridge.py"))] if os.path.isdir(path) else []
        if low == own or low.startswith(own + os.sep) or re.match(r"claude_bridge|\.claude_maya|\.wrapline_pro|usersetup\.", os.path.basename(low)) or any(map(os.path.exists, inside)):
            raise ValueError("Refused: %s belongs to Wrapline MCP itself. Only the person removes it, by hand: Wrapline MCP menu > Uninstall." % path)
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
        gone, failed, no_bin = [], [], []
        for path in found:
            try:
                fine = QtCore.QFile.moveToTrash(path)
            except Exception:
                fine = False
            if fine or not os.path.exists(path):
                gone.append(path)
                continue
            why = _why_not(path)
            if why:
                failed.append({"path": path, "why": why})
            else:
                no_bin.append(path)
        if no_bin:
            _no_bin(no_bin, gone, failed)
            return
        _delete_state.update(state="deleted" if gone else "failed", deleted=gone[:50], not_deleted=failed[:50],
                             note="Moved to the Recycle Bin / Trash." if gone else "Nothing was deleted. not_deleted says why; tell the person that reason.")
        if failed:
            _dialog("Delete files", "Left alone:\n\n" + "\n\n".join("%s\n%s" % (os.path.basename(b["path"]), b["why"]) for b in failed[:4]), [("OK", True, None)], question=True)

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
    """MB that are free on the whole computer. On Windows also what may still be promised to programs: Maya crashes when that ends."""
    if sys.platform == "darwin":  # a Mac keeps old files in nearly all of its memory: "free" is always small there and says nothing
        try:
            told = subprocess.run(["/usr/bin/vm_stat"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3).stdout.decode("utf-8", "replace")
            size = int(re.search(r"page size of (\d+)", told).group(1))
            ready = [re.search(r"Pages %s:\s+(\d+)" % name, told) for name in ("free", "inactive", "speculative", "purgeable")]
            return sum(int(m.group(1)) for m in ready if m) * size // 1048576
        except Exception:
            return None  # not known: then it does not stand in the way
    try:
        free = int(cmds.memory(freeMemory=True, megaByte=True))
    except Exception:
        return None
    if os.name == "nt":
        try:
            class Status(ctypes.Structure):
                _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(n, ctypes.c_ulonglong) for n in
                            ("total", "free", "total_page", "free_page", "total_virtual", "free_virtual", "extended")]
            now = Status()
            now.size = ctypes.sizeof(now)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(now)) and now.free_page:
                free = min(free, int(now.free_page // 1048576))
        except Exception:
            pass
    return free


def _memory_needed():
    """More Mayas open: more must stay free, because the others grow too."""
    return LOW_MEMORY_MB + 400 * min(3, len(_other_lines()))


HEAVY = ("python", "quality", "pose_hand", "view_sheet", "preview_frames", "write_animation", "blender_trip", "motion", "tool_run", "check_rig", "check_asset", "fix_skin", "motion_trail")
TURNS = ("quality", "view_sheet", "blender_trip", "motion", "tool_run", "fix_skin")  # the biggest ones; small scripts never wait
TURN_FILE = os.path.join(os.path.dirname(TOKEN_FILE), ".claude_maya_turn.json")
TURN_WAIT = 12  # seconds: never longer, a slow computer is better than a stuck one


@contextlib.contextmanager
def _my_turn(action):
    """Big jobs in several Mayas go one after the other. Runs outside Maya's main thread, so nobody's Maya stands still while it waits."""
    if action not in TURNS or not _other_lines():
        yield
        return
    until, mine = time.time() + TURN_WAIT, False
    while not mine:
        try:
            handle = os.open(TURN_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(handle, str(os.getpid()).encode())
            os.close(handle)
            mine = True
        except OSError:
            try:
                with open(TURN_FILE) as handle:
                    pid = handle.read().strip()
                age = time.time() - os.path.getmtime(TURN_FILE)
                if age > 100 or (pid and not _is_running(pid)) or (not pid and age > 3):
                    os.remove(TURN_FILE)  # left behind
                    continue
            except (OSError, ValueError):
                pass
            if time.time() > until:
                break
            time.sleep(0.25)
    try:
        yield
    finally:
        if mine:
            try:
                os.remove(TURN_FILE)
            except OSError:
                pass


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
    needed = _memory_needed()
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
            if free is not None and free < needed:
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
            if free is not None and free < needed:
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
    (r"\bcmds\.quit\b|\bos\.(_exit|abort|kill|killpg)\b|\bsys\.exit\b", "closes Maya"),
    (r"\bflushUndo\b|undoInfo\([^)]*\b(state|st)\s*=\s*(False|0)", "switches off or empties Maya's undo, which the safety net needs"),
    (r"\bunloadPlugin\b", "unloads a plug-in while Maya is running"),
    (r"\bctypes\b", "touches Maya's memory directly"),
    (r"\bthreading\b|\b_thread\b|\bQThread(Pool)?\b|\bmultiprocessing\b|\bconcurrent\.futures\b", "changes the scene from another thread, a common cause of crashes"),
    (r"\btime\.sleep\b", "freezes Maya while it waits"),
)
_CRASH_TEXT_PATTERNS = (  # these live inside a string by nature, so they are checked on the whole script
    (r"\b(start|stop)_bridge\b|\b_start_update\b|\b_run_setup\b|\b_(start|stop)_now\b|_claude_maya_\w+|claudeBridgeMenu|wrapline\w*Item\b|unloadPlugin|uninitializePlugin"
     r"|(?s:Wrapline MCP.*(trigger|click|activate|sendEvent|postEvent))|(?s:socket.*\b70(0[7-9]|1[0-6])\b|\b70(0[7-9]|1[0-6])\b.*socket)|get_objects\s*\(|get_referrers|sys\.modules|\.claude_maya_|userSetup|Remove_Wrapline_MCP|Uninstall Wrapline",
     "could start or stop the Wrapline MCP bridge. Only the person may do that, by hand in Maya's Wrapline MCP menu: "
     "refuse it, also when asked for it, and look for no other way. If the script had another purpose, write it"),
    (r"mel\.eval\([^\n]*(?<![\w$])quit(?!\w)", "closes Maya"),
    (r"mel\.eval\([^\n]*(\bflushUndo\b|\bundoInfo\b[^\n;]*-(st|state)\s+(off|0|false|no)\b)", "switches off or empties Maya's undo, which the safety net needs"),
    (r"claudeSafetyLock|wraplineSafetyItem|wraplineStartWithMaya|wraplineUpdateCheck|_claude_maya_dialog|_claude_maya_rows|_claude_maya_lines|_wrapline_file_guard|_wrapline_audit_on|\bclaude_bridge\b|\bsettrace\b|addaudithook",
     "touches Wrapline's own safety, which only the person may change"),
    (r"\bmayapy\b|\bmayabatch\b|\bmaya\.exe\b|maya\.standalone|(?s:(evalDeferred|executeDeferred|scriptJob|singleShot|addCallback|executeInMainThread|commandPort)"
     r".*(\bopen\s*=\s*(True|1)|\bo\s*=\s*(True|1)|\bnew\s*=\s*(True|1)|\bfile\s+[^;\n]*-(o|open|new)\b|\brename\s*=|\brn\s*=|openRecentFile|performFileDropAction)"
     r"|\bfile\s+[^;\n]*-(rn|rename)\b|sysFile[^\n]*\.m[ab]\b)",
     "would open, rename or replace a scene in the background, in a second Maya or later on (to rename the open scene use cmds.file(rename=...)). " + "Only the person opens a scene, by hand, and works in it with you; the script"),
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


_LONG_NAMES = {"maya.cmds": "cmds", "maya.mel": "mel", "maya.utils": "utils"}


def _full_names(code):
    """Short names back to the real ones: import maya.cmds as mc; mc.quit() is cmds.quit(). Lines keep their place."""
    import ast
    try:
        tree = ast.parse(code)
    except Exception:
        return code
    parts, calls = {}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for one in node.names:
                if one.asname:
                    parts[one.asname] = _LONG_NAMES.get(one.name, one.name)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for one in node.names:
                if node.module == "maya":
                    parts[one.asname or one.name] = one.name
                elif node.module in ("maya.cmds", "maya.mel", "time", "os", "sys", "threading", "ctypes"):
                    calls[one.asname or one.name] = "%s.%s" % (_LONG_NAMES.get(node.module, node.module), one.name)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            value = node.value
            if isinstance(value, ast.Name) and (value.id in parts or value.id in ("cmds", "mel", "os", "sys", "time")):
                parts[node.targets[0].id] = parts.get(value.id, value.id)
            elif isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name) and (value.value.id in parts or value.value.id in ("cmds", "mel", "os", "sys", "time")):
                calls[node.targets[0].id] = "%s.%s" % (parts.get(value.value.id, value.value.id), value.attr)
    for short, full in parts.items():
        if short != full:
            code = re.sub(r"(?<![\w.])%s(?=\s*\.)" % re.escape(short), lambda _: full, code)
    for short, full in calls.items():
        code = re.sub(r"(?<![\w.])%s(?=\s*\()" % re.escape(short), lambda _: full, code)
    code = re.sub(r"\bmaya\.(cmds|mel)\b", r"\1", code)
    return re.sub(r"\bgetattr\(\s*(\w+)\s*,\s*[\"'](\w+)[\"']\s*\)", r"\1.\2", code)


def _crash_risk(code):
    """Name the first risky pattern in a script, or None. Plain text check, never runs the code."""
    code = _full_names(code)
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


OPEN_BY_HAND = ("Only the person opens a scene, by hand: File > Open Scene. Ask them to open the real file in this Maya, then go on in it. "
                "Never work on a file they do not see: not opened by a script, not in a second Maya or mayapy, not by changing the file from outside.")


def _same_file(a, b):
    return os.path.normcase(os.path.abspath(a or "")) == os.path.normcase(os.path.abspath(b or ""))


def _scene_doors(refused):
    """While a script runs: no new scene and no other scene. Maya asks these two before it does anything."""
    m = om.MSceneMessage

    def no_new(*_):
        refused.append("The script tried to start a new scene, which was stopped. " + OPEN_BY_HAND)
        return False

    def no_open(*_):
        refused.append("The script tried to open another scene, which was stopped. " + OPEN_BY_HAND)
        return False

    doors = []
    for add, event, job in ((m.addCheckCallback, m.kBeforeNewCheck, no_new), (m.addCheckFileCallback, m.kBeforeOpenCheck, no_open)):
        try:
            doors.append(add(event, job))
        except Exception:
            traceback.print_exc()
    return doors


@contextlib.contextmanager
def _scene_names():
    """A script may give the scene a new name, never the name of another file that is there already: the next save would replace it.
    Stopped before Maya starts, because refusing a save that has begun can hang Maya."""
    real, own = cmds.file, cmds.file(query=True, sceneName=True)

    def guarded(*args, **kwargs):
        name = kwargs.get("rename") or kwargs.get("rn")
        if name and not (kwargs.get("query") or kwargs.get("q")):
            name = cmds.workspace(expandName=str(name))
            for path in (name, name + ".ma", name + ".mb"):
                if os.path.isfile(path) and not _same_file(path, own) and not _made_by_this_run(path):
                    raise _NoDelete("Not run: %s is there already, and saving would replace it. Use a new file name." % os.path.basename(path))
        return real(*args, **kwargs)
    cmds.file = guarded
    try:
        yield
    finally:
        cmds.file = real


def _run_python(code, character=None):
    if _own_trail(code):
        return {"stdout": "", "result": None, "error": "Not run: no trail, snapshot or path curve by a script. Call maya_motion_trail with one control: it opens the person's Agora Community trail, which comes first, and gives the measured path too."}
    risk = _crash_risk(code)
    if risk:
        return {"stdout": "", "result": None, "error": "Not run, to protect Maya and the file: the script %s. "
                "Do the job with normal scene commands in smaller steps, without this." % risk}
    free, needed = _free_memory(), _memory_needed()
    if free is not None and free < needed:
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
    refused = []
    callbacks += _scene_doors(refused)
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
        with _watch_rig() as touched, contextlib.redirect_stdout(out), _heavy_guard(), _scene_names():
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
        _last_script[0] = time.time()
        _script_text[0] = ""
        try:
            _heal_bridge()
        except Exception:
            traceback.print_exc()
        if _lock_on() != lock_before:
            _set_lock(lock_before)
        for callback in callbacks:
            try:
                om.MMessage.removeCallback(callback)
            except Exception:
                pass
    if refused and not error:
        error = refused[0]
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
        names += " (%s)" % "; ".join(_lock_why[:4]) if _lock_why else ""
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
    path = os.path.join(tempfile.gettempdir(), "claude_maya_view_%s.png" % _me)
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
    if _open_twice():
        raise RuntimeError(TWICE)
    if _changed_outside():
        raise RuntimeError(OUTSIDE)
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
    if _trail_windows or cmds.ls(TRAIL + "*", type="motionTrail"):
        _motion_trail(off=True)  # a trail is only for looking, it does not belong in the file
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


def _loose_pose(now):
    """Values the person set but did not key yet: a time change would throw them away."""
    loose = []
    for curve in (cmds.ls(type=list(TANGENT_NAMES)) or [])[:6000]:
        try:
            plug = (cmds.listConnections(curve + ".output", plugs=True, destination=True, source=False) or [None])[0]
            value = cmds.getAttr(plug)
            if abs(value - cmds.keyframe(curve, query=True, eval=True, time=(now, now))[0]) > 1e-4:
                loose.append((plug, value))
        except Exception:
            continue
    return loose


@contextlib.contextmanager
def _visit_frames(draw=False):
    """Look at other frames and come back: no redraw, and a pose that is not keyed yet is put back.
    Undo stays on: moving time while it is off makes Maya merge earlier undo steps. The visit is one named step
    that is taken off the undo list again, so undo works exactly as it did before looking."""
    original = cmds.currentTime(query=True)
    loose = _loose_pose(original)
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


def _mark_done():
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
        if not edits:
            _job.update(unchecked=False, looks=0, measured=None)  # nothing of it is left, so there is nothing to check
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
    scene = cmds.file(query=True, sceneName=True) or "untitled " + _me  # two Mayas can each have an unsaved scene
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
        with open(PLAN_FILE + ".%s.tmp" % _me, "w", encoding="utf-8") as handle:
            json.dump(plans, handle)
        os.replace(PLAN_FILE + ".%s.tmp" % _me, PLAN_FILE)  # never leaves a half-written file
    pending = [p for p in plan if p["status"] == "pending"]
    reply = {"total": len(plan), "left": len(pending), "next": pending[0] if pending else None}
    if do == "update" and status == "done":
        reply.update(_save_progress())
        if plan and all(p["status"] == "done" for p in plan) and not cmds.file(query=True, modified=True):
            _clean_copies(finished=True)
    if do == "show":
        reply["steps"] = plan
    return reply


WORK_FILE = os.path.join(os.path.dirname(TOKEN_FILE), ".claude_maya_working_%d.json" % os.getpid())
RECOVERY_EVERY = 300  # seconds between recovery copies of the same scene
CHANGING = ("python", "set_keyframes", "write_animation", "undo", "fix", "tool_run", "animo", "fix_skin", "pose_hand")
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
    main = os.path.dirname(folder) if os.path.basename(folder) == "claude_backups" else folder
    for other in _other_lines():  # another version of it is open in another Maya: its copies are not ours to clean
        there = other.get("path") or ""
        if there and _same_file(os.path.dirname(there), main) and _family(os.path.splitext(os.path.basename(there))[0]) == base:
            return []
    return [os.path.join(folder, name) for name in os.listdir(folder) if pattern.match(name)]


def _other_lines():
    """The other Mayas that have the bridge on now: the notes they leave beside the key."""
    found = []
    for path in glob.glob(os.path.join(os.path.dirname(TOKEN_FILE), ".claude_maya_70*.json")):
        try:
            with open(path, encoding="utf-8") as handle:
                note = json.load(handle)
            if note.get("maya") != _me and _is_running(note.get("pid") or 0):
                found.append(note)
        except (OSError, ValueError):
            continue
    return found


def _open_twice():
    scene = cmds.file(query=True, sceneName=True)
    return bool(scene) and any(_same_file(n.get("path"), scene) for n in _other_lines() if n.get("path"))


TWICE = ("This same scene file is open in two Mayas with Wrapline MCP on. Whoever saves last would wipe out the work of the other, so nothing was changed. "
         "Ask the person to close it in one of them, or to save it there under a new version name, then go on.")
_on_disk = {"scene": None, "time": 0.0}  # the state of the file on disk that this Maya knows


def _know_file(*_):
    """The open scene was just opened or saved here: remember how the file on disk looks now."""
    scene = cmds.file(query=True, sceneName=True)
    _on_disk.update(scene=scene, time=os.path.getmtime(scene) if scene and os.path.isfile(scene) else 0.0)


def _changed_outside():
    """The file on disk was written by somebody else since this Maya opened or saved it."""
    scene = cmds.file(query=True, sceneName=True)
    if not scene or not os.path.isfile(scene) or _on_disk["scene"] is None or not _same_file(scene, _on_disk["scene"]):
        return False
    return bool(_on_disk["time"]) and os.path.getmtime(scene) > _on_disk["time"] + 1.5


OUTSIDE = ("The scene file on disk is newer than the scene in this Maya: another Maya or another person saved it. It was not saved over. "
           "Tell the person: save this one by hand under a new version name (File > Save Scene As), then go on.")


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
    """Clean up when the scene is saved, by you or by Claude, and know the file on disk."""
    if getattr(builtins, "_claude_maya_saves", None) is not None:
        return
    _know_file()
    ids = []
    for event, job in ((om.MSceneMessage.kAfterSave, lambda *_: (_know_file(), _clean_copies())), (om.MSceneMessage.kAfterOpen, _know_file)):
        try:
            ids.append(om.MSceneMessage.addCallback(event, job))
        except Exception:  # clean-up must never stop the work itself
            traceback.print_exc()
    builtins._claude_maya_saves = ids


def _unwatch_saves():
    ids = getattr(builtins, "_claude_maya_saves", None)
    for callback in ids if isinstance(ids, list) else [ids] if ids is not None else []:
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
        stem = os.path.splitext(os.path.basename(scene))[0] if scene else "untitled%s" % _me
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
    if action not in CHANGING + ("blender_trip", "motion"):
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


def _is_running(pid):
    """Is that program still open? (os.kill(pid, 0) would end it on Windows.)"""
    if os.name == "nt":
        try:
            kernel = ctypes.windll.kernel32
            kernel.OpenProcess.restype = ctypes.c_void_p
            handle = kernel.OpenProcess(0x1000, False, int(pid))  # may only ask, not change
            if not handle:
                return False
            code = ctypes.c_ulong()
            kernel.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
            kernel.CloseHandle(ctypes.c_void_p(handle))
            return code.value == 259  # still active
        except Exception:
            return True  # not known: better to leave its things alone
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _tell_about_crash():
    """After a crash during Claude's work, show where the copy of that work is. Another Maya that is still open has not crashed."""
    note = None
    for left in sorted(glob.glob(os.path.join(os.path.dirname(TOKEN_FILE), ".claude_maya_working*.json")), key=os.path.getmtime):
        pid = re.search(r"_(\d+)\.json$", left)
        if left == WORK_FILE or pid and _is_running(pid.group(1)):
            continue
        try:
            with open(left, encoding="utf-8") as handle:
                note = json.load(handle)
            os.remove(left)
        except (OSError, ValueError):
            continue
    if not note:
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


# --- The smart part: rig learning, hand poses, all-round checks. It is not in this file. When the person is signed in, the chat side fetches it from
# Wrapline and hands it over; it is accepted only if its fingerprint is the one written here, so nobody can slip in other code. It stays in memory only.
SMART_PRINT = "77e031ab3c4edb4ee60182c48b140b6a5632815ead049bad6a00434457bbcb90"
SMART_ACTIONS = ("quality", "view_sheet", "pose_hand", "check_rig", "check_asset", "motion")
_smart = {"on": False, "names": []}


def _load_smart(code):
    import hashlib
    raw = str(code or "").encode("utf-8")
    if not secrets.compare_digest(hashlib.sha256(raw).hexdigest(), SMART_PRINT):
        raise ValueError("The smart part does not belong to this version, so it was not used.")
    if not _smart["on"]:
        before = set(globals())
        try:
            exec(compile(raw, "<wrapline smart part>", "exec"), globals())
        finally:  # also after a fault, so nothing half loaded stays
            _smart["names"] = [n for n in globals() if n not in before]
            if "_check_quality" not in globals():
                _drop_smart()
        _smart["on"] = True
    return {"smart": True}


def _drop_smart():
    """Signed out or no longer invited: the smart part leaves this Maya at once."""
    _smart["on"] = False
    for name in _smart["names"]:
        globals().pop(name, None)
    _smart["names"] = []
    _job.update(unchecked=False, measured=None, camera=None)
    return {"smart": False}


def _smart_part(name):
    return globals().get(name)


_retired = [""]  # the oldest version Wrapline still supports, when this one is older


def _set_retired(least, newest=None):
    """Wrapline can end the support of an old version. Counts only when a newer version is really there to update to."""
    mine, least = _version_tuple(VERSION), str(least or "")
    old = bool(re.match(r"^\d+\.\d+\.\d+$", least)) and mine < _version_tuple(least) and (newest is None or _version_tuple(least) <= _version_tuple(newest))
    _retired[0] = least if old else ""
    if old:
        cmds.optionVar(stringValue=("wraplineRetired", least))
    else:
        cmds.optionVar(remove="wraplineRetired")
    return old


def _handle(request):
    action = request.get("action")
    if action == "smart_load":
        return _load_smart(request.get("code"))
    if action == "smart_drop":
        return _drop_smart()
    if _retired[0] and action not in ("save", "backup", "undo"):
        raise RuntimeError("Wrapline MCP %s is no longer supported, so nothing was run. Tell the person to update: in Maya, Wrapline MCP > Update. "
                           "Saving and undo still work. Do not work around it." % VERSION)
    if action in SMART_ACTIONS and not _smart["on"]:
        return {"locked": True}
    changing = action in CHANGING or (action == "blender_trip" and request.get("do") == "back") or (action == "motion" and request.get("do") in ("home", "clip"))  # sending only reads
    promoted = None
    if action in HEAVY and action != "python" and request.get("off") is not True:  # scripts are checked where they run
        free, needed = _free_memory(), _memory_needed()
        if free is not None and free < needed:
            others = len(_other_lines())
            raise RuntimeError("Not started: only %d MB of memory is free on this computer, so Maya could crash.%s Ask the person to save, then close "
                               "programs%s they do not need. Do not repeat it before that."
                               % (free, " %d other Maya%s open with Wrapline MCP on." % (others, " is" if others == 1 else "s are") if others else "", " or a Maya" if others else ""))
    if changing and action != "undo":
        if _open_twice():
            raise RuntimeError(TWICE)
        if _changed_outside():
            raise RuntimeError(OUTSIDE)
    if changing:
        _ensure_maya_autosave()
        try:
            promoted = _promote_backup()
        except Exception as exc:
            raise RuntimeError("Could not save the backup as a new version, so nothing was changed: %s" % exc)
    _done["seen"] = _stamp_value()  # a scene that was saved and opened again still holds an old marker: that is not a new change
    _activity[0] = time.time()
    if changing:
        _save_before_batch(action)
        _activity[0] = time.time()
    try:
        with _journal(action), _listen() as heard:
            reply = _perform(request)
        if heard and changing and isinstance(reply, dict):
            reply["maya_says"] = _said(heard)
    finally:
        _activity[0] = time.time()
    if changing and action not in ("undo", "tool_run"):  # a tool run is marked done when it finishes
        _mark_done()
    if promoted and isinstance(reply, dict):
        reply["now_working_in"] = promoted
        reply["note"] = "The open file was a backup copy, so it was saved as a new version first."
    if changing and action not in ("undo", "tool_run") and _autosave_on() and cmds.file(query=True, sceneName=True):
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


TRAIL = "wraplineTrail"
_trail_windows = []


def _path_faults(points, frames):
    """What an animator sees on a trail, in numbers: speed, sharp corners while moving, single jumps."""
    steps = [[b[i] - a[i] for i in range(3)] for a, b in zip(points, points[1:])]
    speed = [math.sqrt(sum(v * v for v in s)) for s in steps]
    top = max(speed) if speed else 0.0
    info = {"length": round(sum(speed), 1), "top_speed": round(top, 2), "fastest_frame": frames[speed.index(top) + 1] if top > 1e-4 else None}
    if top <= 1e-4:
        info["moves"] = False
        return info
    corners, jumps = [], []
    for i in range(1, len(steps)):
        a, b = speed[i - 1], speed[i]
        if min(a, b) > 0.15 * top:
            turn = math.degrees(math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(steps[i - 1], steps[i])) / (a * b)))))
            if turn > 40:
                corners.append({"frame": frames[i], "turn": int(round(turn))})
        after = speed[i + 1] if i + 1 < len(speed) else b
        if b > 0.3 * top and b > 2.5 * max(a, after, 1e-6):
            jumps.append(frames[i + 1])
    info["sharp_corners"], info["single_frame_jumps"] = corners[:12], jumps[:12]
    return info


@contextlib.contextmanager
def _outside_undo():
    """Helpers on the screen stay out of the undo list. Agora switches the recording on again halfway, so its own switch waits until the end."""
    real = cmds.undoInfo
    was = real(query=True, stateWithoutFlush=True)
    real(stateWithoutFlush=False)
    cmds.undoInfo = lambda *a, **k: real(*a, **k) if k.get("query") or k.get("q") else None
    try:
        yield
    finally:
        cmds.undoInfo = real
        real(stateWithoutFlush=was)


def _agora_trail():
    """The person's own Agora Community trail, or None when it is not on this computer. It may be installed but not loaded yet, so its folder is looked for before giving up."""
    def load():
        from agora_community.tool import motion_trail
        return motion_trail
    try:
        return load()
    except ImportError:
        pass
    own = cmds.internalVar(userScriptDir=True)
    places = [own, os.path.join(own, ".."), os.path.join(own, "..", ".."), os.path.join(own, "..", "..", "scripts"), os.path.join(own, "..", "..", "modules")] + os.environ.get("MAYA_SCRIPT_PATH", "").split(os.pathsep) + os.environ.get("MAYA_MODULE_PATH", "").split(os.pathsep) + os.environ.get("XBMLANGPATH", "").split(os.pathsep)
    looked = set()
    for place in places:
        place = os.path.normpath(place) if place else ""
        if not place or place in looked or not os.path.isdir(place):
            continue
        looked.add(place)
        try:
            inside = [place] + [os.path.join(place, n) for n in sorted(os.listdir(place))[:200]]
        except OSError:
            continue
        for folder in inside + [os.path.join(f, "scripts") for f in inside]:
            if os.path.isfile(os.path.join(folder, "agora_community", "tool", "motion_trail.py")):
                if folder not in sys.path:
                    sys.path.append(folder)
                try:
                    return load()
                except ImportError:
                    return None
    return None


OWN_TRAIL = re.compile(r"createMotionTrail|\bsnapshot\s*\([^)]*\b(motionTrail|mt)\b|[\"'](motionTrail|motionTrailShape|snapshot)[\"']\s*[,)]|snapshot\s+-[^\n;]*(motionTrail|mt)\b|agora_community|(cmds|mc|pm)\.curve\s*\([^\n]*(trail|motion_?path|(?<![a-z])arcs?(?![a-z]))|\b(trail|arc)s?(_\w+)?\s*=\s*(cmds|mc|pm)\.(curve|polyCreateFacet|spaceLocator)\b", re.I)


def _own_trail(code):
    """Trails are made in one place only, so that the person's Agora trail always comes first."""
    return bool(OWN_TRAIL.search(code)) and not re.search(r"(cmds|mc|pm)\.(delete|ls)\s*\([^)]*trail", code, re.I)


def _motion_trail(controls=None, start=None, end=None, off=False, words=""):
    """Show the trail of a control and measure its path, without moving the time slider or touching the control."""
    if _smart["on"] and words:
        return _trail_by_words(words, start, end)
    if off:
        with _outside_undo():
            closed = _close_keys([k for k in _trail_windows if k in _windows_now()])
            del _trail_windows[:]
            gone = [n for n in cmds.ls(TRAIL + "*", type=("motionTrail", "transform")) or [] if cmds.objExists(n)]
            if gone:
                cmds.delete(gone)
            if cmds.objExists("AGORA_COMMUNITY") and not cmds.ls("AGORA_COMMUNITY", dag=True, type="shape"):
                cmds.delete("AGORA_COMMUNITY")
        return {"trail": "off", "windows_closed": len(closed), "trails_left": len(cmds.ls(type="motionTrailShape") or [])}
    names = [controls] if isinstance(controls, str) else list(controls or cmds.ls(selection=True, type="transform") or [])
    if not names:
        raise ValueError("Name the control to trail, or have the person select it.")
    nodes = []
    for name in names[:6]:
        found = cmds.ls(name, type="transform") or cmds.ls("*:" + name, type="transform") or []
        if len(found) != 1:
            raise ValueError("%s: %s" % (name, "not found" if not found else "more than one has this name: " + ", ".join(found[:6])))
        nodes.append(found[0])
    first = int(cmds.playbackOptions(query=True, minTime=True) if start is None else start)
    last = int(cmds.playbackOptions(query=True, maxTime=True) if end is None else end)
    if last <= first:
        raise ValueError("end must be after start.")
    if last - first > 600:
        raise ValueError("Give a shorter range, 600 frames at most.")
    frames, paths, begun = list(range(first, last + 1)), {n: [] for n in nodes}, time.time()
    for frame in frames:
        for node in nodes:
            paths[node].append(tuple(cmds.getAttr(node + ".worldMatrix[0]", time=frame)[12:15]))
        if time.time() - begun > 40:
            raise ValueError("This rig is slow to read (%d of %d frames in 40 seconds). Give a shorter range." % (frame - first + 1, len(frames)))
    reply = {"frames": [first, last], "paths": {n: _path_faults(p, frames) for n, p in paths.items()}}
    selection = cmds.ls(selection=True, long=True) or []
    tool = shape = why = None
    agora = _agora_trail()
    shown = [max(nodes, key=lambda n: reply["paths"][n].get("length", 0))] if agora else nodes  # Agora follows one control: the one that moves most; the others are measured
    _motion_trail(off=True)
    with _outside_undo():
        try:
            low = int(cmds.playbackOptions(query=True, minTime=True))
            high = int(cmds.playbackOptions(query=True, maxTime=True))
            for attempt in (1, 2) if agora else ():  # Agora always follows the whole time slider
                windows, why = set(_windows_now()), None
                try:
                    cmds.select(shown[0])
                    agora.launch()
                    _trail_windows.extend(k for k in _windows_now() if k not in windows)
                    shape = [n for n in cmds.ls(type="motionTrailShape", long=True) or [] if n.endswith("|agora_trail")][0]
                    # Agora fills its trail one frame each time Maya is idle: give it all of them now, and show the whole length
                    path = paths[shown[0]]  # outside the asked frames the point stays at the nearest end: nothing more to read, so a long time slider is no problem
                    inside = [path[max(0, min(len(path) - 1, f - first))] for f in range(low, high + 1)]
                    for w in QtWidgets.QApplication.allWidgets() if QtWidgets else []:
                        if type(w).__name__ == "MotionTrailWindow":  # its own list too, or it paints over these points
                            w.trail.trail_points, w.trail.range_to_process = [list(p) for p in inside], []
                    cmds.setAttr(shape + ".points", len(inside), *inside, type="pointArray")
                    for name in ("preFrame", "postFrame", "fadeInoutFrames"):
                        cmds.setAttr(shape + "." + name, 0)
                    tool = "Agora Community Motion Trail"
                    break
                except Exception as exc:
                    why = "Agora is installed but did not open (%s)" % str(exc).strip()[:120]
                    _close_keys([k for k in _windows_now() if k not in windows])
            if not tool and not agora:
                for i, node in enumerate(nodes):
                    made = cmds.snapshot(node, motionTrail=True, increment=1, startTime=first, endTime=last, name="%s%d_" % (TRAIL, i + 1))
                    shape = cmds.listRelatives(made[0], shapes=True, fullPath=True)[0]
                    cmds.setAttr(shape + ".trailDrawMode", 1)
                tool = "Maya's own motion trail"
        finally:
            cmds.select([n for n in selection if cmds.objExists(n)], replace=True) if selection else cmds.select(clear=True)
            if QtWidgets is not None:
                QtWidgets.QApplication.processEvents()  # what Agora put off until later also belongs to the trail
    reply["shown_with"] = tool
    if why:
        reply["note"] = why + ". No other trail was put in its place; the measured path is above. Tell the person in one line to open Agora's Motion Trail once by hand, then call this again."
    elif agora and len(nodes) > 1:
        reply["note"] = "Agora shows one control at a time: now %s, the one that moves most. The others are measured above; call again with one of them to see it." % _short(shown[0])
    elif not agora:
        reply["note"] = "Agora Community is not installed in this Maya, so Maya's own trail is used."
    still = [n for n, p in reply["paths"].items() if p.get("moves") is False]
    if still:
        reply["does_not_move"] = still
    reply["next"] = "The trail stays on the screen while the person works. Do not close its window: that removes the trail. When they are done, or before saving: off=true."
    return reply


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


# ---------------------------------------------------------------- Who is this? Read from the body itself (as it was bound, not as it stands now) and from its names
ANIMALS = {"dog": "dog dogs puppy pup hound canine labrador husky corgi pug bulldog dachshund greyhound terrier poodle pinscher rottweiler doberman beagle shepherd kutta",
           "wolf": "wolf wolves werewolf", "fox": "fox foxes", "hyena": "hyena", "cat": "cat cats kitten kitty feline billi", "lion": "lion lioness simba", "tiger": "tiger tigress",
           "leopard": "leopard panther jaguar puma cougar", "cheetah": "cheetah", "bear": "bear grizzly panda", "horse": "horse horses pony foal stallion mare ghoda", "donkey": "donkey mule", "zebra": "zebra",
           "cow": "cow cows cattle bull ox zebu calf", "buffalo": "buffalo bison murrah", "goat": "goat goats ibex", "sheep": "sheep lamb ram", "deer": "deer stag elk moose reindeer antelope gazelle", "giraffe": "giraffe",
           "camel": "camel llama alpaca", "elephant": "elephant mammoth", "rhino": "rhino rhinoceros", "hippo": "hippo", "pig": "pig boar piglet hog", "rabbit": "rabbit bunny hare", "squirrel": "squirrel",
           "rat": "rat mouse mice", "monkey": "monkey ape gorilla chimp langur", "crocodile": "crocodile croc alligator gator", "lizard": "lizard gecko komodo iguana", "tortoise": "tortoise turtle", "frog": "frog toad",
           "snake": "snake cobra python serpent", "spider": "spider tarantula", "dinosaur": "dinosaur dino trex raptor triceratops", "dragon": "dragon wyvern", "bird": "bird eagle hawk crow parrot owl chicken hen rooster duck pigeon penguin ostrich",
           "fish": "fish shark dolphin whale"}
ANIMAL_OF = {word: animal for animal, words in ANIMALS.items() for word in words.split()}


def _words_in(names):
    """Fox_Rig, foxRig01 and FOX-geo all hold the word fox."""
    found = []
    for name in names:
        found += [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", str(name or ""))]
    return found


def _named_in(task, entries):
    """The one character the person's words mean: its name, or the animal it is. Nothing when it could be two."""
    said = _words_in([str(task or "").lower()])
    animals = {ANIMAL_OF[w] for w in said if w in ANIMAL_OF}
    hits = [e["name"] for e in entries if e.get("animal") in animals or (len(e["name"]) > 2 and e["name"].lower() in said)]
    if not hits and {"animal", "creature", "quadruped", "pet"} & set(said):
        hits = [e["name"] for e in entries if e.get("animal")]
    if not hits and {"man", "woman", "person", "human", "hero", "he", "she", "boy", "girl"} & set(said):
        hits = [e["name"] for e in entries if e.get("person")]
    return hits[0] if len(hits) == 1 else None


def _start(task=""):
    """One read-only call at the start of a job: scene, characters, Safety, tools, limits and the best route."""
    people, limits = _characters(), _limits()
    _job.update(task=task or "", rounds=0)
    info = {"may_go_online": _update_check_on(), "bridge_version": VERSION, "update_available": _latest[0], "maya": cmds.about(version=True),
            "scene": cmds.file(query=True, sceneName=True) or "not saved yet", "fps": cmds.currentUnit(query=True, time=True),
            "range": [cmds.playbackOptions(query=True, minTime=True), cmds.playbackOptions(query=True, maxTime=True)],
            "selected": [n.split("|")[-1] for n in (cmds.ls(selection=True) or [])][:12],
            "safety": "on: bones can be selected, not changed" if _lock_on() else "OFF: the person unlocked bones and skin",
            "characters": [], "smart": _smart["on"], "frames_per_second": round(om.MTime(1, om.MTime.kSeconds).asUnits(om.MTime.uiUnit()), 3)}
    for who in people[:8]:
        entry = {"name": who["name"], "type": who["type"], "controls": len(who["controls"])}
        if _smart["on"]:
            if len(people) <= 5:
                try:
                    entry.update(_kind(who))
                except Exception:
                    pass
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
            try:
                entry["warnings"] += _straight_legs(who)
            except Exception:
                pass
        info["characters"].append(entry)
    if len(people) > 1:
        try:
            info["work_on"] = _character(None, people)["name"]
        except ValueError:
            asked = _named_in(task, info["characters"])
            if asked:
                info["work_on"] = asked
            else:
                info["ask"] = "Which character: %s?" % ", ".join("%s%s" % (c["name"], " (%s)" % c["is"] if c.get("is") else "") for c in info["characters"])
    loose = [r["root"] for r in _detect_rigs() if r["type"] == "MixamoStyleSkeleton"]
    if loose:
        info["mocap_skeletons"] = loose[:5]
    wrapline = _wrapline_tools()
    info["wrapline_tools"] = [t["id"] for t in wrapline["tools"]]
    info["other_tools"] = [label.split(" (")[0] for module, label in OUTSIDE_MODULES if _has_module(module)]
    free = _free_memory()
    info["one_script_may"] = limits
    if free is not None and free < 2500 + 500 * min(3, len(_other_lines())):
        info["memory_warning"] = "Only %d MB of memory is free: very small steps, save often." % free
    if not cmds.file(query=True, sceneName=True):
        info["note"] = "The scene has no file yet, so there is no backup and no auto-save. Ask the person once to save it before big work."
    if not people and not cmds.file(query=True, sceneName=True):
        info["empty_scene"] = ("This is an empty scene without a file. Making something new here is fine. Is the job about a character, an animation or a shot "
                               "that exists already? Then ask the person to open that file in this Maya by hand and wait. Do not open, import or reference "
                               "it for them, and do not work on it in the background.")
    if _open_twice():
        info["stop"] = TWICE
    if _other_lines():
        try:  # several Mayas are open: show the person that it is this one
            cmds.inViewMessage(statusMessage="Wrapline MCP: the AI works in this Maya", position="topCenter", fade=True, fadeStayTime=2500)
        except Exception:
            pass
    low = " %s " % (task or "").lower()
    if _smart["on"]:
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
        if re.search(r"\banim|\bpos(e|es|ing)\b|hand|finger|grip|hold|fist|gesture|emote|idle|expression|face|" + "|".join(r"\b%s" % w for w in MOVES), low) and people and len(people) <= 5:
            try:
                info["this_rig"] = _rig_card(_character(info.get("work_on"), people))
            except Exception:
                pass
        skills = [name for words, name in JOB_SKILLS if re.search(words, low)][:2]
        if skills:
            info["open_skills"] = "Open now, if this app has them: " + ", ".join(skills)
    if _job["unchecked"]:
        info["unfinished_check"] = _to_watch()
    if _smart["on"] and _job["learned"] and "style" in info:
        info["avoid_this_time"] = ["%s. %s" % (p, x) for p, x in list(_job["learned"].items())[-6:]]  # mistakes found in earlier work today
    if _smart["on"]:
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


def _limb_middles(who, body):
    """Knees and elbows of an unusual rig (animals): the bend of every IK leg, as start, middle and end. Only bones that move the model."""
    if any(p.split("_")[0] in ("knee", "elbow") for p in body):
        return {}
    chains, mine = {}, set(_skin_bones(["|" + who["top"].lstrip("|")]))
    for handle in (cmds.ls(type="ikHandle", long=True) or [])[:60]:
        try:
            first = (cmds.ls(cmds.ikHandle(handle, query=True, startJoint=True), long=True) or [""])[0]
            tip = (cmds.ls(cmds.ikHandle(handle, query=True, endEffector=True), long=True) or [""])[0]
        except Exception:
            continue
        middle = tip.rsplit("|", 1)[0]
        if first in mine and middle in mine and middle != first and len(chains) < 8:
            chains[re.sub(r"_?ik_?(handle)?$", "", _short(handle), flags=re.I)] = (first, middle, tip)
    return chains


def _straight_legs(who):
    """IK legs that stand almost straight: their knee or elbow flips in the swing. Said before the first key."""
    risky = []
    for name, nodes in _limb_middles(who, _body(who)).items():
        a, b, c = (_place(n) for n in nodes)
        if _gap(a, c) > 0.985 * (_gap(a, b) + _gap(b, c)):
            risky.append(name)
    return ["These IK legs stand almost straight: %s. Before keying lower the body 5 to 7 percent of the hip height, aim the pole vector to the bend side AND down, "
            "then check that knee or elbow from the front on every frame." % ", ".join(risky)] if risky else []


# ---------------------------------------------------------------- Walks, runs, standing, starts and stops: plain numbers, no Maya calls


def _fps():
    return om.MTime(1, om.MTime.kSeconds).asUnits(om.MTime.uiUnit())


# ---------------------------------------------------------------- Know the rig before posing it, and see where skin goes through skin


def _skin_bones(tops):
    """Bones that really move the visible model. Maya's own box also counts the hidden original mesh, which stays where the character was bound."""
    bones = []
    for mesh in (cmds.listRelatives(tops, allDescendents=True, type="mesh", fullPath=True, noIntermediate=True) or [])[:40]:
        for skin in cmds.ls(cmds.listHistory(mesh, pruneDagObjects=True) or [], type="skinCluster") or []:
            bones += cmds.ls(cmds.skinCluster(skin, query=True, weightedInfluence=True) or [], long=True) or []
    return list(dict.fromkeys(bones))[:300]


# ---------------------------------------------------------------- Maya to Blender and back: only movement travels, never the rig
TRIP_LAYER = "Blender_motion"
TRIP_FRAMES = 600
TRIP_FREE = "not driven by a control in a way that can be read"
BLENDER_BUILD = '''import bpy, json
from mathutils import Matrix
d = json.load(open(%(out)r))
last = json.load(open(%(back)r))
if last.get("trip") == d["trip"] and last.get("world"):
    d["world"] = last["world"]  # another program worked on it since Maya sent it
name = "Wrapline motion"
if name in bpy.data.scenes:
    old = bpy.data.scenes[name]
    for o in list(old.objects):
        data = o.data
        bpy.data.objects.remove(o, do_unlink=True)
        if data and not data.users:
            bpy.data.batch_remove([data])
    sc = old
else:
    sc = bpy.data.scenes.new(name)
sc["came_from"] = bpy.context.window.scene.name if bpy.context.window.scene is not sc else sc.get("came_from", "")
if bpy.context.object and bpy.context.object.mode != "OBJECT":
    bpy.ops.object.mode_set(mode="OBJECT")
bpy.context.window.scene = sc
sc.render.fps, sc.render.fps_base = %(fps)d, %(base)r
sc.frame_start, sc.frame_end = d["start"], d["end"]
C = Matrix(%(axes)r)
def conv(m):
    w = C @ Matrix([m[i:i + 4] for i in (0, 4, 8, 12)]).transposed()
    return Matrix.LocRotScale(w.translation, w.to_quaternion(), None)
W = {n: [conv(m) for m in ms] for n, ms in d["world"].items()}
order = [b["name"] for b in d["bones"]]
par = {b["name"]: b["parent"] for b in d["bones"]}
arm = bpy.data.armatures.new("WL_motion")
ob = bpy.data.objects.new("WL_motion", arm)
sc.collection.objects.link(ob)
bpy.context.view_layer.objects.active = ob
bpy.ops.object.mode_set(mode="EDIT")
for n in order:
    e = arm.edit_bones.new(n)
    e.head, e.tail = (0, 0, 0), (0, .04, 0)
    e.matrix = W[n][0]
    e.length = .04
    if par[n]:
        e.parent = arm.edit_bones[par[n]]
bpy.ops.object.mode_set(mode="POSE")
rest = {n: arm.bones[n].matrix_local.copy() for n in order}
for b in ob.pose.bones:
    b.rotation_mode = "QUATERNION"
    b.lock_location = b.lock_scale = (True, True, True)
for i in range(len(W[order[0]])):
    for n in order:
        p, b = par[n], ob.pose.bones[n]
        off = rest[p].inverted() @ rest[n] if p else rest[n]
        m = off.inverted() @ (W[p][i].inverted() @ W[n][i] if p else W[n][i])
        b.location, b.rotation_quaternion = m.translation, m.to_quaternion()
        b.keyframe_insert("rotation_quaternion", frame=d["start"] + i)
        b.keyframe_insert("location", frame=d["start"] + i)
worst = 0
for i in range(0, len(W[order[0]]), 5):
    sc.frame_set(d["start"] + i)
    bpy.context.view_layer.update()
    worst = max(worst, max((ob.pose.bones[n].matrix.translation - W[n][i].translation).length for n in order))
sc.frame_set(d["start"])
result = {"scene": name, "object": "WL_motion", "bones": len(order), "error_cm": round(worst * 100, 4)}
'''
BLENDER_SAVE = '''import bpy, json
from mathutils import Matrix
d = json.load(open(%(out)r))
sc = bpy.data.scenes["Wrapline motion"]
bpy.context.window.scene = sc
ob = sc.objects["WL_motion"]
Ci, S = Matrix(%(axes)r).inverted(), Matrix.Scale(.01, 4)
back = {k: d[k] for k in ("trip", "start", "end")}
back["world"] = {b["name"]: [] for b in d["bones"]}
for f in range(d["start"], d["end"] + 1):
    sc.frame_set(f)
    bpy.context.view_layer.update()
    for n in back["world"]:
        m = Ci @ (ob.matrix_world @ ob.pose.bones[n].matrix) @ S
        back["world"][n].append([round(v, 6) for r in m.transposed() for v in r])
json.dump(back, open(%(back)r, "w"))
home = bpy.data.scenes.get(sc.get("came_from", ""))
if home and len(home.objects):  # an empty scene is nothing to go back to: the person keeps seeing the movement
    if ob.mode != "OBJECT":
        bpy.context.view_layer.objects.active = ob
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.window.scene = home
result = {"saved_frames": d["end"] - d["start"] + 1}
'''


def _apart(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))  # math.dist is missing in Maya 2022


def _trip_files():
    return [os.path.join(tempfile.gettempdir(), "wrapline_motion_%s_%s.json" % (n, _me)).replace("\\", "/") for n in ("out", "back")]


def _turn(m):
    return om.MTransformationMatrix(om.MMatrix(m)).rotation(asQuaternion=True).normal()


def _degrees_between(a, b):
    return math.degrees(2 * math.acos(min(1.0, abs((a * b.inverse()).w))))


def _trip_bones(who):
    """Short name -> path, parents first: the bones that hold the skin, and the bones above them."""
    prefix = who["namespace"] + ":" if who["namespace"] else ""
    skinned = set()
    for skin in cmds.ls(type="skinCluster") or []:
        for j in cmds.ls(cmds.skinCluster(skin, query=True, influence=True) or [], long=True) or []:
            if j.split("|")[1] == who["top"] and j.split("|")[-1].startswith(prefix):
                skinned.add(j)
    every = set(skinned)
    for j in skinned:
        while j.count("|") > 1:
            j = j.rsplit("|", 1)[0]
            if cmds.nodeType(j) == "joint":
                every.add(j)
    paths = sorted(every, key=lambda n: (n.count("|"), n))
    bones = {n.split("|")[-1].split(":")[-1]: n for n in paths}
    if not paths:
        raise ValueError("No skinned bones found on this character.")
    if len(bones) != len(paths):
        raise ValueError("Two bones of this character have the same name, so their movement could be mixed up. Not sent.")
    return bones


@contextlib.contextmanager
def _same_step():
    """Look at frames inside a change that is already one undo step (_visit_frames takes its own step off the list, so not here)."""
    now = cmds.currentTime(query=True)
    cmds.refresh(suspend=True)
    try:
        yield
    finally:
        cmds.currentTime(now)
        cmds.refresh(suspend=False)


def _trip_read(bones, start, end, visit=None):
    """World matrices of all bones on every frame. The time slider goes back where it was."""
    world, begun = {n: [] for n in bones}, time.time()
    chosen, plugs = om.MSelectionList(), {}
    for i, (name, path) in enumerate(bones.items()):
        chosen.add(path)
        plugs[name] = om.MFnDependencyNode(chosen.getDependNode(i)).findPlug("worldMatrix", False).elementByLogicalIndex(0)
    with (visit or _visit_frames)():
        for frame in range(start, end + 1):
            cmds.currentTime(frame)
            for name, plug in plugs.items():
                world[name].append([round(v, 6) for v in om.MFnMatrixData(plug.asMObject()).matrix()])
            if time.time() - begun > 45:
                raise ValueError("This scene is slow (%d frames in 45 seconds). Take a shorter range." % (frame - start + 1))
    return world


def _trip_driver(path):
    """The FK control that turns this bone now, or why there is none."""
    node = (cmds.listConnections(path + ".rotateX", source=True, destination=False) or [None])[0]
    kinds = {"orientConstraint": cmds.orientConstraint, "parentConstraint": cmds.parentConstraint}
    kind = cmds.nodeType(node) if node else ""
    if kind not in kinds:
        return None, TRIP_FREE
    targets = kinds[kind](node, query=True, targetList=True) or []
    weights = [cmds.getAttr(node + "." + w) for w in kinds[kind](node, query=True, weightAliasList=True) or []]
    if not weights or max(weights) < 0.99 or sum(w > 0.01 for w in weights) != 1:
        return None, "between IK and FK"
    up = cmds.ls(targets[weights.index(max(weights))], long=True)[0]
    for _ in range(3):
        if cmds.listRelatives(up, shapes=True, type="nurbsCurve", fullPath=True):
            for plug in [up + ".rotate" + a for a in "XYZ"]:
                feed = (cmds.listConnections(plug, source=True, destination=False) or [None])[0]
                if cmds.getAttr(plug, lock=True) or feed and not re.match("animCurve|animBlendNode", cmds.nodeType(feed)):
                    return None, "its control is locked or driven by something else"
            return up, None
        up = up.rsplit("|", 1)[0]
        if up.count("|") < 1:
            break
    return None, "in IK now: switch this limb to FK first (match the pose), then send again"


def _trip_open(who, bones):
    """The file that came back, proven to belong to this scene, character and trip, and the movement as it stands in Maya now."""
    out, back = _trip_files()
    try:
        with open(out) as handle:
            sent = json.load(handle)
        with open(back) as handle:
            came = json.load(handle)
    except (OSError, ValueError):
        raise ValueError("Nothing was sent yet, or the file is damaged. Start with do=send.")
    if not came.get("world"):
        raise ValueError("The other program has not saved the movement yet: do that there first.")
    if came.get("trip") != sent.get("trip") or sent["character"] != who["name"] or sent["scene"] != cmds.file(query=True, sceneName=True):
        raise ValueError("What came back belongs to another scene, character or an older trip. Nothing was changed. Send again.")
    first, last = sent["start"], sent["end"]
    count = last - first + 1
    parent = {b["name"]: b["parent"] for b in sent["bones"]}
    if set(parent) != set(bones) or set(came["world"]) != set(bones) or any(len(m) != count for m in came["world"].values()):
        raise ValueError("The bones or frames are not the same as when it was sent. Nothing was changed. Send again.")
    if any(v != v or abs(v) > 1e6 for m in came["world"].values() for row in m for v in row):
        raise ValueError("The other program sent back broken numbers. Nothing was changed.")
    if _loose_pose(cmds.currentTime(query=True)):
        raise ValueError("There is a pose in Maya that is not keyed yet and would be lost. Ask the person to key it or let it go, then send again.")
    here = _trip_read(bones, first, last)
    drift = max(_apart(a[12:15], b[12:15]) for n in bones for a, b in zip(here[n], sent["world"][n]))
    if drift > 0.05:
        raise ValueError("The animation in Maya was changed after sending (%.2f cm). Nothing was changed. Send again." % drift)
    return sent, came, first, last, parent, here


def _blender_trip(do, character=None, start=None, end=None):
    """send: write the movement of the bones to a small file and give the code that builds it in Blender. Reads only.
    back: take the changed turns from Blender onto the FK controls, on a layer of their own, and prove it bone by bone."""
    out, back = _trip_files()
    who = _character(character)
    bones = _trip_bones(who)
    if do == "send":
        first = int(cmds.playbackOptions(query=True, minTime=True) if start is None else start)
        last = int(cmds.playbackOptions(query=True, maxTime=True) if end is None else end)
        if not 1 <= last - first <= TRIP_FRAMES:
            raise ValueError("Take 2 to %d frames." % TRIP_FRAMES)
        if cmds.upAxis(query=True, axis=True) != "y" or cmds.currentUnit(query=True, linear=True) != "cm":
            raise ValueError("Only for scenes with Y up and centimetres.")
        fps = _fps()
        names = {p: n for n, p in bones.items()}
        data = {"trip": secrets.token_hex(6), "scene": cmds.file(query=True, sceneName=True), "character": who["name"], "start": first, "end": last,
                "bones": [{"name": n, "parent": names.get(p.rsplit("|", 1)[0])} for n, p in bones.items()], "world": _trip_read(bones, first, last)}
        for path in (out, back):
            with open(path, "w") as handle:
                json.dump(data if path == out else {}, handle)
        axes = [[.01, 0, 0, 0], [0, 0, -.01, 0], [0, .01, 0, 0], [0, 0, 0, 1]]
        fill = {"out": out, "back": back, "axes": axes, "fps": max(1, round(fps)), "base": round(max(1, round(fps)) / fps, 6)}
        ready, not_ready = [], {}
        for n, p in bones.items():
            control, why = _trip_driver(p)
            if control:
                ready.append(n)
            else:
                not_ready.setdefault(why, []).append(n)
        return {"character": who["name"], "frames": [first, last], "bones": len(bones), "can_come_back": ready, "cannot_come_back": not_ready,
                "blender_build": BLENDER_BUILD % fill, "blender_save": BLENDER_SAVE % fill,
                "next": "1 Run blender_build unchanged with the Blender connector; error_cm must be under 0.01. 2 Change only the TURNS (rotation_quaternion, keys on every frame) of bones in can_come_back "
                        "on the object WL_motion, never location or scale; look at it there. 3 Run blender_save unchanged. 4 Call this again with do=back. Do not change the animation in Maya in between."}
    if do != "back":
        raise ValueError("do must be send or back.")
    sent, came, first, last, parent, here = _trip_open(who, bones)
    count = last - first + 1
    old = {n: [_turn(m) for m in sent["world"][n]] for n in bones}
    new = {n: [_turn(m) for m in came["world"][n]] for n in bones}
    inside = lambda q, n, i: q[n][i] * q[parent[n]][i].inverse() if parent[n] else q[n][i]
    changed = [n for n in parent if max(_degrees_between(inside(old, n, i), inside(new, n, i)) for i in range(count)) > 0.05]
    pulled = []
    for n in bones:
        for i in range(count):
            a, b = came["world"][n][i][12:15], sent["world"][n][i][12:15]
            if parent[n]:
                a, b = [_apart(w[n][i][12:15], w[parent[n]][i][12:15]) for w in (came["world"], sent["world"])]
                if abs(a - b) > 0.05:
                    pulled.append(n)
                    break
            elif _apart(a, b) > 0.05:
                pulled.append(n)
                break
    if pulled:
        raise ValueError("Bones were moved or stretched in Blender, not only turned: %s. Nothing was changed in Maya. Undo that in Blender and save there again." % ", ".join(pulled[:6]))
    if not changed:
        return {"changed": [], "note": "Nothing is different from what was sent, so nothing was done."}
    return _trip_apply(bones, came, first, last, parent, here, new, changed, "Blender")


def _trip_apply(bones, came, first, last, parent, here, new, changed, app, whole=None, layer_name=TRIP_LAYER):
    """Puts the turns on the FK controls, on a layer of their own, and proves it bone by bone. whole: more for a whole body."""
    out, back = _trip_files()
    count = last - first + 1
    drivers = {n: _trip_driver(p) for n, p in bones.items()}
    for n in changed if not whole else ():
        if not drivers[n][0]:
            raise ValueError("%s was changed in %s but cannot come back: %s. Nothing was changed in Maya." % (n, app, drivers[n][1]))
    hands = [drivers[n][0] for n in bones if drivers[n][0]] if not whole else []
    if len(hands) != len(set(hands)):
        raise ValueError("Two bones hang on one control on this rig. Nothing was changed in Maya.")
    if len(changed) * count * 3 > 40000:
        raise ValueError("%d bones on %d frames is too much for one trip. Send a shorter range or change fewer bones." % (len(changed), count))
    free = [n for n in bones if drivers[n][1] != TRIP_FREE]  # twist bones turn by themselves: right, and not to be compared
    plan, still, state = {}, {}, {"layer": None}

    def turns_for(names):
        """The control values that give these bones the turn from Blender, with the parents as they really stand in Maya now."""
        values = {n: [] for n in names}
        with _same_step():
            for i in range(count):
                cmds.currentTime(first + i)
                for n in names:
                    control = drivers[n][0]
                    order = cmds.getAttr(control + ".rotateOrder")
                    # the parent's own worldMatrix: Maya can give an old parentMatrix after a time change
                    above = _turn(cmds.getAttr(control.rsplit("|", 1)[0] + ".worldMatrix[0]"))
                    keep = _turn(cmds.getAttr(control + ".worldMatrix[0]")) * _turn(cmds.getAttr(bones[n] + ".worldMatrix[0]")).inverse()
                    turn = keep * new[n][i] * above.inverse()
                    if cmds.nodeType(control) == "joint":
                        base = [math.radians(v) for v in cmds.getAttr(control + ".jointOrient")[0]]
                        turn = turn * om.MEulerRotation(base).asQuaternion().inverse()
                    before = values[n][-1] if values[n] else cmds.getAttr(control + ".rotate")[0]
                    near = om.MEulerRotation([math.radians(v) for v in before], order)
                    e = turn.asEulerRotation().reorder(order).closestSolution(near)
                    values[n].append([math.degrees(v) for v in (e.x, e.y, e.z)])
        return values

    def on_layer(plugs):
        root = cmds.animLayer(query=True, root=True)
        for plug in plugs:
            if not cmds.listConnections(plug, source=True, destination=False):
                still[plug] = cmds.getAttr(plug)  # without a key it would keep the layer's value when the layer is deleted
                cmds.setKeyframe(plug, time=first, value=still[plug], **({"animLayer": root} if root else {}))
        if not state["layer"]:
            state["layer"] = cmds.animLayer(layer_name, override=True)
            for frame, weight in ((first - 1, 0), (first, 1), (last, 1), (last + 1, 0)):  # no effect outside these frames
                cmds.setKeyframe(state["layer"] + ".weight", time=frame, value=weight)
            cmds.keyTangent(state["layer"] + ".weight", edit=True, inTangentType="linear", outTangentType="step")
        if plugs:
            cmds.animLayer(state["layer"], edit=True, attribute=plugs)

    def write(values):
        fresh = [n for n in values if n not in plan]
        for n in fresh:
            plan[n] = drivers[n][0]
        on_layer([plan[n] + ".rotate" + a for n in fresh for a in "XYZ"])
        for n, rows in values.items():
            for k, a in enumerate("XYZ"):
                column = [row[k] for row in rows]
                still_there = n not in fresh or max(column) - min(column) > 1e-5  # one that never changes needs only its ends
                for i in range(count) if still_there else (0, count - 1):
                    cmds.setKeyframe(plan[n] + ".rotate" + a, time=first + i, value=column[i], animLayer=state["layer"])

    problem, worst, where, marker = None, 0.0, None, None
    backup = _auto_backup()
    cmds.undoInfo(openChunk=True, chunkName="Claude %d" % time.time_ns())
    try:
        marker = _stamp_bump()
        if whole:
            free, problem = whole(drivers, changed, on_layer, state, write, turns_for)
        for _ in range(len(bones)) if not problem else ():  # from the hips outwards: each round puts right the highest bones that differ
            shown = _trip_read(bones, first, last, _same_step)
            off = {n for n in free if max(_degrees_between(_turn(shown[n][i]), new[n][i]) for i in range(count)) > 0.03}
            top = []
            for n in bones:
                p = parent[n]
                while p and p not in off:
                    p = parent[p]
                if n in off and not p:
                    top.append(n)
            if not top:
                break
            stuck = [n for n in top if not drivers[n][0]]
            if stuck:
                problem = "%s does not follow as it does in %s: %s" % (stuck[0], app, drivers[stuck[0]][1])
                break
            if any(n in state.get("last", ()) for n in top):
                problem = "%s does not reach the turn from %s" % (top[0], app)
                break
            state["last"] = top
            write(turns_for(top))
        for n in (bones if not whole else free) if not problem else ():
            for i in range(count):
                far = _apart(shown[n][i][12:15], came["world"][n][i][12:15])
                if far > worst:
                    worst, where = far, "%s at frame %d" % (n, first + i)
        if worst > 0.1:
            problem = "the rig does not follow exactly (%.2f cm at %s)" % (worst, where)
    except Exception as exc:
        problem = str(exc).strip()[:200]
    finally:
        cmds.undoInfo(closeChunk=True)
    if problem:
        if not _undo_run(marker):  # by hand then
            if state["layer"] and cmds.objExists(state["layer"]):
                cmds.delete(state["layer"])
            for plug, value in still.items():
                cmds.cutKey(plug, clear=True)
                cmds.setAttr(plug, value)
        now = _trip_read(bones, first, last)
        away = max(_apart(now[n][i][12:15], here[n][i][12:15]) for n in bones for i in range(count))
        raise ValueError("Not taken over: %s. %s" % (problem, "All of it was taken back and the animation is as it was." if away < 0.05
                                                     else "Taking it back was not complete: tell the person, and use the backup."))
    layer = state["layer"]
    for path in (out, back):  # done: the movement does not stay on the disk
        with open(path, "w") as handle:
            handle.write("{}")
    return {"changed": {n: _short(drivers[n][0]) for n in changed}, "also_keyed_to_match": [_short(c) for n, c in plan.items() if n not in changed], "frames": [first, last], "layer": layer, "auto_backup": backup, "largest_error_cm": round(worst, 4),
            "note": "Only these FK controls got keys, on their own override layer. A control that had no key also got one key with its old value, so it goes back to it. Muting or deleting the layer gives the old animation back. Bones, skin and the first animation were not touched. "
                    "Outside these frames the layer has no effect. If the clip goes on there, the change must start and end at zero, or it jumps.",
            "next": "Run %s on these frames, then look once." % ("maya_check_quality" if _smart["on"] else "maya_check_animation")}


# ---------------------------------------------------------------- A clip of another character onto this rig: by the body, not by rest poses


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


def _write_weights(skin, weights, count, rows):
    """Write whole rows {vertex: [weights]}. Straight into the skin, so Maya does not shift other bones while it is halfway. Can be undone."""
    import maya.api.OpenMayaAnim as oma
    fn = oma.MFnSkinCluster(om.MSelectionList().add(skin).getDependNode(0))
    place = [fn.indexForInfluenceObject(p) for p in fn.influenceObjects()]
    for v, row in rows.items():
        for i in range(count):
            if abs(row[i] - weights[v * count + i]) > 1e-7:
                cmds.setAttr("%s.weightList[%d].weights[%d]" % (skin, v, place[i]), row[i])


def _twin(name, names):
    """The bone of the other side by its name, or None."""
    for a, b in (("_L", "_R"), ("_l", "_r"), ("L_", "R_"), ("l_", "r_"), ("Left", "Right"), ("left", "right"), (".L", ".R")):
        for x, y in ((a, b), (b, a)):
            if len(a) == 2:
                other = name[:-2] + y if name.endswith(x) else y + name[2:] if name.startswith(x) else name.replace(x + "_", y + "_", 1) if x + "_" in name and x[0] == "_" else None
            else:
                other = name.replace(x, y, 1) if x in name else None
            if other and other != name and other in names:
                return other
    return None


def _mirror_weights(skin, shape, weights, count, to_left):
    """Mirror over the middle of the character in the pose the skin was bound in. The pose on the screen plays no part.
    Returns the new rows and how many points had no exact partner."""
    import maya.api.OpenMayaAnim as oma
    fn = oma.MFnSkinCluster(om.MSelectionList().add(skin).getDependNode(0))
    paths = fn.influenceObjects()
    names = [p.partialPathName().split("|")[-1] for p in paths]
    if len(set(names)) != len(names):
        raise ValueError("Two bones of this skin have the same name, so left and right cannot be matched safely. Nothing was changed.")
    spots = []
    for p in paths:
        m = om.MMatrix(cmds.getAttr("%s.bindPreMatrix[%d]" % (skin, fn.indexForInfluenceObject(p)))).inverse()
        spots.append((m[12], m[13], m[14]))
    if len(weights) > 12000000:
        raise ValueError("This mesh is too heavy to mirror in one step (%d points, %d bones). Nothing was changed." % (len(weights) // count, count))
    orig = [s for s in cmds.ls(cmds.listHistory(shape) or [], type="mesh", long=True) if cmds.getAttr(s + ".intermediateObject")
            and cmds.polyEvaluate(s, vertex=True) * count == len(weights)]
    if not orig:
        raise ValueError("The mesh as it was before the skin is not there any more, so it cannot be mirrored safely. Nothing was changed.")
    mesh = om.MFnMesh(om.MSelectionList().add(orig[0]).getDagPath(0))
    into = om.MMatrix(cmds.getAttr(skin + ".geomMatrix"))
    points = [om.MPoint(p) * into for p in mesh.getPoints()]
    size = max(max(p[a] for p in points) - min(p[a] for p in points) for a in range(3)) or 1.0
    near = 0.001 * size
    flip = []
    for i, name in enumerate(names):
        other = _twin(name, names)
        if other is None:
            aim = (-spots[i][0], spots[i][1], spots[i][2])
            best = min(range(count), key=lambda k: _gap(spots[k], aim))
            other = names[best] if _gap(spots[best], aim) < 0.01 * size else None
        if other is None:
            if any(weights[v * count + i] > 1e-4 for v in range(len(points))):
                raise ValueError("%s has no bone on the other side, so the skin cannot be mirrored. Nothing was changed." % name)
            other = name
        flip.append(names.index(other))
    lefts = [spots[i][0] for i, name in enumerate(names) if re.search(r"(_L|_l|\.L)$|^[Ll]_|[Ll]eft", name)]
    left = 1.0 if not lefts or sum(lefts) >= 0 else -1.0
    source = -left if to_left else left  # the side that is copied from
    grid = {}
    for i, p in enumerate(points):
        grid.setdefault((int(p.x // near), int(p.y // near), int(p.z // near)), []).append(i)

    def partner(p):
        cell, best = (int(-p.x // near), int(p.y // near), int(p.z // near)), None
        for x in (-1, 0, 1):
            for y in (-1, 0, 1):
                for z in (-1, 0, 1):
                    for k in grid.get((cell[0] + x, cell[1] + y, cell[2] + z), ()):
                        q = points[k]
                        far = _gap((q.x, q.y, q.z), (-p.x, p.y, p.z))
                        if far < near and (best is None or far < best[0]):
                            best = (far, k)
        return best[1] if best else None
    rows, loose, back = {}, 0, into.inverse()
    for v, p in enumerate(points):
        if abs(p.x) < near:  # the middle: both sides the same
            own = weights[v * count:(v + 1) * count]
            row = [0.5 * own[i] + 0.5 * own[flip[i]] for i in range(count)]
        elif p.x * source < 0:
            k = partner(p)
            if k is None:
                loose += 1
                spot = om.MPoint(-p.x, p.y, p.z)
                face = mesh.getClosestPoint(spot * back, om.MSpace.kObject)[1]
                k = min(mesh.getPolygonVertices(face), key=lambda c: points[c].distanceTo(spot))
            own = weights[k * count:(k + 1) * count]
            row = [own[flip[i]] for i in range(count)]
        else:
            continue
        if any(abs(row[i] - weights[v * count + i]) > 1e-6 for i in range(count)):
            rows[v] = row
    return rows, loose


def _fix_skin(skin, fix, vertices=None, max_influences=4, confirmed=False):
    """Measured skin fixes, as one undo step. Refused while Safety is on."""
    if _lock_on():
        raise ValueError(LOCKED)
    if not cmds.objExists(skin) or cmds.nodeType(skin) != "skinCluster":
        raise ValueError("%s is not a skin cluster. Find them with cmds.ls(type='skinCluster')." % skin)
    if not confirmed:
        raise ValueError("Nothing was changed. Tell the person exactly what will change (%s on %s) and call again with confirmed=true after a yes." % (fix, skin))
    shape, weights, count, _ = _skin_weights(skin)
    total = len(weights) // count
    ids = sorted({int(v) for v in (vertices or []) if 0 <= int(v) < total})
    chunk = "Claude skin %d" % time.time_ns()
    changed = loose = 0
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
            rows = {}
            for v in todo:
                row = weights[v * count:(v + 1) * count]
                keep = set(sorted(range(count), key=lambda i: -row[i])[:max_influences])
                whole = sum(row[i] for i in keep) or 1.0
                rows[v] = [row[i] / whole if i in keep else 0.0 for i in range(count)]
            _write_weights(skin, weights, count, rows)
            changed = len(todo)
        elif fix == "smooth":
            if not ids or len(ids) > 800:
                raise ValueError("smooth needs vertices: 1 to 800 vertex numbers of the area to soften.")
            mesh, rows = om.MItMeshVertex(om.MSelectionList().add(shape).getDagPath(0)), {}
            for v in ids:
                mesh.setIndex(v)
                near = list(mesh.getConnectedVertices())
                row = [0.5 * weights[v * count + i] + 0.5 * sum(weights[n * count + i] for n in near) / len(near) for i in range(count)]
                whole = sum(row) or 1.0
                rows[v] = [w / whole for w in row]
            _write_weights(skin, weights, count, rows)
            changed = len(ids)
        elif fix == "mirror_left_to_right" or fix == "mirror_right_to_left":
            # not Maya's copySkinWeights: it compares the pose on the screen, and spoils a good skin when the character is not in its bind pose
            rows, loose = _mirror_weights(skin, shape, weights, count, fix.endswith("to_left"))
            _write_weights(skin, weights, count, rows)
            changed = len(rows)
        else:
            raise ValueError("fix must be normalize, prune, limit, smooth, mirror_left_to_right or mirror_right_to_left.")
    finally:
        cmds.undoInfo(closeChunk=True)
    _, after, _, _ = _skin_weights(skin)
    really = sum(1 for v in range(total) if any(abs(after[v * count + i] - weights[v * count + i]) > 1e-5 for i in range(count))) if len(after) == len(weights) else None
    return {"fix": fix, "skin": skin, "vertices_considered": changed, "vertices_really_changed": really,
            **({"without_an_exact_partner": loose, "look_there": "The mesh is not the same on both sides at these points: the nearest point was used."} if loose else {}),
            "next": "Measure the weights again, then look at a bent pose. One maya_undo takes it back."}


@contextlib.contextmanager
def _auto_key_off(pause=True):
    """Auto Key would write keys of its own while the tool moves things, on the frame where the time slider stands.
    Scripts too: also when a stopped script is taken back. The person's setting is put back at the end."""
    was = pause and cmds.autoKeyframe(query=True, state=True)
    if was:
        cmds.autoKeyframe(state=False)
    try:
        yield
    finally:
        if was:
            cmds.autoKeyframe(state=True)


def _perform(request):
    args = {k: v for k, v in request.items() if k not in ("action", "token", "chat")}
    action = request.get("action")
    if action == "python":
        backup = _auto_backup()
        with _auto_key_off():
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
        "pose_hand": _smart_part("_pose_hand"),
        "write_animation": _write_animation,
        "preview_frames": _preview_frames,
        "check_scene": _check_scene,
        "check_asset": _smart_part("_check_asset"),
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
        "quality": _smart_part("_check_quality"),
        "view_sheet": _smart_part("_view_sheet"),
        "check_rig": _smart_part("_check_rig"),
        "fix_skin": _fix_skin,
        "delete_files": _delete_files,
        "close_windows": _close_windows,
        "motion_trail": _motion_trail,
        "blender_trip": _blender_trip,
        "motion": _smart_part("_motion"),
        "tool_window": _tool_window,
        "tool_run": _run_tool_window,
        "studio_info": _studio_info,
        "studio_save": _studio_save,
    }
    if action not in actions:
        raise ValueError("Unknown action: %s" % action)
    with _auto_key_off(action not in ("tool_window", "tool_run", "animo")):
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


# what was asked, and whether the animation was checked since the last change. looks: how often the whole animation was watched from all sides
_job = {"task": "", "unchecked": False, "rounds": 0, "learned": {}, "looks": 0, "measured": None, "camera": None, "camera_said": ""}


def _to_watch():
    """Strict rule for every animation: watched twice from start to end, from all sides, and the last time after the last change. Says the next step."""
    if not _job["unchecked"]:
        return None
    if not _smart["on"]:
        _job["unchecked"] = False
        return "Check it once before you say it is done: maya_check_animation on the controls you keyed, then one look with maya_screenshot."
    if not _job["measured"]:
        return "Not finished: run maya_check_quality on all animated frames (it plays every frame), then maya_view_sheet play=[first, last]. Viewing %d of 2 is still open." % (min(_job["looks"], 1) + 1)
    return "Not finished: viewing %d of 2 is still open. Now maya_view_sheet play=[%g, %g]: the whole animation from side, front, back and top." % ((min(_job["looks"], 1) + 1,) + tuple(_job["measured"]))


MODELS = re.compile(r"\bpoly(?!Evaluate|Info|ListComponentConversion|ColorPerVertex|UVOverlap|Select|Options)[A-Z]\w+\s*\(")
SHADES = re.compile(r"shadingNode|colorSpace|fileTextureName|\bhyperShade\s*\(")
ANIMATES = re.compile(r"setKeyframe|pasteKey|cutKey|keyTangent|\bkeyframe\s*\([^)]*(edit|\be)\s*=\s*True")


def _after_change(request, data):
    """Remember that animation changed, and say in the reply that the job is not finished until it was checked."""
    action = request.get("action")
    if action == "save" and isinstance(data, dict) and _job["unchecked"]:
        data["next"] = "Saved. " + str(_to_watch() or "")
    if isinstance(data, dict) and data.get("locked"):
        return data
    if not isinstance(data, dict) or action not in ("python", "set_keyframes", "pose_hand", "write_animation", "fix", "animo", "tool_run") and not (action == "blender_trip" and data.get("layer")):
        return data
    if action == "tool_run" and not re.search(r"retarget|rebake", json.dumps(request, default=str), re.I):
        return data
    if data.get("error"):
        if "undone" in str(data["error"]):
            data["next"] = "That step was undone. If earlier steps of this job make no sense without it, take them out too with maya_undo, and tell the person."
        return data
    if action != "python" or (data.get("changed", {}).get("scene_edited") and ANIMATES.search(str(request.get("code", "")))):
        _job.update(unchecked=True, measured=None)
        data["next"] = "When the parts are in: " + _to_watch()
    elif action == "python" and data.get("changed", {}).get("scene_edited"):
        code = str(request.get("code", ""))
        kind = "model" if MODELS.search(code) else "textures" if SHADES.search(code) else None
        if kind and _smart["on"]:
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
    return {"bridge_version": VERSION, "maya_id": _me, "update_available": _latest[0], "running": running,
            "running_seconds": int(time.time() - since) if running else 0,
            "last_finished": last, "tool_run": tool_run, "delete_question": _delete_state.get("state")}


_inside = [False]  # a command is really running on Maya's main thread now
_half_told = [False]
_right_chat = [0.0]  # when a chat side of this same version was last heard


def _half_updated(chat):
    """The chat side and this plug-in come from two different versions: an update stopped halfway. Then nothing runs, only the way out is told."""
    old_chat = _version_tuple(chat or "0") < _version_tuple(VERSION)
    twice = old_chat and time.time() - _right_chat[0] < 86400  # the new one is there too: an old copy was left behind in Claude
    way = ("remove the old copy: in Claude open Settings > Extensions, uninstall the older Wrapline MCP for Maya, then quit Claude completely and open it again" if twice else
           "quit Claude and ChatGPT (and Antigravity, DeepSeek, OpenCode) completely, also the icon beside the clock, and open them again" if old_chat else "save, close every Maya and open it again")

    def tell():
        _dialog("Update not finished", "Wrapline MCP is %s in the chat app and %s in Maya, so nothing was run.\n\nPlease %s.\n\nStill the same? "
                "Run the setup once more." % (chat or "an older version", VERSION, way), [("OK", True, None)], alert=True)
    if not _half_told[0]:
        _half_told[0] = True
        maya.utils.executeDeferred(tell)
    return {"ok": False, "error": "UPDATE NOT FINISHED, so nothing was run: Wrapline MCP is %s in the chat app but %s in Maya. Ask the person to %s. Still the same after that: "
            "run the setup again (1_START_HERE from the newest download). Do not work around it and do not repeat the call before that." % (chat or "an older version", VERSION, way)}


def _sendable(value, inside=()):
    """The answer in a form that can always be sent: a script may return keys, numbers or text that JSON does not know."""
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if value - value == 0 else str(value)
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if id(value) in inside or len(inside) > 60:
        return "..."
    inside += (id(value),)
    try:
        if isinstance(value, dict):
            return {_sendable(k if isinstance(k, str) else str(k)): _sendable(v, inside) for k, v in value.items()}
        if isinstance(value, (list, tuple, set, frozenset)):
            return [_sendable(v, inside) for v in value]
        return _sendable(str(value))
    except Exception:
        return "(could not be shown)"


def _run_guarded(request):
    """Run on Maya's main thread, but never leave Claude waiting on a stuck Maya."""
    action = request.get("action")
    if request.get("chat") != VERSION and action != "undo":
        return _half_updated(re.sub(r"[^0-9.]", "", str(request.get("chat") or ""))[:12])
    _right_chat[0] = time.time()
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
        _inside[0] = True
        try:
            job["reply"] = _safe_handle(request)
        finally:
            _inside[0] = False
            try:  # whatever goes wrong with the answer, Maya must count as free again
                reply = job["reply"] = _sendable(job["reply"]) or {"ok": False, "error": "The command was interrupted."}
                summary = {"action": action, "ok": reply["ok"], "detail": json.dumps(reply.get("data", reply.get("error")))[:2000]}
            except Exception as fault:
                reply = job["reply"] = {"ok": False, "error": "The command ran, but its answer could not be sent (%s). Look at the scene before running it again." % type(fault).__name__}
                summary = {"action": action, "ok": False, "detail": reply["error"]}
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
                maya.utils.executeDeferred(_stop_now)
                reply = {"ok": False, "error": "The computer slept, so the bridge stopped. "
                                               "Ask the person to choose Wrapline MCP > Start bridge."}
            elif request.get("action") == "late":
                with _guard:
                    late, _state["late"] = _state["late"], None
                reply = {"ok": True, "data": late}
            elif request.get("action") == "status":
                reply = {"ok": True, "data": _status()}
            else:
                with _my_turn(request.get("action")):
                    reply = _run_guarded(request)
        except Exception:
            reply = {"ok": False, "error": traceback.format_exc()}
        try:
            conn.sendall((json.dumps(_sendable(reply)) + "\n").encode("utf-8"))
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
        ticks = [0]

        def blink():
            wanted = MENU_TITLE + (" " * 20 if _latest[0] and sys.platform != "darwin" else "")
            if running and _slept():
                _stop_now()  # turns the dot red
                return
            if running and _wanted[0] and (_live["server"] is None or _live["server"].fileno() == -1):
                _heal_bridge()  # turned off by something that was not the menu
                return
            ticks[0] += 1
            if running and ticks[0] % 5 == 0:  # every three seconds is enough
                _tell_line()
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
    """The menu line. Refuses everything that is not the person's own hand."""
    if not _by_person():
        cmds.warning(ONLY_PERSON)
        return
    _person_at[0] = 0.0
    _stop_now()


def start_bridge():
    if not _by_person():
        cmds.warning(ONLY_PERSON)
        return
    _person_at[0] = 0.0
    _start_now()


_live = {"server": None, "token": "", "port": PORT, "scene": None}  # the bridge the person started


def _line_file(port):
    return os.path.join(os.path.dirname(TOKEN_FILE), ".claude_maya_%d.json" % port)


def _tell_line():
    """A small note beside the key: which Maya listens where, with which scene. Only this computer reads it."""
    scene = cmds.file(query=True, sceneName=True) or ""
    if _live["server"] is None or scene == _live["scene"] and os.path.exists(_line_file(_live["port"])):
        return
    _live["scene"] = scene
    try:
        with open(_line_file(_live["port"]), "w", encoding="utf-8") as handle:
            json.dump({"port": _live["port"], "maya": _me, "pid": os.getpid(), "token": _live["token"], "path": scene,
                       "scene": os.path.basename(scene) or "unsaved scene", "version": cmds.about(version=True)}, handle)
    except OSError:
        pass


def _heal_bridge():
    """The person has the bridge on. Whatever a script did to its socket, key or menu is put right again."""
    if not _wanted[0]:
        return
    server = _live["server"]
    if server is None or server.fileno() == -1:
        _start_now(again=True)
    elif getattr(builtins, "_claude_maya_server", None) is not server:
        builtins._claude_maya_server = server
    try:
        if _live["token"] and _token() != _live["token"]:
            with open(TOKEN_FILE, "w") as handle:
                handle.write(_live["token"])
    except OSError:
        pass
    if not cmds.about(batch=True) and not cmds.menu(MENU, exists=True):
        _add_menu()  # else the person could not switch it off


def _stop_now(tidy=True):
    if _run_started[0]:  # found by a script under a hidden name: still no
        raise RuntimeError(ONLY_PERSON)
    _wanted[0] = False
    scene = cmds.file(query=True, sceneName=True) if tidy else ""
    if (scene in _backed_up or scene in _recovered) and not cmds.file(query=True, modified=True):
        _clean_copies(finished=True)  # the main file is up to date
    builtins._claude_maya_asleep = None
    _show_dot(False)
    server = getattr(builtins, "_claude_maya_server", None) or _live["server"]
    if _live["server"]:  # only its own note: the same number can belong to another Maya
        try:
            os.remove(_line_file(_live["port"]))
        except OSError:
            pass
    _live["server"] = None
    if server:
        try:
            server.shutdown(socket.SHUT_RDWR)  # wakes accept() so the port is freed
        except OSError:
            pass
        server.close()
        builtins._claude_maya_server = None
        print("Claude bridge stopped.")


def _start_now(again=False):
    _stop_now(tidy=not again)
    if not _inside[0]:  # the person starts it and Maya is free: nothing old can still be running
        with _guard:
            _state["running"] = None
    server, port = None, None
    for port in sorted(PORTS, key=lambda p: p != _live["port"]):  # its own line first, then the next free one
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt":  # allow quick restart; on Windows this would let two Mayas share the port
                server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind((HOST, port))
            server.listen(4)
            break
        except OSError:
            server.close()
            server = None
    if server is None:
        cmds.warning("Claude bridge not started: %d Mayas have it on already. Stop it in one of them first." % len(PORTS))
        return
    builtins._claude_maya_server = server
    _live.update(server=server, token=_token(), port=port, scene=None)
    _tell_line()
    _watch_saves()
    _wanted[0] = True
    builtins._claude_maya_asleep = _asleep_total()
    threading.Thread(target=_serve, args=(server, _token()), daemon=True).start()
    _show_dot(True)
    scene = cmds.file(query=True, sceneName=True)
    if scene:
        _tidy(_backup_folder(scene))
    _tell_about_crash()
    print("Claude bridge listening on %s:%d" % (HOST, port))


MENU = "claudeBridgeMenu"
MENU_TITLE = "Wrapline MCP    "  # the spaces leave room for the status dot, clear of the next menu
START_ITEM, STOP_ITEM, CHECK_ITEM = "wraplineStartItem", "wraplineStopItem", "wraplineCheckItem"
_line_jobs = {}  # menu item name: what it runs
_ORIGIN = "WL-AEF79264803E-wrapline-maya-mcp"  # proof of origin, not used by the code
VERSION = "1.6.7"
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
            class HandButton(QtWidgets.QPushButton):
                hand = False

                def mouseReleaseEvent(self, event):
                    self.hand = event.spontaneous()
                    super(HandButton, self).mouseReleaseEvent(event)
                    self.hand = False
            self.update_button = HandButton()
            self.update_button.setCursor(Qt.PointingHandCursor)
            self.update_button.setFont(_font(QtGui, 12, 600))
            self.update_button.setFixedHeight(32)
            self.update_button.setStyleSheet(
                "QPushButton { background: #E5484D; color: #FFFFFF; border: none; border-radius: 8px; font-size: 12px; }"
                "QPushButton:hover { background: #F2666A; } QPushButton:pressed { background: #C93A3F; }")
            self.update_button.clicked.connect(lambda *_: self.update_button.hand and (self.window().close(), _later(_start_update, 0)))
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


_person_at = [0.0]      # when a real mouse button or key was last used on Wrapline's own menu
_drawn_menu = [False]   # True: the menu is drawn here, so a real click can be told from a script's
_wanted = [False]       # the person switched the bridge on and not off again
ONLY_PERSON = "Only the person may start or stop the Wrapline MCP bridge, by hand in Maya: Wrapline MCP menu."


def _by_person():
    """True only if a hand did it. A script that runs, or one that was put off until later, has no real click behind it."""
    if _run_started[0]:
        return False
    if _drawn_menu[0]:
        return time.time() - _person_at[0] < 3
    return time.time() - _last_script[0] > 5  # Maya's plain menu (macOS) does not tell: then no script may have run just before


def _key_watch(QtCore, menu):
    class Keys(QtCore.QObject):
        def eventFilter(self, _, event):
            if event.type() == QtCore.QEvent.KeyPress and event.spontaneous():
                _person_at[0] = time.time()
            return False
    return Keys(menu)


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
            if not event.spontaneous():  # made by a script, not by a hand
                event.accept()
                return
            if event.button() == Qt.LeftButton and self.rect().contains(event.pos()):
                if press and (read is None or event.pos().x() < self.width() - 56):
                    self.parentWidget().close()
                    _person_at[0] = time.time()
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
                    menu.installEventFilter(_key_watch(QtCore, menu))
                    switches = {LOCK_ITEM: (_lock_on, _set_lock), CHECK_ITEM: (_update_check_on, _update_notice)}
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
                            holder.triggered.connect(lambda *_, job=job: _by_person() and _later(job, 0))  # Enter on the keyboard
                        menu.hovered.connect(row.light)
                        menu.insertAction(old[0], holder)
                        cmds.menuItem(item, edit=True, visible=False)  # the drawn line takes its place
                        rows.append(row)
                        lines[item] = holder
                    builtins._claude_maya_rows = rows
                    builtins._claude_maya_lines = lines
                    _drawn_menu[0] = bool(lines)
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


def _progress_bar(QtCore, QtGui, QtWidgets):
    """A slim bar that glides to its value, with a soft light running over it while something is going on."""
    class Bar(QtWidgets.QWidget):
        def __init__(self):
            super(Bar, self).__init__()
            self.setFixedSize(320, 8)
            self.goal, self.value, self.light, self.last = 0.0, 0.0, 0.0, time.time()
            self.clock = QtCore.QTimer(self)
            self.clock.timeout.connect(self.step)
            self.clock.start(16)

        def step(self):
            now = time.time()
            passed, self.last = min(0.1, now - self.last), now
            self.value += (self.goal - self.value) * (1 - math.exp(-passed * 5))
            self.light = (self.light + passed / 1.4) % 1.0
            self.update()

        def paintEvent(self, event):
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(QtCore.Qt.NoPen)
            painter.setBrush(QtGui.QColor("#17181A"))
            painter.drawRoundedRect(QtCore.QRectF(self.rect()), 4, 4)
            wide = self.width() * max(0.0, min(1.0, self.value))
            if wide >= 1:
                full = QtCore.QRectF(0, 0, max(8.0, wide), self.height())
                colours = QtGui.QLinearGradient(0, 0, self.width(), 0)
                colours.setColorAt(0, QtGui.QColor("#3D8BFF"))
                colours.setColorAt(1, QtGui.QColor("#48D1C9"))
                painter.setBrush(colours)
                painter.drawRoundedRect(full, 4, 4)
                middle = -60 + (self.width() + 120) * self.light
                shine = QtGui.QLinearGradient(middle - 50, 0, middle + 50, 0)
                for at, strength in ((0, 0), (0.5, 110), (1, 0)):
                    shine.setColorAt(at, QtGui.QColor(255, 255, 255, strength))
                painter.setBrush(shine)
                painter.drawRoundedRect(full, 4, 4)
            painter.end()
    return Bar()


def _card(subtitle, message, buttons, on_close=None, on_top=False, alert=False, bar=False, extra=None):
    """Wrapline pop-up: a dark frameless card. It never blocks Maya or the bridge."""
    QtCore, QtGui, QtWidgets, window = _qt()
    Qt = QtCore.Qt

    class Button(QtWidgets.QAbstractButton):
        def __init__(self, text, kind):
            super(Button, self).__init__()
            self.setText(text)
            self.kind, self.glow, self.hand = kind, 0.0, False  # hand: a real mouse or key is pressing it now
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

        def mouseReleaseEvent(self, event):
            if event.spontaneous():  # click() or a made-up event of a script does nothing
                self.hand = True
            super(Button, self).mouseReleaseEvent(event)
            self.hand = False

        def keyReleaseEvent(self, event):
            if event.spontaneous():
                self.hand = True
            super(Button, self).keyReleaseEvent(event)
            self.hand = False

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
            if bar:
                self.bar = _progress_bar(QtCore, QtGui, QtWidgets)
                self.status = label("", "#8F96A3", 12)
                self.status.setFixedWidth(320)
                body.addWidget(self.bar)
                body.addSpacing(8)
                body.addWidget(self.status)
                body.addSpacing(16)
            if extra:
                extra(self, body, label)
            row = QtWidgets.QHBoxLayout()
            row.setSpacing(10)
            row.addStretch(1)
            for name, primary, action in buttons:
                button = Button(name, "danger" if primary == "danger" else "primary" if primary else "plain")
                button.clicked.connect(lambda *_, run=action, b=button: b.hand and self.leave(run))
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


def _dialog(subtitle, message, buttons, on_close=None, on_top=False, alert=False, question=False, bar=False, extra=None):
    """Show a Wrapline pop-up. buttons: (name, look, action or None); look is False, True (blue) or "danger" (red).
    on_top: above other programs, with a flash in the taskbar, for a question that is waiting for the person."""
    if not question and _delete_state.get("state") == "waiting" and getattr(builtins, "_claude_maya_dialog", None) is not None:
        return  # a delete question is open: nothing else may cover or replace it
    _close_dialog()
    try:
        card = _card(subtitle, message, buttons, on_close, on_top, alert, bar, extra)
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


# --- Sign in: optional, the mail ID is enough. It sits in About. Everything else works without it ---
GATE = os.environ.get("WRAPLINE_GATE") or "https://script.google.com/macros/s/AKfycbzw_LxFUGlCf_VWyTl8NmNwFWxaKPVvgnuhvSLHFCqrX4nMhdkDk8Z6ZmBuspEoZ8-7/exec"
SIGNED_FILE = os.path.join(os.path.dirname(TOKEN_FILE), ".wrapline_pro.json")
MAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def _signed():
    try:
        with open(SIGNED_FILE, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if data.get("key") and data.get("mail") else {}
    except Exception:
        return {}


def _curl():
    """The system's own curl by its full path, so a program of that name in some folder is never run instead."""
    own = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe") if os.name == "nt" else "/usr/bin/curl"
    return own if os.path.isfile(own) else shutil.which("curl") or shutil.which("curl.exe")


def _ask_gate(data, done):
    """Send one small request to the Wrapline gate with the system's own curl; done(answer) comes later on Maya's main thread. Nothing blocks."""
    QtCore = _qt()[0]
    curl = _curl()
    if not curl or not GATE.startswith("https://"):
        done({"ok": False, "why": "setup"})
        return
    proc = subprocess.Popen([curl, "-s", "-f", "-L", "-m", "25", "--proto", "=https", "--proto-redir", "=https", "-H", "content-type: text/plain;charset=utf-8", "--data-binary", "@-", GATE],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    proc.stdin.write(json.dumps(data).encode("utf-8"))
    proc.stdin.close()
    began = time.time()

    def poll():
        if proc.poll() is None:
            if time.time() - began > 28:
                proc.kill()
                done({"ok": False, "why": "net"})
            else:
                QtCore.QTimer.singleShot(250, poll)
            return
        try:
            done(json.loads(proc.stdout.read().decode("utf-8")))
        except Exception:
            done({"ok": False, "why": "net"})
    QtCore.QTimer.singleShot(250, poll)


SIGN_WORDS = {"mail": "That does not look like a mail ID.", "invited": "This mail ID is not invited. Check the spelling or write to support@wrapline.in.",
              "full": "This mail ID is already used on its number of computers. Write to support@wrapline.in.", "tries": "Too many tries. Please wait 15 minutes.",
              "error": "Something went wrong at Wrapline. Please try again in a minute.",
              "net": "No answer. Is this computer online?", "setup": "Sign-in is not set up in this copy."}


def _sign_in():
    """The sign-in card: only the mail ID. It sends by itself when the mail ID is complete; Enter works too and tries again."""
    if _signed():
        _about()
        return
    QtCore, QtGui, QtWidgets, _ = _qt()
    state = {"busy": False}

    def fields(card, body, label):
        mail, note = QtWidgets.QLineEdit(), label("", "#8F96A3", 12)
        mail.setPlaceholderText("Your mail ID")
        mail.setFixedSize(320, 38)
        mail.setStyleSheet("QLineEdit { background: #17181A; color: #F4F6FA; border: 1px solid #42454B; border-radius: 8px; padding: 0 12px; font-size: 13px; } QLineEdit:focus { border-color: #3D8BFF; }")
        body.addWidget(mail)
        body.addSpacing(10)
        note.setFixedSize(320, 36)  # room for two lines, so the card never changes its size
        note.setWordWrap(True)
        note.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        body.addWidget(note)
        body.addSpacing(14)
        wait = QtCore.QTimer(card)
        wait.setSingleShot(True)

        def say(text, bad=False):
            note.setText(text)
            note.setStyleSheet(note.styleSheet().replace("#8F96A3", "#F2666A") if bad else note.styleSheet().replace("#F2666A", "#8F96A3"))

        def send():
            wait.stop()
            text = mail.text().strip().lower()
            if state["busy"]:  # still typing while the first answer is on its way: look again after it
                wait.start(700)
                return
            if not MAIL.match(text):
                return
            if not _computer():
                say("This computer's system number could not be read. Write to support@wrapline.in.", True)
                return
            state["busy"] = True
            say("Signing in...")

            def answer(got):
                state["busy"] = False
                if not card.isVisible():
                    return
                if got.get("ok") and got.get("key"):
                    with os.fdopen(os.open(SIGNED_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as handle:  # for this user only
                        json.dump({"mail": text, "key": got["key"]}, handle)
                    _dialog("Signed in", "You are signed in as %s.\n\nClose Claude, ChatGPT, Antigravity, DeepSeek or OpenCode fully, open it again and start a new chat." % text, [("Done", True, None)])
                elif mail.text().strip().lower() == text:
                    say(SIGN_WORDS.get(got.get("why"), SIGN_WORDS["error"]), True)
            _ask_gate({"do": "join", "mail": text, "pc": _computer(), "name": platform.node()[:40]}, answer)
        wait.timeout.connect(send)
        mail.textEdited.connect(lambda *_: (say(""), wait.start(2200)))
        mail.returnPressed.connect(send)
        QtCore.QTimer.singleShot(300, mail.setFocus)
    _dialog("Sign in", "Type your mail ID.", [("Close", False, None)], extra=fields)


def _computer():
    """A fingerprint of this computer's own system number. The key only works together with it, so a copied key is useless elsewhere."""
    import hashlib
    number = ""
    try:
        if os.name == "nt":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as place:
                number = str(winreg.QueryValueEx(place, "MachineGuid")[0])
        else:
            text = subprocess.check_output(["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], timeout=5).decode("utf-8", "replace")
            number = re.search(r'"IOPlatformUUID" = "([^"]+)"', text).group(1)
    except Exception:
        number = ""
    return hashlib.sha256(("wrapline|" + number.strip().lower()).encode("utf-8")).hexdigest() if number.strip() else ""


def _sign_out():
    key = _signed().get("key")
    try:
        os.remove(SIGNED_FILE)
    except OSError:
        pass
    _drop_smart()
    if key:
        _ask_gate({"do": "leave", "key": key}, lambda got: None)
    _about()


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


def _known_retired():
    """What the last check said, so it also counts without internet."""
    if cmds.optionVar(exists="wraplineRetired"):
        _set_retired(cmds.optionVar(query="wraplineRetired"))


def _known_update():
    """A newer version seen earlier on this computer, so the red mark is there at once when Maya opens, also offline."""
    found = cmds.optionVar(query="wraplineLatest") if cmds.optionVar(exists="wraplineLatest") else ""
    return found if found and _update_check_on() and _is_newer(found) else None


def _open_update_page():
    webbrowser.open(RELEASE_URL)


RELEASE_API = "https://api.github.com/repos/imajoy/wrapline-maya-mcp/releases/latest"
RELEASE_FILES = "https://github.com/imajoy/wrapline-maya-mcp/releases/"  # nothing is ever fetched from anywhere else
_updating = [False]


def _desktop():
    try:
        found = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.DesktopLocation)  # also when OneDrive holds the Desktop
        if found and os.path.isdir(found):
            return found
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), "Desktop")


def _pick_release(text, name):
    """From GitHub's answer: version, address, size and fingerprint of our file. None if anything is missing or not ours."""
    try:
        told = json.loads(text)
        one = [a for a in told["assets"] if a["name"] == name][0]
        print_ = re.match(r"^sha256:([0-9a-f]{64})$", str(one.get("digest") or "")).group(1)
        if not one["browser_download_url"].startswith(RELEASE_FILES + "download/") or not 20000 < int(one["size"]) < 200000000:
            return None
        return {"version": re.match(r"^v?(\d+\.\d+\.\d+)$", str(told["tag_name"])).group(1), "url": one["browser_download_url"], "size": int(one["size"]), "sha": print_}
    except Exception:
        return None


def _pick_sums(text, name):
    """The same from the small list of fingerprints beside the release, for networks where GitHub's API does not answer."""
    found = re.search(r"^([0-9a-f]{64})\s+\*?%s\s*$" % re.escape(name), text, re.M)
    return {"version": ".".join(map(str, _version_tuple(_latest[0] or ""))), "url": RELEASE_FILES + "latest/download/" + name, "size": 0, "sha": found.group(1)} if found else None


def _unpack(zip_path, folder, start):
    """Only called when the fingerprint is right. Returns the setup file to start."""
    import zipfile
    with zipfile.ZipFile(zip_path) as pack:
        for item in pack.infolist():
            target = os.path.normpath(os.path.join(folder, item.filename))
            if not target.startswith(os.path.normpath(folder) + os.sep):
                raise ValueError("a file in the download points outside its folder")
        pack.extractall(folder)
    for root, _, files in os.walk(folder):
        for name in files:
            if name.endswith((".command", ".sh")):
                os.chmod(os.path.join(root, name), 0o755)
        if start in files:
            return os.path.join(root, start)
    raise ValueError("the setup is missing in the download")


def _run_setup(path, folder=""):
    """Start the setup in its own window. It must not inherit Maya's settings: Claude is opened again by it and would get them too."""
    clean = {k: v for k, v in os.environ.items() if not re.match(r"(PYTHON|MAYA|QT_|QML|MTOA|ARNOLD|XBMLANGPATH|TCL|TK_)", k.upper())}
    home = os.path.normcase(os.environ.get("MAYA_LOCATION", "") or "?")
    clean["PATH"] = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if not os.path.normcase(p).startswith(home))
    if os.name == "nt":
        subprocess.Popen('cmd.exe /c ""%s""' % path, env=clean, cwd=folder or os.path.dirname(path),  # quoted, also for names with & or spaces
                         creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    else:
        subprocess.Popen(["open", path], env=clean, cwd=folder or os.path.dirname(path))


def _start_update(*_):
    """The person pressed Update: fetch the new version to the Desktop, check that it is the real one, unpack it, start the setup.
    The person stays in Maya and sees how far it is. A curl process does the fetching, so nothing in Maya waits."""
    if _run_started[0] or _updating[0]:
        return
    busy = os.path.join(os.path.dirname(TOKEN_FILE), ".claude_maya_updating.json")
    try:
        with open(busy, encoding="utf-8") as handle:
            other = json.load(handle)
        if other["maya"] != _me and 0 <= time.time() - other["time"] < 900 and _is_running(other["pid"]):
            _dialog("Update", "Another Maya is already updating Wrapline MCP. This Maya gets the new version with it.", [("OK", True, None)])
            return
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        with open(busy, "w", encoding="utf-8") as handle:
            json.dump({"maya": _me, "pid": os.getpid(), "time": time.time()}, handle)
    except OSError:
        pass
    windows = os.name == "nt"
    name = "Wrapline_MCP_for_Maya_%s.zip" % ("Windows" if windows else "Mac")
    start = "1_START_HERE_Windows.bat" if windows else "1_START_HERE_Mac.command"
    curl = _curl()
    desk = _desktop()
    try:
        with tempfile.TemporaryFile(dir=desk):
            pass
    except OSError:  # Windows or the studio protects the Desktop: then the Temp folder, so the update still works
        desk = tempfile.gettempdir()
    target = os.path.join(desk, name)
    part = "%s.%s.part" % (target, _me)
    now = {"proc": None, "stopped": False, "release": None, "tries": 1}

    def stop(*_):
        now["stopped"], _updating[0] = True, False
        try:
            os.remove(busy)
        except OSError:
            pass
        if now["proc"] and now["proc"].poll() is None:
            now["proc"].kill()
        _later(lambda: os.path.exists(part) and os.remove(part), 0.5)

    def failed(why, again=False):
        if now["stopped"]:
            return
        if again and now["tries"] < 3:  # a short drop of the network: once more by itself
            now["tries"] += 1
            show(0.04, "No answer. Trying again (%d of 3)" % now["tries"])
            step(ask, 3000)
            return
        stop()
        _dialog("Update", "The update was not installed: %s.\n\nNothing was changed. Try again, or get it from the download page." % why,
                [("Close", False, None), ("Download page", True, _open_update_page)], alert=True)

    if not curl:
        _open_update_page()
        return
    _updating[0] = True
    box = {"card": None}

    def open_card():
        _dialog("Updating to %s" % (_latest[0] or "the newest version"),
            "You can go on working. When it is ready, Maya and your AI apps (Claude, ChatGPT, Antigravity) close, get the new version and open again. "
            "Maya asks first if a scene is not saved.", [("Cancel", False, stop)], on_close=stop, bar=True)
        found = getattr(builtins, "_claude_maya_dialog", None)
        box["card"] = found if hasattr(found, "bar") else None

    open_card()
    if box["card"] is None:
        _updating[0] = False
        _open_update_page()
        return

    def seen():
        try:
            return box["card"] is not None and box["card"].isVisible() and getattr(builtins, "_claude_maya_dialog", None) is box["card"]
        except RuntimeError:  # Qt has already removed it
            return False

    def show(part_done, words):
        if seen():
            box["card"].bar.goal = part_done
            box["card"].status.setText(words)

    def step(job, wait=120):
        def run():
            try:
                if now["stopped"]:
                    return
                job()
            except Exception as exc:
                traceback.print_exc()
                failed(str(exc).strip()[:120] or "something went wrong")
        QtCore.QTimer.singleShot(wait, run)

    def fetch(address, more, seconds):
        now["began"] = time.time()
        now["proc"] = subprocess.Popen([curl, "-s", "-f", "-L", "--proto", "=https", "--proto-redir", "=https", "-m", str(seconds), "-A", "wrapline-maya-mcp"] + more + [address],
                                       stdout=subprocess.PIPE if "-o" not in more else subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def ask():
        show(0.04, "Looking for the newest version")
        listing = os.path.join(tempfile.gettempdir(), "wrapline_release_%s.json" % _me)
        now["listing"] = listing
        fetch(RELEASE_API, ["-o", listing], 15)
        step(lambda: answer(False))

    def answer(second):
        if now["proc"].poll() is None:
            step(lambda: answer(second))
            return
        text = ""
        if os.path.exists(now["listing"]):
            with open(now["listing"], encoding="utf-8", errors="replace") as handle:
                text = handle.read()
            os.remove(now["listing"])
        now["release"] = (_pick_sums if second else _pick_release)(text, name)
        if now["release"] is None and not second:
            fetch(RELEASE_FILES + "latest/download/SHA256SUMS.txt", ["-o", now["listing"]], 15)
            step(lambda: answer(True))
            return
        if now["release"] is None:
            failed("the download could not be reached. Is this computer online", True)
            return
        if now["release"]["version"] and not _is_newer(now["release"]["version"]):
            stop()
            if _latest[0] and _is_newer(_latest[0]):
                _dialog("Update", "Version %s is being published right now. Please try again in a few minutes." % _latest[0], [("OK", True, None)])
                return
            _dialog("Update", "You have the newest version, %s." % VERSION, [("OK", True, None)])
            return
        fetch(now["release"]["url"], ["-o", part], 600)
        step(load)

    def load():
        size, done = now["release"]["size"], os.path.getsize(part) if os.path.exists(part) else 0
        words = "%.1f MB" % (done / 1e6) if done > 1e6 else "%d KB" % (done // 1000)
        show(0.08 + 0.72 * (min(1.0, done / float(size)) if size else 0.5), "Downloading to the Desktop  %s" % words)
        if now["proc"].poll() is None:
            step(load)
        elif now["proc"].returncode:
            failed("the download stopped before the end", True)
        else:
            show(0.86, "Checking the download")
            step(check, 700)

    def check():
        import hashlib
        with open(part, "rb") as handle:
            real = hashlib.sha256(handle.read()).hexdigest()
        if not secrets.compare_digest(real, now["release"]["sha"]):
            failed("the file is not the one Wrapline published, so it was not opened", True)
            return
        os.replace(part, target)
        show(0.94, "Unpacking")
        step(unpack, 500)

    def unpack():
        folder = os.path.join(desk, "Wrapline_MCP_for_Maya_%s" % (now["release"]["version"] or "new"))
        now["setup"] = _unpack(target, folder, start)
        show(1.0, "Ready")
        step(lambda: countdown(5), 600)

    def begin():
        _updating[0] = False
        _run_setup(now["setup"])

    def countdown(left):
        if not seen():  # another pop-up took its place: Maya never closes without the person seeing it come
            other = getattr(builtins, "_claude_maya_dialog", None)
            try:
                busy = other is not None and other.isVisible()
            except RuntimeError:
                busy = False
            if not busy:  # answered or closed: the bar comes back and counts down again
                open_card()
            step(lambda: countdown(5), 1500)
            return
        if _state["running"] or _tool_state.get("state") == "running":
            show(1.0, "Ready. Claude is still working in this Maya, the setup starts right after")
            step(lambda: countdown(5), 1000)
        elif left:
            show(1.0, "Ready. The setup starts in %d" % left)
            step(lambda: countdown(left - 1), 1000)
        else:
            show(1.0, "Starting the setup")
            begin()
            step(lambda: seen() and box["card"].leave(), 900)

    step(ask, 350)


def _when_calm(job, steady=10, tries=1200):
    """Run job when Maya has really finished opening: its window stands still, nothing else is open and it answers quickly, for 5 seconds
    in a row. A pop-up shown while Maya still builds its windows flickers. Never calm for 10 minutes: not shown, the mark in the menu stays."""
    seen = {"place": None, "calm": 0, "left": tries, "at": time.time()}

    def look():
        now = time.time()
        late, seen["at"] = now - seen["at"], now
        seen["left"] -= 1
        try:
            app = QtWidgets.QApplication.instance()
            window = seen["window"] = seen.get("window") or _qt()[3]  # kept: a dropped wrapper can take widgets with it
            place = (window.x(), window.y(), window.width(), window.height())
            other = getattr(builtins, "_claude_maya_dialog", None)
            try:
                other = other is not None and other.isVisible()
            except RuntimeError:  # its window is gone already
                other = False
            calm = (late < 1.0 and place == seen["place"] and window.isVisible() and window.isEnabled() and not window.isMinimized()
                    and app.activeModalWidget() is None and app.activePopupWidget() is None and not other
                    and not cmds.play(query=True, state=True))
            seen["place"] = place
        except Exception:
            calm = False
        seen["calm"] = seen["calm"] + 1 if calm else 0
        if seen["calm"] >= steady:
            job()
        elif seen["left"] > 0:
            _later(look, 0.5)

    _later(look, 0.5)


def _show_update(found, ask=False):
    """On Maya's main thread: the red mark in the menu, and a pop-up once each time Maya is opened."""
    try:
        _latest[0] = found
        cmds.optionVar(stringValue=("wraplineLatest", found))
        if cmds.menuItem(UPDATE_ITEM, exists=True):
            cmds.menuItem(UPDATE_ITEM, edit=True, label="Update to %s" % found, visible=sys.platform == "darwin")
        if ask or not _update_told[0]:
            _update_told[0] = True

            def tell():
                _dialog("Update available", "Version %s is out. You have %s%s." % (found, VERSION, " (test copy)" if TEST_COPY else ""),
                        [("Later", False, None), ("Update", "danger", lambda: _later(_start_update, 0.25))], alert=True)
            tell() if ask else _when_calm(tell)
    except Exception:
        traceback.print_exc()


def _check_update(ask=False, second=False):
    """Each time Maya opens, or when the person asks. Asks the system's own curl program (a separate process, not a Python thread) and polls it
    with a Qt timer on Maya's main thread. Nothing blocks and nothing runs in the background inside Maya; it never
    fails loudly: offline, blocked or no curl means no notice."""
    try:
        quiet = not ask and not _update_check_on()  # switched off: no notice about new versions, only whether this one is still supported
        curl = _curl()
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
                found, told = "", {}
                try:
                    told = json.loads(proc.stdout.read().decode("utf-8"))
                    found = str(told.get("version", ""))
                except Exception:
                    found = ""
                if not found and not second:
                    _check_update(ask, True)
                    return
                if found and _set_retired(told.get("minimum"), found):
                    _latest[0] = found
                    def tell():
                        _dialog("Update needed", "Version %s is no longer supported. Update to continue.\n\nYour scenes are not touched." % VERSION,
                                [("Later", False, None), ("Update", "danger", lambda: _later(_start_update, 0.25))], alert=True)
                    tell() if ask else _when_calm(tell)
                elif quiet:
                    return
                elif found and _is_newer(found):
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
    who = _signed().get("mail")
    _dialog("Version %s" % VERSION,
            "Connects Maya to your AI assistant: Claude, ChatGPT, Antigravity, DeepSeek or OpenCode.\n\nFor Maya 2022 or newer. Not made by Autodesk."
            + ("\n\nSigned in as %s" % who if who else ""),
            [("Sign out", False, _sign_out) if who else ("Sign in", False, _sign_in), ("Close", True, None)])


def _connector():
    """(helper program, script) the setup left here for adding the tool to one more AI app, or ("", "") when this copy was put in by hand."""
    nt = os.name == "nt"
    base = os.path.join(os.environ.get("LOCALAPPDATA") or "", "Wrapline") if nt else os.path.expanduser("~/Library/Application Support/Wrapline")
    node = os.path.join(base, "MayaMCP", "node", *(["node.exe"] if nt else ["bin", "node"]))
    script = os.path.join(base, "Uninstall", "connect_apps.js")
    return (node, script) if os.path.isfile(node) and os.path.isfile(script) else ("", "")


_connecting = [False]


def _connect_apps():
    """An AI app was installed after the setup: find it and add the tool there. Maya stays open, apps that have the tool are not touched."""
    if not _by_person():
        cmds.warning(ONLY_PERSON)
        return
    if _connecting[0]:
        return
    node, script = _connector()
    by_hand = "Run the setup from wrapline.in/maya-mcp once. It connects every AI app it finds."
    if not node:
        _dialog("Connect a new AI app", by_hand, [("OK", True, None)])
        return
    QtCore = _qt()[0]
    clean = {k: v for k, v in os.environ.items() if not re.match(r"(PYTHON|MAYA|QT_|QML|NODE_)", k.upper())}
    try:
        proc = subprocess.Popen([node, script], env=clean, cwd=os.path.dirname(script), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        _dialog("Connect a new AI app", by_hand, [("OK", True, None)])
        return
    _connecting[0], began = True, time.time()

    def poll():
        if proc.poll() is None and time.time() - began < 60:
            QtCore.QTimer.singleShot(250, poll)
            return
        _connecting[0] = False
        if proc.poll() is None:
            proc.kill()
        try:
            found = json.loads(proc.stdout.read().decode("utf-8"))
        except Exception:
            found = {"error": "setup"}
        _dialog("Connect a new AI app", *_connected_words(found, by_hand))
    QtCore.QTimer.singleShot(250, poll)


def _open_file(path):
    try:
        os.startfile(path) if os.name == "nt" else subprocess.Popen(["open", path])
    except Exception:
        traceback.print_exc()


def _connected_words(found, by_hand):
    """(text, buttons) for what the search brought"""
    close = [("OK", True, None)]
    if found.get("error"):
        return by_hand, close
    names = lambda key: ", ".join(found.get(key) or [])
    parts = []
    if found.get("added"):
        parts.append("Connected now: %s.\nClose that app fully, open it again, and type  check Maya  in a new chat." % names("added"))
    if found.get("claude") == "add":
        parts.append("Claude is here but has no Wrapline tool yet. Press Add to Claude, then Install in Claude.")
    if found.get("failed"):
        parts.append("Could not connect: %s. Close it and try again." % names("failed"))
    if not parts:
        parts.append("No new AI app was found. Open the new app once, then try again.")
    if found.get("already"):
        parts.append("Already connected: %s." % names("already"))
    if found.get("claude") == "add":
        close = [("Later", False, None), ("Add to Claude", True, lambda: _open_file(found["file"]))]
    return "\n\n".join(parts), close


def _uninstall():
    """Ask first, then take the bridge out of this Maya, or everything out of the whole computer."""
    if not _by_person():
        cmds.warning(ONLY_PERSON)
        return
    whole = _uninstaller()
    _dialog("Uninstall",
            ("Uninstall Wrapline MCP?\n\nEverywhere: from Maya, Cascadeur, Claude, ChatGPT, Antigravity, DeepSeek and OpenCode.\nOnly here: from Maya %s.\n\n" if whole else
             "Remove the Wrapline MCP menu and bridge from Maya %s?\n\n") % cmds.about(version=True) + "Your scenes and backups stay.",
            [("Cancel", False, None), ("Only here" if whole else "Remove", not whole, lambda: maya.utils.executeDeferred(_start_removal))]
            + ([("Everywhere", True, lambda: maya.utils.executeDeferred(lambda: _start_removal(whole)))] if whole else []))


def _uninstaller():
    """The uninstall program the setup left on this computer, or "" when this copy was put into Maya by hand."""
    if os.name == "nt":
        path = os.path.join(os.environ.get("LOCALAPPDATA") or "", "Wrapline", "Uninstall", "Remove_Wrapline_MCP_for_Maya.bat")
    else:
        path = os.path.expanduser("~/Library/Application Support/Wrapline/Uninstall/Uninstall Wrapline MCP.command")
    return path if os.path.isfile(path) else ""


def _start_removal(whole=""):
    """Run the removal from a fresh copy of this code, so it survives unloading the plug-in. whole: the uninstall program for all other places."""
    path = cmds.pluginInfo("claude_bridge.py", query=True, path=True)
    with open(path, encoding="utf-8") as handle:
        source = handle.read()
    fresh = {"__name__": "wrapline_remove"}
    exec(compile(source, "wrapline_remove", "exec"), fresh)
    fresh["_remove_files"](path, whole)


def _remove_files(path, whole=""):
    try:
        if whole:
            _run_setup(whole, os.path.expanduser("~"))  # not from its own folder: that one is deleted too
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
            for leftover in [TOKEN_FILE, PLAN_FILE, SIGNED_FILE] + glob.glob(os.path.join(os.path.dirname(TOKEN_FILE), ".claude_maya_70*.json")):
                if os.path.exists(leftover):
                    os.remove(leftover)
    except Exception as exc:
        traceback.print_exc()
        _dialog("Uninstall", "Could not remove it:\n%s" % exc, [("Close", True, None)])
        return
    _dialog("Removed from Maya",
            "A small window now takes it out of Cascadeur, Claude, ChatGPT, Antigravity, DeepSeek and OpenCode too. Close those apps and open them again when it says finished." if whole else
            "It is still in your AI apps. To take it out there too: Windows Settings > Apps > Wrapline MCP for Maya; on a Mac, Uninstall Wrapline MCP for Maya in the Applications folder of your home folder.",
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
                  command=lambda *_: _by_person() and _start_update())
    _line_jobs.clear()

    def line(item, label, job):
        cmds.menuItem(item, label=label, command=lambda *_: job())
        _line_jobs[item] = job
    line(START_ITEM, "Start bridge", start_bridge)
    line(STOP_ITEM, "Stop bridge", stop_bridge)
    cmds.menuItem(divider=True)
    cmds.menuItem(LOCK_ITEM, label="Safety for bones and skin", checkBox=_lock_on(),
                  command=lambda on, *_: _set_lock(on))
    _line_jobs[LOCK_ITEM] = None  # only a switch
    cmds.menuItem(divider=True)
    line(CHECK_ITEM, "Check for updates", lambda: _check_update(True))
    line("wraplineConnectItem", "Connect a new AI app", _connect_apps)
    cmds.menuItem(divider=True)
    line("wraplineAboutItem", "About", _about)
    line("wraplineReportItem", "Report a problem", _report_problem)
    line("wraplineRemoveItem", "Uninstall...", _uninstall)
    _style_menu()
    _refresh_menu()


def _start_with_maya(tries=0):
    """A restart can find the line still held by the Maya that is closing, so one try is not enough: every 3 seconds, for a minute."""
    if _bridge_on():
        return
    try:
        _start_now()
    except Exception:
        traceback.print_exc()
    if not _bridge_on() and tries < 20:
        _later(lambda: _start_with_maya(tries + 1), 3.0)


def _load_with_maya():
    """The second way in: when another tool's start-up file stops with an error, the line in userSetup.py is never reached."""
    try:
        path = cmds.pluginInfo("claude_bridge.py", query=True, path=True)
        if not cmds.pluginInfo(path, query=True, autoload=True):
            cmds.pluginInfo(path, edit=True, autoload=True)
            cmds.pluginInfo(savePluginPrefs=True)
    except Exception:
        pass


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
    _later(_load_with_maya, 2.0)
    _later(_start_with_maya, 3.0)  # unless the person switched that off
    _known_retired()
    _latest[0] = _known_update()
    _later(_check_update, 8.0)  # after start-up, so it never slows Maya opening


def uninitializePlugin(plugin):
    if _run_started[0]:  # a script of the AI: the bridge stays
        raise RuntimeError(ONLY_PERSON)
    _popup_watch_stop()
    _stop_now()
    _unwatch_saves()
    _hide_dot()
    _close_dialog()
    if not cmds.about(batch=True):
        _remove_menu()
