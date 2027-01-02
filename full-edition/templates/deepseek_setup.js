// Adds the Wrapline tool to the settings of DeepSeek Harness (DeepSeek's own desktop app), or takes it out again. node deepseek_setup.js add|remove|pause [program] [server file]
// pause = the app lets go of the tool's folder while it is being replaced; the add that follows switches it on again.
// Only the entry wrapline-maya is touched. The app sees the change by itself, also while it is open. Ends with 0 = done, 3 = not on this computer, 4 or 5 = the settings were left as they were.
const fs = require("fs"), os = require("os"), path = require("path");
const [, , what, program, server] = process.argv, add = what === "add", test = process.env.WRAPLINE_DEEPSEEK_HOME, home = test || os.homedir();
const done = (code, say) => { if (say) console.log("      " + say); process.exit(code); };
process.on("uncaughtException", (e) => done(5, `The settings of DeepSeek could not be changed (${e.code || e.message}). Nothing in them was changed.`));
const own = !test && String(process.env.DSH_HOME || "").trim(), dsh = own ? path.resolve(own.replace(/^~(?=[\\/]|$)/, home)) : path.join(home, ".dsh"), file = path.join(dsh, "cordis.patch.yml");
const programs = test ? [] : process.platform === "win32"
  ? [process.env.APPDATA && path.join(process.env.APPDATA, "@deepseek-ai"), process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, "Programs", "DeepSeek Harness")]
  : ["/Applications/DeepSeek Harness.app", path.join(home, "Applications", "DeepSeek Harness.app"), path.join(home, "Library", "Application Support", "@deepseek-ai")];
if (add && ![dsh, ...programs].some((p) => p && fs.existsSync(p))) done(3);
if (add && !(program && server)) done(5, "The program for DeepSeek was not named.");

const nap = (ms) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
const patiently = (job) => { for (let n = 0; ; n++) try { return job(); } catch (e) { if (!["EPERM", "EACCES", "EBUSY"].includes(e.code) || n >= 10) throw e; nap(300); } };  // the app or a virus scanner can hold it for a moment
const write = (text) => {
  fs.mkdirSync(dsh, { recursive: true });
  const part = `${file}.wrapline-new`;
  try { fs.writeFileSync(part, text); patiently(() => fs.renameSync(part, file)); } finally { fs.rmSync(part, { force: true }); }
};
const raw = fs.existsSync(file) ? fs.readFileSync(file, "utf8").replace(/^\uFEFF/, "") : "", nl = raw.includes("\r\n") ? "\r\n" : "\n";
let lines = raw ? raw.replace(/\r\n/g, "\n").replace(/\n+$/, "").split("\n") : [];
const empty = (l) => !l.trim() || /^\s*#/.test(l), deep = (l) => /^ */.exec(l)[0].length, EMPTY_LIST = /^\[\s*\]\s*(#.*)?$/;
// It must be a plain list, one entry under the other. Anything else is left alone.
const real = lines.filter((l) => !empty(l)), body = /^---\s*$/.test(real[0] || "") ? real.slice(1) : real;
if (!(body.length === 1 && EMPTY_LIST.test(body[0])) && body.some((l, i) => /^ *\t/.test(l) || (deep(l) === 0 && !/^-( |$)/.test(l)) || (i === 0 && deep(l)))) {
  if (!add && !/wrapline-maya/.test(raw)) done(0);
  done(4, `The settings of DeepSeek look unusual, so they were left as they are: ${file}`);
}
if (what === "pause") {
  const at = lines.findIndex((l) => /^ *- id: *(['"]?)wrapline-maya\1 *(#.*)?$/.test(l)), col = at < 0 ? 0 : deep(lines[at]);
  if (at < 0) done(0);
  for (let i = at + 1; i < lines.length && (!lines[i].trim() || deep(lines[i]) > col); i++) if (/^ *disabled:/.test(lines[i])) done(0);
  lines.splice(at + 1, 0, `${" ".repeat(col + 2)}disabled: true # wrapline-pause`);
  write(lines.join(nl) + nl);
  done(0);
}
let off = false, had = false;
for (;;) {  // ours out, and the heading above it when nothing else stands under it
  const at = lines.findIndex((l) => /^ *- id: *(['"]?)wrapline-maya\1 *(#.*)?$/.test(l));
  if (at < 0) break;
  had = true;
  const col = deep(lines[at]); let end = at + 1;
  while (end < lines.length && (!lines[end].trim() || deep(lines[end]) > col)) end++;
  while (end > at + 1 && !lines[end - 1].trim()) end--;
  if (lines.slice(at, end).some((l) => /^ *disabled: *true\b/.test(l) && !/wrapline-pause/.test(l))) off = true;
  lines.splice(at, end - at);
  let up = at - 1; while (up >= 0 && empty(lines[up])) up--;
  const next = lines.slice(at).find((l) => !empty(l));
  if (up >= 0 && /^ *- insert: *(#.*)?$/.test(lines[up])) {
    const top = deep(lines[up]);
    if (!next || deep(next) <= top) lines.splice(up, 1);
    else if (!/^ *- /.test(next)) lines[up] = `${" ".repeat(top)}- insert: []`;
  }
}
if (!add && !had) done(0);
const q = (t) => `'${String(t).replace(/'/g, "''")}'`;
if (add) {
  if (raw && !fs.existsSync(`${file}.wrapline-backup`)) fs.copyFileSync(file, `${file}.wrapline-backup`);
  lines = lines.filter((l) => !EMPTY_LIST.test(l));
  lines.push("- insert:", "    - id: wrapline-maya", "      name: '@deepseek-ai/dsh-mcp-client'", ...(off ? ["      disabled: true"] : []),  // what the person switched off stays off
    "      config:", "        serverName: wrapline_maya", "        transport: stdio", `        command: ${q(program)}`, `        args: [${q(server)}]`,
    "        env:", "          WRAPLINE_CLIENT: deepseek", `          WRAPLINE_SETUP: ${q(Date.now())}`, "        toolCallTimeoutMs: 180000");  // the new time makes an open app start the new version
  write(lines.join(nl) + nl);
} else {
  if (lines.some((l) => !empty(l) && !/^---\s*$/.test(l))) write(lines.join(nl) + nl);
  else if (lines.some((l) => l.trim())) write([...lines, "[]"].join(nl) + nl);  // DeepSeek does not start with a file that holds only comments
  else patiently(() => fs.rmSync(file, { force: true }));
  fs.rmSync(`${file}.wrapline-backup`, { force: true });
}
done(0);
