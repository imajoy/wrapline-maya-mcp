# (c) 2026 Ajoy Pal (Wrapline). All rights reserved. Do not modify, resell or redistribute without permission.
"""Drag this file into the Maya viewport to install the Claude bridge."""
import os
import sys

import maya.cmds as cmds

NAME = "claude_bridge.py"
PLUGIN = "@@PLUGIN@@"


def popup(message, subtitle, button):
    """Use the plug-in's own Wrapline pop-up, or Maya's if that is not possible."""
    try:
        ui = {"__name__": "wrapline_ui"}
        exec(compile(PLUGIN, "wrapline_ui", "exec"), ui)
        ui["_dialog"](subtitle, message, [(button, True, None)])
    except Exception:
        cmds.confirmDialog(title="Wrapline MCP for Maya", message=message)


def onMayaDroppedPythonFile(*_):
    sys.modules.pop(__name__, None)  # so Maya reads this file again next time
    folder = os.path.join(cmds.internalVar(userAppDir=True),
                          cmds.about(version=True), "plug-ins")
    path = os.path.join(folder, NAME)
    try:
        if cmds.pluginInfo(NAME, query=True, loaded=True):
            cmds.unloadPlugin(NAME, force=True)
        os.makedirs(folder, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(PLUGIN)
        cmds.loadPlugin(path)
        cmds.pluginInfo(path, edit=True, autoload=True)
        cmds.pluginInfo(savePluginPrefs=True)
    except Exception as exc:
        popup("Install failed:\n%s" % exc, "Setup", "Close")
        raise
    popup("Installed. To use it: Wrapline MCP menu > Start bridge.", "Setup", "Done")
