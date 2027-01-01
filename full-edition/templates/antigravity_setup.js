// Adds the Wrapline tool to Google Antigravity's own list of MCP servers, or takes it out again. node antigravity_setup.js add|remove [program] [server file]
// Only the entry wrapline_maya is touched. Ends with 0 = done, 3 = Antigravity is not on this computer, 4 or 5 = its list was left as it was.
const fs = require("fs"), os = require("os"), path = require("path");
const [, , what, program, server] = process.argv, add = what === "add", home = process.env.WRAPLINE_ANTIGRAVITY_HOME || os.homedir(), at = (...p) => path.join(home, ...p);
const done = (code, say) => { if (say) console.log("      " + say); process.exit(code); };
process.on("uncaughtException", (e) => done(5, `The list of Antigravity could not be changed (${e.code || e.message}). Nothing in it was changed.`));
const now = at(".gemini", "config", "mcp_config.json"), before = at(".gemini", "antigravity", "mcp_config.json");  // the file of today, and the one of older versions
const programs = process.env.WRAPLINE_ANTIGRAVITY_HOME ? [] : process.platform === "win32"
  ? [process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, "Programs", "Antigravity"), process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, "Programs", "Antigravity IDE"), process.env.APPDATA && path.join(process.env.APPDATA, "Antigravity"), process.env.APPDATA && path.join(process.env.APPDATA, "Antigravity IDE"), process.env.ProgramFiles && path.join(process.env.ProgramFiles, "Antigravity")]
  : ["/Applications/Antigravity.app", "/Applications/Antigravity IDE.app", at("Applications", "Antigravity.app"), at("Library", "Application Support", "Antigravity"), at("Library", "Application Support", "Antigravity IDE")];
// The folder .gemini alone is no proof: Google's other tools use it too.
const here = [now, at(".gemini", "antigravity"), at(".gemini", "antigravity-ide"), at(".gemini", "antigravity-cli"), at(".antigravity"), ...programs].some((p) => p && fs.existsSync(p));
const nap = (ms) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
const write = (to, text) => {
  fs.mkdirSync(path.dirname(to), { recursive: true });
  const part = `${to}.wrapline-new`;
  try {
    fs.writeFileSync(part, text);
    for (let n = 0; ; n++) try { return fs.renameSync(part, to); } catch (e) {  // Antigravity or a virus scanner can hold it for a moment
      if (!["EPERM", "EACCES", "EBUSY"].includes(e.code)) throw e;
      if (n >= 10) return fs.writeFileSync(to, text);
      nap(300);
    }
  } finally { fs.rmSync(part, { force: true }); }
};
const ours = (name, s) => name === "wrapline_maya" || /Wrapline[\\/]+MayaMCP[\\/]/.test([].concat((s && s.args) || []).join("|"));
const change = (file) => {
  let all = {};
  if (fs.existsSync(file)) {
    const raw = fs.readFileSync(file, "utf8").replace(/^\uFEFF/, "");
    if (raw.trim()) try { all = JSON.parse(raw); } catch { done(4, `The list of Antigravity could not be read, so it was left as it is: ${file}`); }
    if (!all || typeof all !== "object" || Array.isArray(all) || (all.mcpServers !== undefined && (!all.mcpServers || typeof all.mcpServers !== "object" || Array.isArray(all.mcpServers)))) done(4, `The list of Antigravity looks unusual, so it was left as it is: ${file}`);
    if (add && !fs.existsSync(`${file}.wrapline-backup`)) fs.copyFileSync(file, `${file}.wrapline-backup`);
  } else if (!add) return;
  const list = all.mcpServers || {}, had = Object.keys(list).filter((n) => ours(n, list[n])), old = list.wrapline_maya && typeof list.wrapline_maya === "object" ? list.wrapline_maya : {};
  if (!add && !had.length) return;
  for (const n of had) delete list[n];
  if (add) list.wrapline_maya = { ...(old.disabled ? { disabled: true } : {}), ...(Array.isArray(old.disabledTools) ? { disabledTools: old.disabledTools } : {}), command: program, args: [server], env: { WRAPLINE_CLIENT: "antigravity" } };  // what the person switched off there stays off
  all.mcpServers = list;
  write(file, JSON.stringify(all, null, 2) + "\n");
};
if (add && !here) done(3);
if (add && !(program && server)) done(5, "The program for Antigravity was not named.");
change(now);
if (fs.existsSync(before)) change(before);
else if (add && fs.existsSync(path.dirname(before)) && !fs.existsSync(at(".gemini", "config"))) change(before);
if (!add) for (const f of [now, before]) fs.rmSync(`${f}.wrapline-backup`, { force: true });
done(0);
