"""Drag this file into the Maya viewport to install the Claude bridge."""
import os
import sys
import shutil

import maya.cmds as cmds

NAME = "claude_bridge.py"


def popup(source, message, button):
    """Use the plug-in's own Wrapline pop-up, or Maya's if that is not possible."""
    try:
        with open(source, encoding="utf-8") as handle:
            ui = {"__name__": "wrapline_ui"}
            exec(compile(handle.read(), source, "exec"), ui)
        ui["_dialog"]("Setup", message, [(button, True, None)])
    except Exception:
        cmds.confirmDialog(title="Wrapline MCP for Maya", message=message)

def onMayaDroppedPythonFile(*_):
    sys.modules.pop(__name__, None)  # so Maya reads this file again next time
    folder = os.path.join(cmds.internalVar(userAppDir=True),
                          cmds.about(version=True), "plug-ins")
    path = os.path.join(folder, NAME)
    source = os.path.join(os.path.dirname(os.path.abspath(__file__)), NAME)
    try:
        if cmds.pluginInfo(NAME, query=True, loaded=True):
            cmds.unloadPlugin(NAME, force=True)
        os.makedirs(folder, exist_ok=True)
        shutil.copyfile(source, path)
        cmds.loadPlugin(path)
        cmds.pluginInfo(path, edit=True, autoload=True)
        cmds.pluginInfo(savePluginPrefs=True)
    except Exception as exc:
        popup(source, "Install failed:\n%s" % exc, "Close")
        raise
    popup(source, "Installed. To use it: Wrapline MCP menu > Start bridge.", "Done")
