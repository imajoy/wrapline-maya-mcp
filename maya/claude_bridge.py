# (c) 2026 Ajoy Pal (Wrapline). All rights reserved. Do not modify, resell or redistribute without permission.
"""Claude bridge for Maya. Listens on 127.0.0.1 only; needs the token in your user folder."""
import contextlib
import io
import json
import os
import secrets
import shutil
import socket
import tempfile
import threading
import time
import urllib.parse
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
LOCKED = "The safety lock protects joints and skin weights. Only you can turn it off: Claude menu > Safety lock."


def _lock_on():
    return not cmds.optionVar(exists=LOCK_VAR) or bool(cmds.optionVar(query=LOCK_VAR))


def _protected():
    """Skin clusters, and joints that are not used as animation controls."""
    joints = [j for j in cmds.ls(type="joint", long=True) or []
              if not cmds.listRelatives(j, shapes=True, type="nurbsCurve")]
    return joints + (cmds.ls(type="skinCluster") or [])


@contextlib.contextmanager
def _watch_rig():
    """Collect the protected nodes that get edited, connected or deleted."""
    touched, callbacks = set(), []
    names = _protected() if _lock_on() else []
    kinds = om.MNodeMessage
    incoming = kinds.kConnectionMade | kinds.kConnectionBroken

    def changed(message, plug, other, name):
        if message & kinds.kAttributeSet or (message & incoming and message & kinds.kIncomingDirection):
            touched.add(name)

    try:
        for name in names:
            node = om.MSelectionList().add(name).getDependNode(0)
            callbacks.append(kinds.addAttributeChangedCallback(node, changed, name))
            callbacks.append(kinds.addNodePreRemovalCallback(node, lambda n, name: touched.add(name), name))
        yield touched
    finally:
        for callback in callbacks:
            om.MMessage.removeCallback(callback)


def _rig_controls(contains="", limit=150):
    """Animation controls: anything shaped as a curve or surface that can be keyed."""
    shapes = cmds.ls(type=["nurbsCurve", "nurbsSurface"], noIntermediate=True, long=True) or []
    parents = cmds.listRelatives(shapes, parent=True, fullPath=True) if shapes else []
    found = [n.split("|")[-1] for n in sorted(set(parents or []))
             if contains.lower() in n.split("|")[-1].lower()
             and cmds.listAttr(n, keyable=True, unlocked=True)]
    limit = max(1, min(int(limit), 500))
    return {"total": len(found), "controls": found[:limit]}


def _curve_issues(attribute, times, values):
    """Likely mistakes in one channel's keys. Heuristics, so the person decides."""
    rotate = attribute.startswith("rotate")
    gaps = [t2 - t1 for t1, t2 in zip(times, times[1:])]
    speeds = [(v2 - v1) / g for v1, v2, g in zip(values, values[1:], gaps)]
    moving = sorted(abs(s) for s in speeds if abs(s) > 1e-4)
    usual = moving[len(moving) // 2] if moving else 0
    found = []
    for i, speed in enumerate(speeds):
        change = values[i + 1] - values[i]
        if rotate and abs(change) > 180:
            found.append((times[i + 1], "possible rotation flip", change))
        elif (abs(speed) > 45) if rotate else (len(moving) > 3 and abs(speed) > 8 * usual):
            found.append((times[i + 1], "sudden jump", change))
    for i in range(1, len(speeds)):
        before, after = speeds[i - 1], speeds[i]
        floor = 10 if rotate else 3 * usual
        if (before * after < 0 and gaps[i - 1] <= 2 and gaps[i] <= 2
                and min(abs(before), abs(after)) > max(floor, 1e-3)):
            found.append((times[i], "pop: out and straight back", values[i] - values[i - 1]))
    return found


def _check_animation(nodes=None, start=None, end=None):
    nodes = nodes or cmds.ls(selection=True) or []
    if not nodes:
        raise ValueError("Name the controls to check, or select them in Maya.")
    issues, channels = [], 0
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
                    issues.append({"node": node, "attribute": attribute, "frame": frame,
                                   "issue": issue, "change": round(change, 3)})
    return {"channels_checked": channels, "total": len(issues), "issues": issues[:40]}


def _run_python(code):
    scope = {"cmds": cmds, "__name__": "__claude__"}
    out = io.StringIO()
    error = None
    chunk = "Claude %d" % time.time_ns()  # unique, so the lock only ever undoes this run
    touched = set()
    cmds.undoInfo(openChunk=True, chunkName=chunk)
    try:
        with _watch_rig() as touched, contextlib.redirect_stdout(out):
            exec(code, scope)
    except BaseException:
        error = traceback.format_exc()
    finally:
        cmds.undoInfo(closeChunk=True)
    if touched:
        undone = cmds.undoInfo(query=True, undoName=True) == chunk
        if undone:
            cmds.undo()
        names = ", ".join(sorted(n.split("|")[-1] for n in touched)[:8])
        error = "%s Touched: %s. %s" % (LOCKED, names, "The whole command was undone." if undone
                                        else "Maya could NOT undo it; check these nodes or use the backup.")
    return {"stdout": out.getvalue(), "result": scope.get("result"), "error": error}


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


def _save():
    if not cmds.file(query=True, sceneName=True):
        raise RuntimeError("The scene has no file name yet. Save it once by hand first.")
    return {"saved": cmds.file(save=True)}


_backed_up = set()


def _backup(label="manual"):
    """Copy the last saved scene file into a claude_backups folder beside it."""
    scene = cmds.file(query=True, sceneName=True)
    if not scene or not os.path.isfile(scene):
        return {"backup": None, "note": "Scene has never been saved, so there is no file to copy."}
    folder = os.path.join(os.path.dirname(scene), "claude_backups")
    os.makedirs(folder, exist_ok=True)
    stem, ext = os.path.splitext(os.path.basename(scene))
    base = "%s_%s_%s" % (stem, label, time.strftime("%Y%m%d_%H%M%S"))
    target, number = os.path.join(folder, base + ext), 1
    while os.path.exists(target):
        number += 1
        target = os.path.join(folder, "%s_%d%s" % (base, number, ext))
    shutil.copy2(scene, target)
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


def _set_keyframes(keys):
    problems = []
    protected = set(_protected()) if _lock_on() else set()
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


def _undo(steps=1, include_user_actions=False):
    undone = []
    for _ in range(max(1, min(int(steps), 20))):
        name = cmds.undoInfo(query=True, undoName=True) or ""
        if not name:
            return {"undone": undone, "stopped": "Maya has no named step to undo."}
        if not include_user_actions and not name.startswith("Claude"):
            return {"undone": undone, "stopped": "The next undo is your own action: %s" % name}
        cmds.undo()
        undone.append(name)
    return {"undone": undone}


PLAN_FILE = os.path.join(os.path.dirname(TOKEN_FILE), ".claude_maya_plans.json")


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
    if do == "show":
        reply["steps"] = plan
    return reply


def _handle(request):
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
    return {"bridge_version": VERSION, "running": running,
            "running_seconds": int(time.time() - since) if running else 0,
            "last_finished": last}


def _run_guarded(request):
    """Run on Maya's main thread, but never leave Claude waiting on a stuck Maya."""
    action = request.get("action")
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


def _client(conn, token):
    with conn:
        try:
            conn.settimeout(30)
            line = conn.makefile("rb").readline()
            request = json.loads(line.decode("utf-8"))
            if not secrets.compare_digest(str(request.get("token", "")), token):
                reply = {"ok": False, "error": "Wrong token."}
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


def _show_dot(running):
    """Dot beside the Claude menu: blinking green when on, steady red when off."""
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
        bar = wrapInstance(int(omui.MQtUtil.mainWindow()), QtWidgets.QMainWindow).menuBar()
        dot = QtWidgets.QLabel(bar)
        dot.setFixedSize(8, 8)
        dot.setToolTip("Maya MCP by Wrapline is running" if running
                       else "Maya MCP by Wrapline is off. Use Claude > Start bridge.")
        timer = QtCore.QTimer(dot)
        bright = [False]

        def blink():
            bright[0] = not bright[0]
            colour = ("#35d065" if bright[0] else "#1e6b39") if running else "#e5484d"
            dot.setStyleSheet("border-radius: 4px; background: %s;" % colour)
            for action in bar.actions():  # follow the menu when Maya switches menu sets
                if action.text() == "Claude":
                    area = bar.actionGeometry(action)
                    if area.width():
                        dot.move(area.right() + 4, area.center().y() - 3)
                        dot.show()
                        return
            dot.hide()

        timer.timeout.connect(blink)
        timer.start(600)
        blink()
        builtins._claude_maya_dot = dot
    except Exception:  # the dot must never stop the bridge from working
        traceback.print_exc()


def stop_bridge():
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
    threading.Thread(target=_serve, args=(server, _token()), daemon=True).start()
    _show_dot(True)
    print("Claude bridge listening on %s:%d" % (HOST, PORT))


MENU = "claudeBridgeMenu"
VERSION = "1.8.0"
SUPPORT_EMAIL = "support@wrapline.in"
ISSUES_URL = "https://github.com/imajoy/wrapline-maya-mcp/issues"


LOGO = (
    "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"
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
QMenu { background: #1F2022; border: 1px solid #34363A; border-radius: 10px; padding: 6px; color: #E3E7EE; }
QMenu::item { padding: 7px 22px 7px 28px; border-radius: 6px; background: transparent; }
QMenu::item:selected { background: #3D8BFF; color: #FFFFFF; }
QMenu::separator { height: 1px; background: #34363A; margin: 5px 8px; }
QMenu::indicator { width: 10px; height: 10px; left: 9px; border-radius: 3px; border: 1px solid #7C828D; }
QMenu::indicator:checked { background: #48D1C9; border-color: #48D1C9; }
"""


def _style_menu():
    try:
        QtCore, QtGui, QtWidgets, window = _qt()
        for action in window.menuBar().actions():
            menu = action.menu() if action.text() == "Claude" else None
            if menu:
                menu.setWindowFlags(menu.windowFlags() | QtCore.Qt.FramelessWindowHint
                                    | QtCore.Qt.NoDropShadowWindowHint)
                menu.setAttribute(QtCore.Qt.WA_TranslucentBackground)
                menu.setCursor(QtCore.Qt.PointingHandCursor)
                menu.setStyleSheet(MENU_STYLE)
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
            font = self.font()
            font.setPixelSize(12)
            font.setBold(True)
            self.setFont(font)
            if kind == "close":
                self.setFixedSize(24, 24)
            else:
                self.setFixedSize(max(88, self.fontMetrics().boundingRect(text).width() + 36), 32)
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
        widget.setStyleSheet("color: %s; font-size: %dpx; font-weight: %d; background: transparent;"
                             % (colour, size, weight))
        return widget

    class Card(QtWidgets.QDialog):
        def __init__(self):
            super(Card, self).__init__(window, Qt.Tool | Qt.FramelessWindowHint)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.grab_at, self.leaving = None, False
            outer = QtWidgets.QVBoxLayout(self)
            outer.setContentsMargins(14, 14, 14, 14)
            frame = QtWidgets.QFrame()
            frame.setObjectName("wraplineCard")
            frame.setStyleSheet("#wraplineCard { background: #1F2022; border: 1px solid #34363A;"
                                " border-radius: 16px; }")
            outer.addWidget(frame)
            body = QtWidgets.QVBoxLayout(frame)
            body.setContentsMargins(18, 16, 16, 12)
            body.setSpacing(14)
            head = QtWidgets.QHBoxLayout()
            head.setSpacing(10)
            logo = QtGui.QPixmap()
            logo.loadFromData(base64.b64decode(LOGO))
            icon = QtWidgets.QLabel()
            icon.setPixmap(logo.scaled(32, 32, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            head.addWidget(icon)
            titles = QtWidgets.QVBoxLayout()
            titles.setSpacing(0)
            titles.addWidget(label("Maya MCP by Wrapline", "#F4F6FA", 13, 700))
            titles.addWidget(label(subtitle, "#9AA0AA", 11))
            head.addLayout(titles)
            head.addStretch(1)
            close = Button(u"✕", "close")
            close.clicked.connect(lambda *_: self.leave())
            head.addWidget(close, 0, Qt.AlignTop)
            body.addLayout(head)
            text = label(message, "#E3E7EE", 12)
            text.setWordWrap(True)
            text.setFixedWidth(300)
            body.addWidget(text)
            row = QtWidgets.QHBoxLayout()
            row.setSpacing(8)
            row.addStretch(1)
            for name, primary, action in buttons:
                button = Button(name, "primary" if primary else "plain")
                button.clicked.connect(lambda *_, run=action: self.leave(run))
                row.addWidget(button)
            body.addLayout(row)
            body.addWidget(label(u"© AJOY", "#5F9E8F", 10, 600), 0, Qt.AlignRight)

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

        def paintEvent(self, event):
            painter = QtGui.QPainter(self)
            painter.setRenderHint(QtGui.QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QtGui.QColor(0, 0, 0, 7))
            for spread in range(14):  # soft shadow
                painter.drawRoundedRect(self.rect().adjusted(spread, spread + 2, -spread, -spread), 24, 24)
            painter.end()

        def mousePressEvent(self, event):
            if event.button() == Qt.LeftButton and event.pos().y() < 76:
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
        choice = cmds.confirmDialog(title="Maya MCP by Wrapline", message=message, button=names,
                                    dismissString=names[0])
        for name, _, action in buttons:
            if name == choice and action:
                action()


def _report_problem():
    """Open a pre-filled report. Nothing is sent until the person sends it."""
    def email():
        body = ("What I did:\n\nWhat happened:\n\n"
                "Maya version: %s\nBridge version: %s\nSystem: %s\n"
                % (cmds.about(version=True), VERSION, cmds.about(operatingSystem=True)))
        query = urllib.parse.urlencode({"subject": "Maya MCP bug report", "body": body},
                                       quote_via=urllib.parse.quote)
        webbrowser.open("mailto:%s?%s" % (SUPPORT_EMAIL, query))

    _dialog("Report a problem", "Tell us what you did and what happened.\n" + SUPPORT_EMAIL,
            [("Close", False, None), ("GitHub", False, lambda: webbrowser.open(ISSUES_URL)),
             ("Email", True, email)])


def _about():
    _dialog("Version %s" % VERSION,
            u"© 2026 Ajoy Pal (Wrapline). All rights reserved.\n"
            u"Wrapline™ and this logo are trademarks of Wrapline.\n"
            u"Do not modify, resell or redistribute without permission.",
            [("Close", True, None)])


def _remove_menu():
    if cmds.menu(MENU, exists=True):
        cmds.deleteUI(MENU)


def _add_menu():
    _remove_menu()
    window = maya.mel.eval("$claudeTmp = $gMainWindow")
    cmds.menu(MENU, label="Claude", parent=window, tearOff=False)
    cmds.menuItem(label="Start bridge", command=lambda *_: start_bridge())
    cmds.menuItem(label="Stop bridge", command=lambda *_: stop_bridge())
    cmds.menuItem(divider=True)
    cmds.menuItem(label="Safety lock (joints and skin)", checkBox=_lock_on(),
                  command=lambda on, *_: cmds.optionVar(intValue=(LOCK_VAR, int(on))))
    cmds.menuItem(label="About and license", command=lambda *_: _about())
    cmds.menuItem(label="Report a problem", command=lambda *_: _report_problem())
    _style_menu()


def maya_useNewAPI():
    pass


def initializePlugin(plugin):
    om.MFnPlugin(plugin, "Wrapline", VERSION)
    if cmds.about(batch=True):
        return
    start_bridge()
    maya.utils.executeDeferred(_add_menu)


def uninitializePlugin(plugin):
    stop_bridge()
    _hide_dot()
    _close_dialog()
    if not cmds.about(batch=True):
        _remove_menu()
