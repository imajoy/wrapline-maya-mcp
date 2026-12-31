"""Wrapline MCP: starts Cascadeur's own script server when Cascadeur opens. It listens on this computer only.
Every open Cascadeur gets its own line: the first one keeps 8765, where Cascadeur's own MCP expects it.
Off and on: Cascadeur menu Scripts > Wrapline MCP."""
import json
import os
import socket
import time

HOST, FIRST, MOST = "127.0.0.1", 8765, 10
HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OPEN, OFF = os.path.join(HOME, "open"), os.path.join(HOME, "off.txt")


def free(port):
    """Nobody listens there. On Windows two programs could share a port by accident, so it is tried for one alone."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as line:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            line.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        elif os.name != "nt":
            line.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # one that has just been closed counts as free
        try:
            line.bind((HOST, port))
            return True
        except OSError:
            return False


def note(port):
    os.makedirs(OPEN, exist_ok=True)
    for name in os.listdir(OPEN):  # its own older ones
        try:
            with open(os.path.join(OPEN, name), encoding="utf-8") as old:
                if json.load(old).get("pid") == os.getpid():
                    os.remove(os.path.join(OPEN, name))
        except (OSError, ValueError):
            pass
    with open(os.path.join(OPEN, "%d.json" % port), "w", encoding="utf-8") as mine:
        json.dump({"port": port, "pid": os.getpid()}, mine)


def begin():
    import scripts.mcp.script_server.server as server
    if os.environ.get("CASCADEUR_MCP_PORT") and not os.environ.get("WRAPLINE_CASCADEUR_LINE"):  # the person chose a port of their own
        if not server.is_running():
            server.start(None)
        note(int(os.environ["CASCADEUR_MCP_PORT"]))
        return True
    if server.is_running():  # Cascadeur's own setting was first: is that line really ours alone?
        server.stop(None)
        time.sleep(0.1)
    for port in range(FIRST, FIRST + MOST):
        if not free(port):
            continue
        os.environ["CASCADEUR_MCP_PORT"] = os.environ["WRAPLINE_CASCADEUR_LINE"] = str(port)  # the same line again after its scripts are reloaded
        if getattr(server, "GUIDE", None) and server.PORT != port:
            server.GUIDE = server.GUIDE.replace(str(server.PORT), str(port))
        server.PORT = port
        server.start(None, port=port)
        note(port)
        return True
    print("Wrapline MCP: %d Cascadeurs have their script server on already. This one stays without." % MOST)
    return False


def run():
    if not os.path.exists(OFF):
        begin()
