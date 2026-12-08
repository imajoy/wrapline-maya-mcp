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
VERSION = "1.8.5"
CONTACT_URL = "https://wrapline.in/contact"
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
    """Open the contact page or GitHub. Nothing is sent until the person sends it."""
    _dialog("Report a problem",
            "Tell us what you did and what happened.\nMaya %s, bridge %s" % (cmds.about(version=True), VERSION),
            [("Close", False, None), ("GitHub", False, lambda: webbrowser.open(ISSUES_URL)),
             ("Contact", True, lambda: webbrowser.open(CONTACT_URL))])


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
