# Wrapline MCP for Maya: full edition (one-click setup)

This folder builds the **separate download** from the repo's releases: a one-click setup for Windows and Mac that finds Maya,
the Claude desktop app and the ChatGPT desktop app, adds the tool to each, and fetches a private Node.js only if needed.

The plugin in the repo root is the **Claude-only edition** and stays strict: it works only in the Claude desktop app, has no setup
program and downloads nothing. The full edition is built from the same server and Maya plug-in, with these differences:

- the server also accepts ChatGPT, and Claude when the setup wrote Claude's settings file (environment value `WRAPLINE_CLIENT`);
- the setup scripts (`templates/Setup.ps1`, `templates/setup.sh`) copy files, add the tool to Maya, Claude and ChatGPT, and can remove it again.

## Build

```
python3 full-edition/build.py
```

Writes `full-edition/dist/Wrapline_MCP_for_Maya_Windows.zip` and `..._Mac.zip`. The build stops if the versions in
`.claude-plugin/plugin.json`, `server/index.js` and `maya/claude_bridge.py` do not match. Upload both zips to the GitHub release.
