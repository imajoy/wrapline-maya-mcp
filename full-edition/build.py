#!/usr/bin/env python3
"""Builds the Wrapline MCP for Maya full edition (one-click setup, Claude and ChatGPT).

Run:  python3 build.py        Output: dist/Wrapline_MCP_for_Maya_Windows.zip and ..._Mac.zip

The plugin in the repo root is the source of truth. This script takes its server and
Maya plug-in and adds the small changes the full edition needs (ChatGPT allowed, setup program).
"""
import json, os, re, shutil, stat, sys, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
T = os.path.join(HERE, "templates")
DIST = os.path.join(HERE, "dist")
FOLDER = "Wrapline_MCP_for_Maya"


def read(*p):
    with open(os.path.join(*p), encoding="utf-8", newline="") as f:
        return f.read()


def once(text, old, new):
    if text.count(old) != 1:
        sys.exit("build failed: expected exactly one place to change, found %d: %s" % (text.count(old), old[:60]))
    return text.replace(old, new)


version = json.loads(read(ROOT, ".claude-plugin", "plugin.json"))["version"]
server = read(ROOT, "server", "index.js")
plugin = read(ROOT, "maya", "claude_bridge.py")
if 'version: "%s"' % version not in server or 'VERSION = "%s"' % version not in plugin:
    sys.exit("build failed: versions in plugin.json, server and plug-in do not match (%s)" % version)

TEST = "--test" in sys.argv  # a copy for testing: Maya then says when the final release of the same number is out
if TEST:
    plugin = once(plugin, "TEST_COPY = False", "TEST_COPY = True")
elif "TEST_COPY = False" not in plugin:
    sys.exit("build failed: TEST_COPY must be False in a release.")

# Keep the README and release notes up to date: the build stops if they do not mention this version.
_readme = read(ROOT, "README.md")
if "**%s:**" % version not in _readme:
    sys.exit("build failed: README.md has no change entry for version %s. Add it under Changes first." % version)
if not os.path.exists(os.path.join(ROOT, "docs", "RELEASE_NOTES.md")):
    sys.exit("build failed: docs/RELEASE_NOTES.md is missing.")

# The full edition's server: also allowed when the setup program wrote the app's settings.
full_server = once(server, "const INSTRUCTIONS = ",
                   'const CHATGPT = process.env.WRAPLINE_CLIENT === "chatgpt";\n'
                   'const SET_UP_BY_WRAPLINE = CHATGPT || process.env.WRAPLINE_CLIENT === "claude" || process.env.WRAPLINE_CLIENT === "antigravity" || process.env.WRAPLINE_CLIENT === "deepseek" || process.env.WRAPLINE_CLIENT === "opencode";\n'
                   'const FROM_CHATGPT = () => CHATGPT || /^(codex|chatgpt|openai)/i.test(client.name || "");\n'
                   'const INSTRUCTIONS = ')
full_server = once(full_server, "!fromClaudeDesktop()) return text(", "!fromClaudeDesktop() && !SET_UP_BY_WRAPLINE && !FROM_CHATGPT()) return text(")

# The .mcpb (fallback extension for Claude) uses the strict server that accepts only the Claude desktop app.
mcpb_tmp = os.path.join(DIST, "_mcpb")
shutil.rmtree(DIST, ignore_errors=True)
os.makedirs(os.path.join(mcpb_tmp, "server"))
for name in os.listdir(os.path.join(ROOT, "mcpb")):
    shutil.copy(os.path.join(ROOT, "mcpb", name), mcpb_tmp)
manifest = os.path.join(mcpb_tmp, "manifest.json")
data = json.loads(read(manifest))
data["version"] = version
with open(manifest, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2, ensure_ascii=False)
with open(os.path.join(mcpb_tmp, "server", "index.js"), "w", encoding="utf-8", newline="") as f:
    f.write(server)
mcpb_path = os.path.join(DIST, "maya-bridge.mcpb")
with zipfile.ZipFile(mcpb_path, "w", zipfile.ZIP_DEFLATED) as z:
    for d, _, files in os.walk(mcpb_tmp):
        for n in files:
            full = os.path.join(d, n)
            z.write(full, os.path.relpath(full, mcpb_tmp).replace(os.sep, "/"))
shutil.rmtree(mcpb_tmp)

install_py = read(T, "install_in_maya.py").replace('"@@PLUGIN@@"', repr(plugin))
compile(install_py, "install_in_maya.py", "exec")
for name in ("cascadeur_start.py", "cascadeur_menu.py", "cascadeur_sign_in.py", "cascadeur_uninstall.py"):
    compile(read(T, name), name, "exec")

COMMON = {
    "app/server/index.js": full_server,
    "app/maya/claude_bridge.py": plugin,
    "app/install_in_maya.py": install_py,
    "app/cascadeur_setup.js": read(T, "cascadeur_setup.js"),
    "app/antigravity_setup.js": read(T, "antigravity_setup.js"),
    "app/deepseek_setup.js": read(T, "deepseek_setup.js"),
    "app/opencode_setup.js": read(T, "opencode_setup.js"),
    "app/connect_apps.js": read(T, "connect_apps.js"),
    "app/cascadeur/start.py": read(T, "cascadeur_start.py"),
    "app/cascadeur/menu.py": read(T, "cascadeur_menu.py"),
    "app/cascadeur/sign_in.py": read(T, "cascadeur_sign_in.py"),
    "app/cascadeur/uninstall.py": read(T, "cascadeur_uninstall.py"),
    "app/sign_in.js": once(read(T, "sign_in.js"), "@@GATE@@", re.search(r'GATE = os\.environ\.get\("WRAPLINE_GATE"\) or "(https://[^"]+)"', plugin).group(1)),
    "LICENSE.txt": read(T, "LICENSE.txt"),
}
EDITIONS = {
    "Windows": {"1_START_HERE_Windows.bat": "1_START_HERE_Windows.bat", 
                "Check_Connection_Windows.bat": "Check_Connection_Windows.bat", "app/Check_Connection_Windows.bat": "Check_Connection_Windows.bat",
                "app/Setup.ps1": "Setup.ps1", "Sign_in_Windows.bat": "Sign_in_Windows.bat", "READ_ME.txt": "READ_ME_Windows.txt"},
    "Mac": {"1_START_HERE_Mac.command": "1_START_HERE_Mac.command", 
            "Check_Connection_Mac.command": "Check_Connection_Mac.command",
            "app/setup.sh": "setup.sh", "Sign_in_Mac.command": "Sign_in_Mac.command", "READ_ME.txt": "READ_ME_Mac.txt"},
}
for edition, files in EDITIONS.items():
    out = os.path.join(DIST, "Wrapline_MCP_for_Maya_%s.zip" % edition)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        def add(arc, content=None, src=None):
            info = zipfile.ZipInfo("%s/%s" % (FOLDER, arc), date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            run = arc.endswith((".command", ".sh"))
            info.external_attr = ((0o755 if run else 0o644) | stat.S_IFREG) << 16
            if content is None:
                with open(src, "rb") as f:
                    z.writestr(info, f.read())
            else:
                z.writestr(info, content.encode("utf-8"))
        for arc, content in COMMON.items():
            add(arc, content)
        for arc, template in files.items():
            add(arc, src=os.path.join(T, template))
        add("app/maya-bridge.mcpb", src=mcpb_path)
    print("built", out)
os.remove(mcpb_path)

# version.json: the one small file the website reads, so it always shows the newest version and notes
import datetime
notes = []
try:
    text = read(ROOT, "docs", "RELEASE_NOTES.md")
    block = text.split("What's new", 1)[1].split("\n\n", 1)[0]
    notes = [l[2:].strip().replace("**", "") for l in block.splitlines() if l.startswith("- ")]
except Exception:
    pass
if len(notes) > 6:
    sys.exit("build failed: docs/RELEASE_NOTES.md 'What's new' has %d items. Keep only this version's changes (6 or fewer); older ones belong in the README Changes list." % len(notes))
REPO = "https://github.com/imajoy/wrapline-maya-mcp"
meta = {
    "name": "Wrapline MCP for Maya",
    "version": version,
    "updated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"),
    "windows": REPO + "/releases/latest/download/Wrapline_MCP_for_Maya_Windows.zip",
    "mac": REPO + "/releases/latest/download/Wrapline_MCP_for_Maya_Mac.zip",
    "release": REPO + "/releases/latest",
    "whatsNew": notes,
}
least = read(HERE, "oldest_supported.txt").strip()  # versions older than this ask for an update before they go on
if not re.match(r"^\d+\.\d+\.\d+$", least) or tuple(map(int, least.split("."))) > tuple(map(int, version.split("."))):
    sys.exit("build failed: full-edition/oldest_supported.txt must hold a version that is not newer than this one.")
meta["minimum"] = least
with open(os.path.join(ROOT, "version.json"), "w", encoding="utf-8", newline="\n") as f:
    json.dump(meta, f, indent=2, ensure_ascii=False)
    f.write("\n")
print("version", version)
