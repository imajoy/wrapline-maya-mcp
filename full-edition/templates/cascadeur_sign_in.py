import json
import os
import subprocess

HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def name():
    return "Wrapline MCP.Sign in or out (invited people)"


def description():
    return "Opens a small window for the mail ID. Optional: everything else works without it"


def run(scene):
    try:
        with open(os.path.join(HOME, "node.json"), encoding="utf-8") as file:
            node = json.load(file)["node"]
        subprocess.Popen([node, os.path.join(HOME, "sign_in.js")], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        scene.info("Wrapline MCP: the sign-in window opens")
    except Exception:
        scene.error("Wrapline MCP: the sign-in window could not be opened. Run the Wrapline setup again.")
