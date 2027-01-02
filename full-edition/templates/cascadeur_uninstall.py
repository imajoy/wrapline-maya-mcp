import os
import subprocess

HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLACE = os.path.join(os.path.dirname(HOME), "Uninstall")


def name():
    return "Wrapline MCP.Uninstall"


def description():
    return "Asks once, then takes Wrapline MCP out of Cascadeur, Maya, Claude, ChatGPT, Antigravity, DeepSeek and OpenCode. Scenes stay"


def run(scene):
    try:
        if os.name == "nt":
            program = os.path.join(PLACE, "Remove_Wrapline_MCP_for_Maya.bat")
            if not os.path.isfile(program):
                raise OSError(program)
            subprocess.Popen('cmd.exe /c ""%s" -Ask"' % program, cwd=os.path.expanduser("~"), creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        else:
            program = os.path.join(PLACE, "Uninstall Wrapline MCP (asks first).command")
            if not os.path.isfile(program):
                raise OSError(program)
            subprocess.Popen(["open", program])
        scene.info("Wrapline MCP: the uninstaller opens")
    except Exception:
        scene.error("Wrapline MCP: the uninstaller was not found. Run the Wrapline setup once more, then try again.")
