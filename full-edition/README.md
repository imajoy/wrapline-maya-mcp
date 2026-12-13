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

Writes `full-edition/dist/Wrapline_MCP_for_Maya_Windows.zip` and `..._Mac.zip` (not committed). The build stops if the versions in
`.claude-plugin/plugin.json`, `server/index.js` and `maya/claude_bridge.py` do not match, or if `README.md` has no entry for the version or `docs/RELEASE_NOTES.md` is missing.

## Releasing

1. Bump the version in every place (plug-in, server, manifests, `install_in_maya.py`) and add the entry to the README Changes list and `docs/RELEASE_NOTES.md`.
2. Run both builds; `full-edition/build.py` rewrites `version.json`.
3. Push to `main`. The release robot (`.github/workflows/release.yml`) builds both zips and publishes the release; nothing is uploaded by hand.

## What the Windows setup leaves on the computer

- `%LOCALAPPDATA%\Wrapline\MayaMCP`: the tool and its private Node.js
- `%LOCALAPPDATA%\Wrapline\Setup`: a small copy of the setup with `Update_or_Repair_Wrapline_MCP_for_Maya.bat` (so the download can be deleted)
- `%LOCALAPPDATA%\Wrapline\Uninstall`: `Remove_Wrapline_MCP_for_Maya.bat`


## When the setup deletes the download

After a successful install the Windows setup deletes the folder it ran from and the Windows zip, but only for a normal download:
the folder must be inside Downloads, Desktop or Temp. It never deletes anything when a file named `KEEP_THIS_FOLDER.txt` is in
that folder or in any folder above it, or when a `.git` folder is there. Keep that file in your own release folder (the one you build into).
