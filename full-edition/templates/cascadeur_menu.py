import os

HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OFF = os.path.join(HOME, "off.txt")


def name():
    return "Wrapline MCP.Start with Cascadeur (on or off)"


def description():
    return "Whether the script server for Wrapline MCP starts by itself when Cascadeur opens"


def run(scene):
    if os.path.exists(OFF):
        os.remove(OFF)
        scene.info("Wrapline MCP: starts by itself again, from the next time Cascadeur opens")
    else:
        with open(OFF, "w", encoding="utf-8") as mark:
            mark.write("Wrapline MCP does not start with Cascadeur while this file is here.")
        scene.info("Wrapline MCP: will not start by itself any more. By hand: Scripts > MCP > Start script server")
