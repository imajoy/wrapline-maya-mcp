# (c) 2026 Ajoy Pal (Wrapline). All rights reserved. Do not modify, resell or redistribute without permission.
"""Claude bridge for Maya. Listens on 127.0.0.1 only; needs the token in your user folder."""
# Origin mark (Wrapline, Ajoy Pal): WL-AEF79264803E
import contextlib
import ctypes
import glob
import html
import io
import json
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


LOCK_VAR = "claudeSafetyLock"
LOCKED = "The safety lock protects skin weights, the bone hierarchy, and bones, nodes and drivers from being deleted or rewired. Bones can still be selected, moved and keyed. Only you can turn it off: Wrapline MCP menu > Safety lock."


def _lock_on():
    return not cmds.optionVar(exists=LOCK_VAR) or bool(cmds.optionVar(query=LOCK_VAR))


def _protected():
    """Skin clusters, and joints that are not used as animation controls."""
    joints = [j for j in cmds.ls(type="joint", long=True) or []
              if not cmds.listRelatives(j, shapes=True, type="nurbsCurve")]
    return joints + (cmds.ls(type="skinCluster") or [])


@contextlib.contextmanager
def _watch_rig():
    """Collect the protected nodes that get a forbidden change while the lock is on.
    Allowed on bones: select, move, rotate, scale and key them. Not allowed: any change to a skin cluster (weights, binding),
    changing a bone's parent (the hierarchy), deleting a bone or skin cluster, and connecting or disconnecting anything on a
    bone other than animation curves (constraints, expressions and other drivers)."""
    touched, callbacks = set(), []
    names = _protected() if _lock_on() else []
    skins = set(cmds.ls(type="skinCluster", long=True) or [])
    kinds = om.MNodeMessage
    incoming = kinds.kConnectionMade | kinds.kConnectionBroken

    def changed(message, plug, other, name):
        is_skin = name in skins
        if message & kinds.kAttributeSet:
            if is_skin:
                touched.add(name)
            return  # moving, rotating, scaling or keying a bone is allowed
        if message & incoming and message & kinds.kIncomingDirection:
            if not is_skin:
                try:
                    if other.node().hasFn(om.MFn.kAnimCurve):
                        return  # keys on a bone are allowed
                except Exception:
                    pass
            touched.add(name)

    joint_ids = {}  # node id -> name, for the bones whose parent must not change

    def reparented(child, parent, data):
        try:
            key = om.MObjectHandle(child.node()).hashCode()
        except Exception:
            return
        if key in joint_ids:
            touched.add(joint_ids[key])

    try:
        for name in names:
            node = om.MSelectionList().add(name).getDependNode(0)
            callbacks.append(kinds.addAttributeChangedCallback(node, changed, name))
            callbacks.append(kinds.addNodePreRemovalCallback(node, lambda n, name: touched.add(name), name))
            if name not in skins:
                joint_ids[om.MObjectHandle(node).hashCode()] = name
        if joint_ids:
            try:
                callbacks.append(om.MDagMessage.addParentAddedCallback(reparented))
                callbacks.append(om.MDagMessage.addParentRemovedCallback(reparented))
            except Exception:
                pass  # a Maya without these callbacks: the other checks still run
        yield touched
    finally:
        for callback in callbacks:
            om.MMessage.removeCallback(callback)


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
        add("empty", "", "No animation found. Start with key poses on stepped tangents (blocking), then add breakdowns.")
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
    done = {"static": [], "pop": [], "subframe": [], "linear": [], "flip": [], "range": []}
    skipped, skipped_keys, rotates = 0, 0, {}
    start = cmds.playbackOptions(query=True, minTime=True)
    end = cmds.playbackOptions(query=True, maxTime=True)
    lo, hi = start, end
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
            lo, hi = min(lo, times[0]), max(hi, times[-1])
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
        if lo < start or hi > end:
            cmds.playbackOptions(minTime=lo, maxTime=hi, animationStartTime=min(lo, cmds.playbackOptions(query=True, animationStartTime=True)),
                                 animationEndTime=max(hi, cmds.playbackOptions(query=True, animationEndTime=True)))
            done["range"].append("%g-%g" % (lo, hi))
    finally:
        cmds.undoInfo(closeChunk=True)
    fixed = {k: len(v) for k, v in done.items() if v}
    return {"fixed": fixed, "details": {k: v[:6] for k, v in done.items() if v},
            "left_alone_joints_or_locked": skipped, "keys_left_alone": skipped_keys,
            "message": (("Fixed: " + ", ".join("%s %d" % (k, n) for k, n in fixed.items())) if fixed else "Nothing needed fixing on the animation controls.")
                       + ("" if not skipped_keys else " %d key(s) could not be moved by Maya (a neighbouring key was in the way, or the curve is locked or referenced) and were left as they are." % skipped_keys)
                       + ("" if not skipped else " %d channel(s) on joints or locked attributes were skipped by the safety lock; turn the lock off in the Wrapline MCP menu only if you want those cleaned." % skipped),
            "undo": "One maya_undo undoes all of it (step name: Claude fix animation)."}


def _review_menu():
    """Wrapline MCP menu > Review animation: quick tips, with a Fix all button."""
    try:
        found = _suggest(cmds.ls(selection=True) or None, 8)["suggestions"]
    except Exception as exc:
        found = [{"advice": "Review failed: %s" % exc, "target": ""}]
    text = "\n\n".join("- " + tip["advice"] + ("\n   " + tip["target"] if tip["target"] else "") for tip in found)
    _dialog("Animation review", text or "Nothing to fix found. Nice work.",
            [("Fix all", True, _fix_from_menu), ("Close", False, None)])


def _fix_from_menu():
    try:
        try:
            _promote_backup()
        except Exception:
            pass
        result = _fix_animation(cmds.ls(selection=True) or None)
        _mark_done()
        if _autosave_on() and cmds.file(query=True, sceneName=True):
            _schedule_save()
        message = result["message"] + "\n\nJoints and skin were not touched. Holds and overlap are left to you."
    except Exception as exc:
        message = "Fix stopped: %s\n\nAnything already fixed before this can be undone with Wrapline MCP > Undo." % exc
        _dialog("Animation review", message, [("Close", True, None)])
        return
    _dialog("Animation review", message, [("Undo", False, lambda: _undo(1)), ("Close", True, None)])


MAX_FRAME_CHANGES = 24   # time-slider moves per script; each one re-evaluates the whole rig
MAX_KEY_CALLS = 400      # setKeyframe calls per script
MAX_SCRIPT_SECONDS = 40  # stop well before Maya looks frozen


class _TooHeavy(Exception):
    pass


@contextlib.contextmanager
def _heavy_guard():
    """Stop a script before it can freeze or crash Maya: no redraws, and hard limits on heavy calls."""
    started, counts = time.time(), {"time": 0, "keys": 0}
    real_time, real_key = cmds.currentTime, cmds.setKeyframe

    def check(kind, limit, advice):
        counts[kind] += 1
        if counts[kind] > limit:
            raise _TooHeavy("Stopped to protect Maya: more than %d %s in one script. %s"
                            % (limit, "frame changes" if kind == "time" else "setKeyframe calls", advice))
        if time.time() - started > MAX_SCRIPT_SECONDS:
            raise _TooHeavy("Stopped to protect Maya: the script ran over %d seconds. Split it into smaller "
                            "calls and save between them." % MAX_SCRIPT_SECONDS)

    def current_time(*args, **kwargs):
        if not (kwargs.get("query") or kwargs.get("q")):
            check("time", MAX_FRAME_CHANGES, "Read values with cmds.getAttr(plug, time=frame) or "
                  "cmds.keyframe(..., query=True) instead of moving the time slider.")
        return real_time(*args, **kwargs)

    def set_keyframe(*args, **kwargs):
        check("keys", MAX_KEY_CALLS, "Key fewer frames (every 3-4 frames on smooth parts) and split the work.")
        return real_key(*args, **kwargs)

    original = cmds.currentTime(query=True)
    cmds.currentTime, cmds.setKeyframe = current_time, set_keyframe
    try:
        cmds.refresh(suspend=True)
    except Exception:
        pass
    try:
        yield
    finally:
        cmds.currentTime, cmds.setKeyframe = real_time, real_key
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


def _run_python(code):
    risk = _crash_risk(code)
    if risk:
        return {"stdout": "", "result": None, "error": "Not run, to protect Maya and the file: the script %s. "
                "Do the job with normal scene commands in smaller steps, without this." % risk}
    scope = {"cmds": cmds, "__name__": "__claude__"}
    out = io.StringIO()
    error = None
    chunk = "Claude %d" % time.time_ns()  # unique, so the lock only ever undoes this run
    touched = set()
    heavy = None
    replaced = []  # set when the script starts a new scene or opens another one
    callbacks = []
    for event in (om.MSceneMessage.kBeforeNew, om.MSceneMessage.kBeforeOpen):
        try:
            callbacks.append(om.MSceneMessage.addCallback(event, lambda *_: replaced.append(True)))
        except Exception:
            pass
    windows_before = set(_windows_now())
    cmds.undoInfo(openChunk=True, chunkName=chunk)
    try:
        with _watch_rig() as touched, contextlib.redirect_stdout(out), \
                _heavy_guard():
            exec(code, scope)
    except _TooHeavy as exc:
        heavy = str(exc)
    except BaseException:
        error = traceback.format_exc()
    finally:
        cmds.undoInfo(closeChunk=True)
    for callback in callbacks:
        try:
            om.MMessage.removeCallback(callback)
        except Exception:
            pass
    callbacks = []
    if heavy:  # take the half-done work back so the scene is as it was
        _close_new_windows(windows_before)
        if cmds.undoInfo(query=True, undoName=True) == chunk:
            cmds.undo()
            heavy += " Nothing was changed: the partial work was undone."
        return {"stdout": out.getvalue(), "result": None, "error": heavy}
    for callback in callbacks:
        try:
            om.MMessage.removeCallback(callback)
        except Exception:
            pass
    if touched and replaced:
        touched = set()  # a new or opened scene: the old joints were closed, not edited
    if touched:
        undone = cmds.undoInfo(query=True, undoName=True) == chunk
        if undone:
            cmds.undo()
        names = ", ".join(sorted(n.split("|")[-1] for n in touched)[:8])
        error = "%s Touched: %s. %s" % (LOCKED, names, "The whole command was undone." if undone
                                        else "Maya could NOT undo it; check these nodes or use the backup.")
    reply = {"stdout": out.getvalue(), "result": scope.get("result"), "error": error}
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
    cmds.undoInfo(stateWithoutFlush=False)  # a screenshot must not add an undo entry
    try:
        cmds.playblast(frame=[frame], format="image", compression="png",
                       completeFilename=path, viewer=False, offScreen=True,
                       percent=100, widthHeight=wh, showOrnaments=True)
    finally:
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


MAX_KEYS_PER_CALL = 80


def _set_keyframes(keys):
    if len(keys) > MAX_KEYS_PER_CALL:
        raise RuntimeError("Too many keys in one call (%d, limit %d). Nothing was set, so Maya is safe. "
                           "Send a smaller batch, save, then send the next." % (len(keys), MAX_KEYS_PER_CALL))
    problems = []
    protected = set(cmds.ls(type="skinCluster", long=True) or []) if _lock_on() else set()  # bones may be keyed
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


def _preview_frames(frames):
    original = cmds.currentTime(query=True)
    cmds.undoInfo(stateWithoutFlush=False)  # viewing frames should not fill the undo list
    try:
        images = []
        for frame in frames[:8]:
            cmds.currentTime(frame)
            images.append({"frame": frame, "png_base64": _screenshot("small")["png_base64"]})
    finally:
        cmds.currentTime(original)
        cmds.undoInfo(stateWithoutFlush=True)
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


def _mark_done(stamp=None):
    """Remember what Claude's change looked like, so undo can tell it from a user action."""
    _done["count"] += 1
    _done["stamp"] = _stamp_value()
    _done["name"] = cmds.undoInfo(query=True, undoName=True) or ""


def _selection_step(name):
    """Selecting or clearing the selection only changes what is selected, never the scene."""
    return name.startswith("select") or name.startswith("Select") or name == "selectionMaskResetAll"


def _undo_through_selections():
    """Claude's change is still in the scene but newer steps (selections) sit on top: step over them."""
    taken = 0
    while taken < 8 and _stamp_value() == _done["stamp"]:
        name = cmds.undoInfo(query=True, undoName=True) or ""
        if name and not (name.startswith("Claude") or _selection_step(name) or name == _done["name"]):
            break
        cmds.undo()
        taken += 1
    if _stamp_value() != _done["stamp"]:
        return taken
    for _ in range(taken):  # not reachable safely: put everything back
        cmds.redo()
    return 0


def _undo(steps=1, include_user_actions=False):
    undone = []
    for _ in range(max(1, min(int(steps), 20))):
        name = cmds.undoInfo(query=True, undoName=True) or ""
        if (not include_user_actions and _done["count"] > 0 and _done["stamp"] is not None
                and _stamp_value() == _done["stamp"] and not name.startswith("Claude")):
            if _undo_through_selections():
                _done["count"] = max(0, _done["count"] - 1)
                _done["stamp"] = None
                undone.append("Claude change")
                continue
        ours = name.startswith("Claude") or (_done["count"] > 0 and name == _done["name"])
        if not name:
            return {"undone": undone, "stopped": "Maya has no named step to undo."}
        if not include_user_actions and not ours:
            return {"undone": undone, "stopped": "The next undo is your own action: %s" % name}
        cmds.undo()
        _done["count"] = max(0, _done["count"] - 1)
        _done["stamp"] = None
        undone.append(name if name.startswith("Claude") else "Claude change")
    return {"undone": undone}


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
CHANGING = ("python", "set_keyframes", "undo", "fix", "tool_run", "animo")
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
        with _journal(action):
            reply = _perform(request)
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
    """Run job on Maya's main thread after a delay. executeDeferred can stay queued, this does not."""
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
    _stamp_bump()
    chunk = "Claude Animo %d" % time.time_ns()
    cmds.undoInfo(openChunk=True, chunkName=chunk)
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
        undone = cmds.undoInfo(query=True, undoName=True) == chunk
        if undone:
            cmds.undo()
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
            error = None
            try:
                import importlib
                if popup:
                    _press_popup(popup)
                importlib.import_module("%s.tool.%s" % (package, tool)).launch()
                QtWidgets.QApplication.processEvents()
            except BaseException as exc:
                error = "%s: %s" % (type(exc).__name__, exc)
            _tool_state.update(state="failed" if error else "done", error=error, finished=time.time(), seconds=round(time.time() - started, 1))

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
        error = None
        before_windows = pre_windows
        try:
            with _journal("python"):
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
            _mark_done()
        except BaseException as exc:
            error = "%s: %s" % (type(exc).__name__, exc)
        try:
            _close_new_windows(before_windows)  # the job is over: close what it opened
        except Exception:
            pass
        _tool_state.update(state="failed" if error else "done", error=error, finished=time.time(), seconds=round(time.time() - started, 1))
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


def _perform(request):
    args = {k: v for k, v in request.items() if k not in ("action", "token")}
    action = request.get("action")
    if action == "python":
        backup = _auto_backup()
        reply = _run_python(args.get("code", ""))
        reply["auto_backup"] = backup
        return reply
    actions = {
        "scene_info": _scene_info,
        "screenshot": _screenshot,
        "save": _save,
        "find_nodes": _find_nodes,
        "get_attributes": _get_attributes,
        "get_animation": _get_animation,
        "set_keyframes": _set_keyframes,
        "preview_frames": _preview_frames,
        "check_scene": _check_scene,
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
        "close_windows": _close_windows,
        "tool_window": _tool_window,
        "tool_run": _run_tool_window,
        "studio_info": _studio_info,
        "studio_save": _studio_save,
    }
    if action not in actions:
        raise ValueError("Unknown action: %s" % action)
    return actions[action](**args)


def _safe_handle(request):
    try:
        return {"ok": True, "data": _handle(request)}
    except BaseException:
        return {"ok": False, "error": traceback.format_exc()}


START_WAIT = 10  # seconds for Maya to pick a command up
RUN_WAIT = 60    # seconds before reporting that it is still working
_guard = threading.Lock()
_state = {"running": None, "since": 0.0, "last": None}


def _status():
    """Answered without Maya's main thread, so it works while Maya is busy."""
    with _guard:
        running, since, last = _state["running"], _state["since"], _state["last"]
    tool_run = {k: v for k, v in _tool_state.items() if k in ("state", "tool", "button", "seconds", "error")}
    if _tool_state.get("state") == "running":
        tool_run["seconds"] = int(time.time() - _tool_state.get("started", time.time()))
    return {"bridge_version": VERSION, "update_available": _latest[0], "running": running,
            "running_seconds": int(time.time() - since) if running else 0,
            "last_finished": last, "tool_run": tool_run}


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
            _state["running"], _state["since"] = action, time.time()
            started.set()
        try:
            job["reply"] = _safe_handle(request)
        finally:
            reply = job["reply"] or {"ok": False, "error": "The command was interrupted."}
            summary = {"action": action, "ok": reply["ok"],
                       "detail": json.dumps(reply.get("data", reply.get("error")), default=str)[:2000]}
            with _guard:
                _state["running"], _state["last"] = None, summary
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
        return {"ok": False, "error": "Maya is still working on this after %ds. Do not send it again. "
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
        timer = QtCore.QTimer(dot)
        bright = [False]
        title = [None]

        def blink():
            if running and _slept():
                stop_bridge()  # turns the dot red
                return
            bright[0] = not bright[0]
            colour = ("#35d065" if bright[0] else "#1e6b39") if running else "#e5484d"
            dot.setStyleSheet("border-radius: 4px; background: %s;" % colour)
            try:
                bar = found[0] or _menu_bar(window, QtWidgets)  # searched once, then remembered
                found[0] = bar
                for action in bar.actions() if bar else []:  # follow the menu across menu sets
                    if action.text().split()[:2] == ["Wrapline", "MCP"]:
                        if bar.isNativeMenuBar() is True:  # macOS top bar: mark goes in the title
                            mark = (u"\U0001F7E2" if bright[0] else u"\u26AA") if running else u"\U0001F534"
                            if title[0] != mark:
                                cmds.menu(MENU, edit=True, label=u"Wrapline MCP " + mark)
                                title[0] = mark
                            dot.hide()
                            return
                        area = bar.actionGeometry(action)
                        if area.width():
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
_ORIGIN = "WL-AEF79264803E-wrapline-maya-mcp"  # proof of origin, not used by the code
VERSION = "1.5.4"
CONTACT_URL = "https://wrapline.in/contact"
ISSUES_URL = "https://github.com/imajoy/wrapline-maya-mcp/issues"


LOGO = (
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAABACAYAAACqaXHeAAAABmJLR0QA/wD/AP+gvaeTAAAKLklEQVR4nOWbeXBV1RnAf/e9"
    "+xKyPNIQAllMAkLQgIAQiCzFKDraIqJCxSpWW0edjlrpOFNrXaZOi9VqnY4boo7tiLRFxYVBRMQUCoSURSAaNkkQw5IFQhKy"
    "ve2er3+8fc1DopaX75+XnHPe+ZbfOd9Z7n0acUjpP3cMNtnts4FZCCNEU7koGQKYEXE3EkEQECDoUzx/+tt56yWknbs6vB2I"
    "p1pC+vG2F0OEZg1p0ESrE5HVDsP04f6H57b05psWq7LsjU2jRJkWITIXxCwRnItmdJBz8TsSFsAzCYgEtzPQ5D2zZjyy+8EF"
    "B88oAGPe3pOU2tX2NCL3CGIJNfZ7pt1LkPz9efpxavCScui/3fP4fEevASh7Y2uWGI4VIlx2DtEOsSUisC2aZp5b88gtTVED"
    "MG5p5ZAkp1EFnH+O0u7Nvrok3Zi66+E7ToQFoPSVHRbN1L0OTcoTgHYsYJWOQR1X1N5/vx1A9+E3dz2DSLlIwtCOFqTplpOp"
    "TwIP+EZA2aubRhm4agBLgtGOBsyJuMbsW/TLgzqAobkWocSSgLSjBckCLAJu0spe/DTL0LVGQfQEpR0NmKGStBzdpWtzEKUn"
    "MO3wftxlZrNDZulg/Lgf0I5onyhm6xhqpG/kJy7tyD4pxuoiktsfaEcBlqcjkt0vaEcOXLouosz9hHYkYCYdFUopYWlHBKaL"
    "qP5CO2I/OhKqLHFpR7JFR1S/oR2pH11UaKPEpR3JFvcISBDaackWumyOqP1E8lMXCVUmpFh0xuRkkpk6IKQT/JR8zoXQA2wO"
    "F3sbTtJ8uvs7oZ2RksxdMyfz8/JSKmpqeWrlBo6fao8LmDb2qeUSSHvGiDyemD2FzNRkzkYMpXhtYzXPV+z41ua2CY05k0p4"
    "aE45g9JTfbp7HE5eq9jGK+uqsDudMUe1ecjMeY97K3MHpvL6gpkMHJB0Vs4DmDSNScNyqW9p50BjyzeibUYxYmAPLTZzWECm"
    "FBfw0h3XcfO08aQkWYJ0W8xmLikuZG7ZRbR19XDgWKNHVXheMyHKXSCKmRfkkxbS2dnKnIuLQRSi3ARFefR5Pt3lCpTbBven"
    "YBKDP02uY8XMGqZkt/nqCwdl8Nzts1l6z3wuzMuOqTs3cyDP/Oxali28ldF5Q3x6xWMPooJzQEFGep86D1A0OAO/jt7ndqrZ"
    "xXWFLdxdcpz8NDsAr156kPsqL2T82Cu5+4oyki16TJ2hcklxESsfvpOV277gyRWfcPJ0Z/A+wGeMP8v1mWhobtpxzO3ynFb+"
    "fMlXDEp2BvWha8KMiwoZOqyQJP3MnPeKSdMwUgYydmIp6/+93pdITXiGoHiM7HvxDH1RBE43b5l4yqYNaWPxDw9itbh4dd9Q"
    "rv24hPXHMnApjYWbh7PPUYx1aC7vHWxme31THHr9svvYSR79zwEOmjJQusUzIpVnIxR4FpDgEdBld3DLkg+oO9HKCwuu5vKS"
    "YbR227j55fdoaOtkye2zmDryPJpPd/HTl9+nrcfG67+YzYSinJAYqDDagVOiMN3Gi9NrAbhzw0i2NFpBhPs2DWdcVifbm9L4"
    "SbH7eznZWdgFltfUMzUvk6JB1qiON3f28LedhzEysknLGhLgp/JNRVNgYgidAbvrm6g+0kSnzcG7n+0HYPuh4+xvaKG9x84H"
    "Ow8AsPngEQ6daOVUZw+rdoc8hxTCaHuj7y1/rLSedIvBHz4rYEtDuqetYHcJ2xvT/MHyiKZBQX4+h1wW3qn+im6HK0il01C8"
    "tvVLFu9vRQblYDKbg03yjUjvCIiSAyYU5VA2PI/a5lZuKhsNwJQR+YwvGMqxtg7mTS4B4NJRhZTkDaa1y8b1Ey8IR6FU1PX/"
    "qoI2ynPb2XEineVfZhJkT8C6LRHSU5LFQl5hIesbOzB1tfOjCwtZs/8oW065SMvIJuJOxrsCeQLhuw/w7ZgCJDXJwtv3zgsq"
    "G5iSzMqF84PKBltTWfPAzZHU+ZRG2lan6waPlR7BpTR+vzUP92yMsa2OIj+wWsFq5Y8b9mDJzictI7op/mnoOQsE54BYX/ym"
    "4h5uKWaDVF3R0uO+gNI1xQsz6shJdfLKnmwOnBqAoGKcPXo3Tmmm3q0RT07y/KP7k1FAgupDEYEBJoMll7qdvXXdSHLT7Dw0"
    "oYHJQzvZeDydZ3cOJfRiJtLps48sCvI16D7g8MnWPlLil8NNjSwpr2NaTgcAm27Yg9nkVr7+qJWFG8/DMOI8acbjXBxNAvOM"
    "yb8mKj6tqaPDFvYSxVlJxc7PON9q8/1vMkFVQxp3VhRxV0UBXQ4tYJWQkFVCBZfH4VxcjXx7H8EUuCdvbOvg/qWrOXG666yc"
    "BnAZimdXbeDNqsPc9PEIjnZa6HaZWLCmiFvXDmN9fRpKiW9P7j8LqJAzg7v8yPFGHE5nL1pjR0ApRXNDY9ByrI36zfMSuidP"
    "tuiU5A0mJyOd0uH53DZjgl+FwAtrK6ltOBmgNnjYdtrs1NQ3cKqz29dvYbqdrBQnO5tSI87teI7AWRkZzL/mSqaXXoymhb/e"
    "tG7XPpKH5Ed0/ujhQ1R+spaW5kZffxJ6FvAqs9kd7PrqmHuZ0DTwBMBQwqNvfcyKqs8j3q5EOm97P78+rfN1uw6o8Lkd5/H4"
    "ZGsri5e9wycbq7ht7mxGDivslX/7qRa2bqigdu+eAMcj3ghFdsSbfpyGwQNvrGLN7v3Rk1Qc94jx0o7VT+3hr3n8r4uZNmkC"
    "C66fRYY1fDvsdDjY/d9Kdm7ZjOF0RgWmx9qleY3ocTi59/X32bi3Li7a38qdYcCwRQRDFJu27mDbrmpmX3EZ11810xfEL2s+"
    "Z8una+np7Oz1Wk0r/vVfJJYjl48eQYfNxo7ao98L7XhvkXKyBzNm3Diqv9jDicaGuKenNnLh0xIpMvHO7e+C9jezJXY/3kD7"
    "ngydiSPfN+2+BKZLSA5IZNqh/UjYWSDBaUfyU/ftivoB7UjAAp4OJz7tSPbpKGUIEvaWSCLSDgMGSheRZpDc/kDbB8Yvnbom"
    "qkFEcvsB7XDRtOO6QuoQmdgPaIeLks91DOMj4MaEpx1BxKR9qDtdsko340Ik6H3hhKMdLobFrn1k7qje3JM5fvpYYEwi0w4T"
    "YUXDujeX6gDKrD2Ey7gOISlBaYeKUwmPAJgB2ndtbs0YNy0LkSkJSTtENOG55rXLlgP4niRkp5x+UERtcF+SqqCbU/FcViIS"
    "dGkZ+mKDv1wC2kvQCwneFyCiXX5KUHvpc+eByiyr/Xe+YATW5Nz4q2yLbq4SZESi0A6ROg3L1MY1f/f9bC7osWnn3m3d1oml"
    "/9BclAHDzsG5HUsqxWJc3bT6zebAQnNoq47q7T0Fo2f9y0Z3OiKTQMznKG2vODXhucFW+22H33/rdGhlzB9Pn3fjPSNF8YSg"
    "5iHiDta5QRvABdq7SsmjJ9Yuq43WKGYAvJJ/w71Z4LpGUNeIaOM1VI6IuB9C///Qbhdo1IRq0VhtcZhWH6tY2uvP5/8HExPd"
    "+/Dn8ygAAAAASUVORK5CYII="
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
QMenu { background: #1F2022; border: 1px solid #34363A; border-radius: 10px; padding: 8px; color: #E3E7EE;
        font-family: "Segoe UI"; font-size: 13px; }
QMenu::item { padding: 9px 28px 9px 30px; border-radius: 6px; background: transparent; }
QMenu::item:selected { background: #3D8BFF; color: #FFFFFF; }
QMenu::separator { height: 1px; background: #34363A; margin: 5px 8px; }
QMenu::indicator { width: 10px; height: 10px; left: 9px; border-radius: 3px; border: 1px solid #7C828D; }
QMenu::indicator:checked { background: #48D1C9; border-color: #48D1C9; }
"""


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
                menu.setStyleSheet(MENU_STYLE.replace('font-family: "Segoe UI"; ', "") if sys.platform == "darwin"
                                   else MENU_STYLE)
                fade = QtCore.QPropertyAnimation(menu, b"windowOpacity", menu)
                fade.setDuration(120)
                fade.setStartValue(0.0)
                fade.setEndValue(1.0)
                menu.aboutToShow.connect(fade.start)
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


def _card(subtitle, message, buttons):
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
            low, high = {"primary": ("#3D8BFF", "#5AA0FF"), "plain": ("#17181A", "#2B2D31"),
                         "close": ("#1F2022", "#34363A")}[self.kind]
            a, b = QtGui.QColor(low), QtGui.QColor(high)
            fill = QtGui.QColor(*[int(x + (y - x) * self.glow) for x, y in
                                  ((a.red(), b.red()), (a.green(), b.green()), (a.blue(), b.blue()))])
            if self.isDown() and self.kind == "primary":
                fill = QtGui.QColor("#2F6FDB")
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(QtGui.QPen(QtGui.QColor("#34363A")) if self.kind == "plain" else Qt.NoPen)
            radius = 12 if self.kind == "close" else 8
            painter.setBrush(fill)
            painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), radius, radius)
            painter.setPen(QtGui.QColor("#FFFFFF" if self.kind == "primary" else "#E3E7EE"))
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
            super(Card, self).__init__(window, Qt.Tool | Qt.FramelessWindowHint)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.grab_at, self.leaving = None, False
            outer = QtWidgets.QVBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            frame = QtWidgets.QFrame()
            frame.setObjectName("wraplineCard")
            frame.setStyleSheet("#wraplineCard { background: #1F2022; border: 1px solid #34363A;"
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
            titles.addWidget(label(subtitle, "#8F96A3", 12))
            head.addLayout(titles)
            head.addStretch(1)
            close = Button(u"✕", "close")
            close.clicked.connect(lambda *_: self.leave())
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
                button = Button(name, "primary" if primary else "plain")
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
            self.move(window.frameGeometry().center() - self.rect().center())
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


def _dialog(subtitle, message, buttons):
    """Show a Wrapline pop-up. buttons: (name, is_primary, action or None)."""
    _close_dialog()
    try:
        card = _card(subtitle, message, buttons)
        card.appear()
        builtins._claude_maya_dialog = card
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


# --- Update notice: reads one small public version file from GitHub, once a day, sends nothing about the person ---
UPDATE_VAR = "wraplineUpdateCheck"
UPDATE_URL = "https://raw.githubusercontent.com/imajoy/wrapline-maya-mcp/main/version.json"
RELEASE_URL = "https://wrapline.in/maya-mcp"  # the MCP page on the Wrapline site
UPDATE_ITEM = "wraplineUpdateItem"
_latest = [None]  # newer version number found, or None


def _update_check_on():
    return not cmds.optionVar(exists=UPDATE_VAR) or bool(cmds.optionVar(query=UPDATE_VAR))


def _version_tuple(text):
    return tuple(int(x) for x in re.findall(r"\d+", str(text))[:3])


def _show_update(found):
    """On Maya's main thread: show the menu item and, once per version, a pop-up."""
    try:
        _latest[0] = found
        if cmds.menuItem(UPDATE_ITEM, exists=True):
            cmds.menuItem(UPDATE_ITEM, edit=True, label="Update available: %s ..." % found, visible=True)
        if not (cmds.optionVar(exists="wraplineUpdateShown") and cmds.optionVar(query="wraplineUpdateShown") == found):
            cmds.optionVar(stringValue=("wraplineUpdateShown", found))
            _dialog("Update available",
                    "Wrapline MCP for Maya %s is out. You have %s.\n\nDownload it, then run the installer again." % (found, VERSION),
                    [("Later", False, None), ("Download", True, lambda: webbrowser.open(RELEASE_URL))])
    except Exception:
        traceback.print_exc()


def _check_update(force=False):
    """At most once a day. Asks the system's own curl program (a separate process, not a Python thread) and polls it
    with a Qt timer on Maya's main thread. Nothing blocks and nothing runs in the background inside Maya; it never
    fails loudly: offline, blocked or no curl means no notice."""
    try:
        if not _update_check_on():
            return
        now = time.time()
        if not force and cmds.optionVar(exists="wraplineUpdateAt") and now - cmds.optionVar(query="wraplineUpdateAt") < 86400:
            return
        cmds.optionVar(floatValue=("wraplineUpdateAt", now))
        curl = shutil.which("curl") or shutil.which("curl.exe")
        if not curl:
            return
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen([curl, "-s", "-L", "-m", "12", UPDATE_URL], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                stdin=subprocess.DEVNULL, creationflags=flags)
        try:
            from PySide2 import QtCore
        except Exception:
            from PySide6 import QtCore
        started = time.time()

        def poll():
            try:
                if proc.poll() is None:
                    if time.time() - started > 15:
                        proc.kill()
                        return
                    QtCore.QTimer.singleShot(700, poll)
                    return
                found = ""
                try:
                    found = str(json.loads(proc.stdout.read().decode("utf-8")).get("version", ""))
                except Exception:
                    found = ""
                if found and _version_tuple(found) > _version_tuple(VERSION):
                    _show_update(found)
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
    if cmds.menu(MENU, exists=True):
        cmds.deleteUI(MENU)


def _add_menu():
    _remove_menu()
    window = maya.mel.eval("$claudeTmp = $gMainWindow")
    # the spaces leave room for the status dot inside the menu title, clear of the next menu
    cmds.menu(MENU, label="Wrapline MCP    ", parent=window, tearOff=False)
    cmds.menuItem(label="Start bridge", command=lambda *_: start_bridge())
    cmds.menuItem(label="Stop bridge", command=lambda *_: stop_bridge())
    cmds.menuItem(divider=True)
    cmds.menuItem(label="Safety lock (skin, hierarchy, deleting)", checkBox=_lock_on(),
                  command=lambda on, *_: cmds.optionVar(intValue=(LOCK_VAR, int(on))))
    cmds.menuItem(label="Check for updates", checkBox=_update_check_on(),
                  command=lambda on, *_: (cmds.optionVar(intValue=(UPDATE_VAR, int(on))), on and _check_update(True)))
    cmds.menuItem(UPDATE_ITEM, label="Update available", visible=bool(_latest[0]), command=lambda *_: webbrowser.open(RELEASE_URL))
    cmds.menuItem(label="Review animation", command=lambda *_: _review_menu())
    cmds.menuItem(label="About", command=lambda *_: _about())
    cmds.menuItem(label="Report a problem", command=lambda *_: _report_problem())
    cmds.menuItem(divider=True)
    cmds.menuItem(label="Remove from Maya...", command=lambda *_: _uninstall())
    _style_menu()


def maya_useNewAPI():
    pass


# aTools "Animation Crash Recovery" asks "You have newer animation. Do you want to load?" - the answer is always Maybe Later.
_popup_timer = [None]
POPUP_ANSWERS = (("animation crash recovery", "maybe later"),)


def _answer_popups():
    try:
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
    _show_dot(False)  # off every time Maya opens; the person starts it from the menu
    maya.utils.executeDeferred(_add_menu)
    maya.utils.executeDeferred(_popup_watch_start)
    _later(_check_update, 20.0)  # well after start-up, so it never slows Maya opening


def uninitializePlugin(plugin):
    _popup_watch_stop()
    stop_bridge()
    _unwatch_saves()
    _hide_dot()
    _close_dialog()
    if not cmds.about(batch=True):
        _remove_menu()
