// Maya: Wrapline MCP > Connect a new AI app. Finds AI apps that were installed after the setup and adds the tool to them. node connect_apps.js
// Apps that have it already are not touched, so nothing that runs is interrupted. Prints one line of JSON. Nothing leaves this computer.
const fs = require("fs"), os = require("os"), path = require("path"), { spawnSync } = require("child_process");
const test = process.env.WRAPLINE_CONNECT_HOME, home = test || os.homedir(), win = process.platform === "win32", own = (name, ...rest) => (test ? path.join(home, ...rest) : process.env[name] || path.join(home, ...rest));
const local = own("LOCALAPPDATA", "AppData", "Local"), roaming = own("APPDATA", "AppData", "Roaming");
const base = win ? path.join(local, "Wrapline") : path.join(home, "Library", "Application Support", "Wrapline"), server = path.join(base, "MayaMCP", "server", "index.js");
const text = (f) => { try { return fs.readFileSync(f, "utf8"); } catch { return ""; } }, there = (f) => fs.existsSync(f), inside = (d) => { try { return fs.readdirSync(d); } catch { return []; } };
const out = { added: [], already: [], failed: [], claude: "missing", file: "" };
if (!there(server)) { console.log(JSON.stringify({ ...out, error: "setup" })); process.exit(0); }

const config = (test ? "" : process.env.XDG_CONFIG_HOME) || path.join(home, ".config"), dsh = (test ? "" : String(process.env.DSH_HOME || "").trim().replace(/^~(?=[\\/]|$)/, home)) || path.join(home, ".dsh");
for (const [app, script, files, sign] of [
  ["Antigravity", "antigravity_setup.js", [path.join(home, ".gemini", "config", "mcp_config.json"), path.join(home, ".gemini", "antigravity", "mcp_config.json")], /"wrapline_maya"/],
  ["DeepSeek", "deepseek_setup.js", [path.join(dsh, "cordis.patch.yml")], /id: *['"]?wrapline-maya/],
  ["OpenCode", "opencode_setup.js", [path.join(config, "opencode", "opencode.json"), path.join(config, "opencode", "opencode.jsonc")], /"wrapline_maya"/],
]) {
  if (files.some((f) => sign.test(text(f)))) { out.already.push(app); continue; }
  const env = { ...process.env, ...(test ? { WRAPLINE_DEEPSEEK_HOME: home, WRAPLINE_OPENCODE_HOME: home, WRAPLINE_ANTIGRAVITY_HOME: home } : {}) };
  const code = spawnSync(process.execPath, [path.join(__dirname, script), "add", process.execPath, server], { env, windowsHide: true, timeout: 20000 }).status;
  if (code === 0) out.added.push(app); else if (code !== 3) out.failed.push(app);
}
try {  // ChatGPT
  const dir = (test ? "" : process.env.CODEX_HOME) || path.join(home, ".codex"), file = path.join(dir, "config.toml"), was = text(file);
  if (/^\[mcp_servers\.wrapline_maya\]/m.test(was)) out.already.push("ChatGPT");
  else if (there(dir)) {
    if (there(file) && !was && fs.statSync(file).size) throw new Error("unreadable");
    const block = `[mcp_servers.wrapline_maya]\ncommand = ${JSON.stringify(process.execPath)}\nargs = [${JSON.stringify(server)}]\nenv = { WRAPLINE_CLIENT = "chatgpt" }\nstartup_timeout_sec = 30\ntool_timeout_sec = 120\n`;
    const nl = was.includes("\r\n") ? "\r\n" : "\n", part = `${file}.wrapline-new`;
    try { fs.writeFileSync(part, (was.trim() ? was.trimEnd() + nl + nl : "") + block.replace(/\n/g, nl)); fs.renameSync(part, file); } finally { fs.rmSync(part, { force: true }); }
    out.added.push("ChatGPT");
  }
} catch { out.failed.push("ChatGPT"); }
// Claude takes a new tool only after the person's own click on Install, so its file is only named here
const claudes = win ? [path.join(roaming, "Claude"), ...inside(path.join(local, "Claude-Data")).map((n) => path.join(local, "Claude-Data", n)), ...inside(path.join(local, "Packages")).filter((n) => /^Claude_/.test(n)).map((n) => path.join(local, "Packages", n, "LocalCache", "Roaming", "Claude"))]
  : [path.join(home, "Library", "Application Support", "Claude")];
const real = claudes.filter((d) => there(d));
const pack = [path.join(base, "Setup", "app", "maya-bridge.mcpb"), path.join(base, "MayaMCP", "maya-bridge.mcpb")].find(there) || "";
if (real.some((d) => there(path.join(d, "Claude Extensions", "maya-bridge", "manifest.json")) || /MayaMCP/.test(text(path.join(d, "claude_desktop_config.json"))))) { out.claude = "already"; out.already.push("Claude"); }
else if (real.length && pack) { out.claude = "add"; out.file = pack; }
console.log(JSON.stringify(out));
