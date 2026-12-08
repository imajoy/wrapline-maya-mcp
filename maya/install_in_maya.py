"""Drag this file into the Maya viewport to install the Claude bridge."""
import os
import sys
import shutil

import maya.cmds as cmds

NAME = "claude_bridge.py"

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
        cmds.confirmDialog(title="Claude bridge", message="Install failed:\n%s" % exc)
        raise
    cmds.confirmDialog(title="Claude bridge",
                       message="Installed. It now starts with Maya.\n\n" + path)
