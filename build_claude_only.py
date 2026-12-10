#!/usr/bin/env python3
"""Builds the Claude-only install files from this repo: claude-only/maya-bridge.mcpb and claude-only/install_in_maya.py.

Run:  python3 build_claude_only.py
Nothing is downloaded and no other app is involved.
"""
import json, os, shutil, sys, zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "claude-only")


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8", newline="") as f:
        return f.read()


version = json.loads(read(".claude-plugin", "plugin.json"))["version"]
server, plugin, manifest = read("server", "index.js"), read("maya", "claude_bridge.py"), json.loads(read("mcpb", "manifest.json"))
if 'version: "%s"' % version not in server or 'VERSION = "%s"' % version not in plugin or manifest["version"] != version:
    sys.exit("build failed: versions in plugin.json, mcpb/manifest.json, server and plug-in do not match (%s)" % version)

os.makedirs(OUT, exist_ok=True)
mcpb = os.path.join(OUT, "maya-bridge.mcpb")
with zipfile.ZipFile(mcpb, "w", zipfile.ZIP_DEFLATED) as z:
    for name in sorted(os.listdir(os.path.join(ROOT, "mcpb"))):
        z.write(os.path.join(ROOT, "mcpb", name), name)
    z.writestr("server/index.js", server.encode("utf-8"))

template = read("full-edition", "templates", "install_in_maya.py")  # the loader that carries the plug-in inside it
if '"@@PLUGIN@@"' not in template:
    sys.exit("build failed: loader template has no @@PLUGIN@@ place")
out_py = os.path.join(OUT, "install_in_maya.py")
with open(out_py, "w", encoding="utf-8", newline="") as f:
    f.write(template.replace('"@@PLUGIN@@"', repr(plugin)))
compile(read("claude-only", "install_in_maya.py"), "install_in_maya.py", "exec")
print("built", mcpb)
print("built", out_py)
print("version", version)
