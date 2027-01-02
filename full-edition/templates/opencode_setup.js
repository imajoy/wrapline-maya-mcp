// Adds the Wrapline tool to the settings of OpenCode (desktop app and terminal, versions 1 and 2), or takes it out again. node opencode_setup.js add|remove|pause [program] [server file]
// Only the entry wrapline_maya is touched; notes and order of everything else stay. An open OpenCode sees the change by itself. pause = it lets go of the tool's folder while that is being replaced.
// Ends with 0 = done, 3 = not on this computer, 4 or 5 = the settings were left as they were.
const fs = require("fs"), os = require("os"), path = require("path");
const [, , what, program, server] = process.argv, add = what === "add", test = process.env.WRAPLINE_OPENCODE_HOME, home = test || os.homedir(), at = (...p) => path.join(home, ...p), NAME = "wrapline_maya";
const done = (code, say) => { if (say) console.log("      " + say); process.exit(code); };
process.on("uncaughtException", (e) => done(5, `The settings of OpenCode could not be changed (${e.code || e.message}). Nothing in them was changed.`));
const dir = !test && process.env.XDG_CONFIG_HOME ? path.join(process.env.XDG_CONFIG_HOME, "opencode") : at(".config", "opencode"), files = ["opencode.json", "opencode.jsonc"].map((f) => path.join(dir, f));
const programs = test ? [] : process.platform === "win32"
  ? [process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, "Programs", "OpenCode"), process.env.LOCALAPPDATA && path.join(process.env.LOCALAPPDATA, "OpenCode"), process.env.ProgramFiles && path.join(process.env.ProgramFiles, "OpenCode")]
  : ["/Applications/OpenCode.app", at("Applications", "OpenCode.app")];
if (add && ![dir, at(".local", "share", "opencode"), at(".opencode"), ...programs].some((p) => p && fs.existsSync(p))) done(3);
if (add && !(program && server)) done(5, "The program for OpenCode was not named.");

const nap = (ms) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
const patiently = (job) => { for (let n = 0; ; n++) try { return job(); } catch (e) { if (!["EPERM", "EACCES", "EBUSY"].includes(e.code) || n >= 10) throw e; nap(300); } };
const write = (to, text) => {
  fs.mkdirSync(path.dirname(to), { recursive: true });
  const part = `${to}.wrapline-new`;
  try { fs.writeFileSync(part, text); patiently(() => fs.renameSync(part, to)); } finally { fs.rmSync(part, { force: true }); }
};

// Reads JSON with notes and spare commas, and remembers where everything stands in the text.
function read(text) {
  let i = text.charCodeAt(0) === 0xFEFF ? 1 : 0;
  const odd = () => { throw new SyntaxError("odd"); };
  const gap = () => { for (;;) { const m = /^(\s+|\/\/[^\n]*|\/\*[\s\S]*?\*\/)/.exec(text.slice(i, i + 65536)); if (!m) return; i += m[0].length; } };
  const string = () => { const m = /^"(?:[^"\\\n]|\\.)*"/.exec(text.slice(i)); if (!m) odd(); i += m[0].length; return JSON.parse(m[0]); };
  const value = () => {
    gap(); const from = i, c = text[i];
    if (c === "{" || c === "[") {
      const list = c === "[", props = [], data = list ? [] : {}; i++;
      for (gap(); text[i] !== (list ? "]" : "}"); gap()) {
        const start = i; let key = null;
        if (!list) { key = string(); gap(); if (text[i++] !== ":") odd(); }
        const v = value(); const end = i; gap(); let comma = -1;
        if (text[i] === ",") comma = i++; else if (text[i] !== (list ? "]" : "}")) odd();
        props.push({ key, v, start, end, comma });
        if (list) data.push(v.data); else Object.defineProperty(data, key, { value: v.data, enumerable: true, configurable: true, writable: true });
      }
      i++;
      return { kind: list ? "list" : "map", data, props, from, to: i };
    }
    if (c === '"') { const data = string(); return { kind: "text", data, from, to: i }; }
    const m = /^(-?\d[\d.eE+-]*|true|false|null)/.exec(text.slice(i, i + 64)); if (!m) odd();
    i += m[0].length; return { kind: "plain", data: JSON.parse(m[0]), from, to: i };
  };
  const top = value(); gap(); if (i < text.length || top.kind !== "map") odd();
  return top;
}
const child = (map, key) => map && map.kind === "map" ? map.props.filter((p) => p.key === key).pop() : undefined;
const spaces = (text, pos) => /^[ \t]*/.exec(text.slice(text.lastIndexOf("\n", pos - 1) + 1))[0];
function put(text, map, key, data) {  // one more entry at the end of a map
  const nl = text.includes("\r\n") ? "\r\n" : "\n", inLine = !text.slice(map.from, map.to).includes("\n"), base = spaces(text, map.from), last = map.props[map.props.length - 1];
  const step = last && !inLine ? spaces(text, last.start) : base + "  ", unit = step.startsWith(base) && step.length > base.length ? step.slice(base.length) : "  ";
  const body = `${JSON.stringify(key)}: ${JSON.stringify(data, null, unit).replace(/\n/g, nl + step)}`;
  if (!last) return `${text.slice(0, map.from)}{${text.slice(map.from + 1, map.to - 1).trimEnd()}${nl}${step}${body}${nl}${base}}${text.slice(map.to)}`;
  const has = last.comma >= 0; let after = has ? last.comma + 1 : last.end;
  const note = /^[ \t]*(\/\/[^\r\n]*|\/\*[^\r\n]*?\*\/)/.exec(text.slice(after)); if (note) after += note[0].length;  // a note behind the last entry stays with it
  return `${text.slice(0, last.end)}${has ? "" : ","}${text.slice(last.end, after)}${nl}${step}${body}${has ? "," : ""}${text.slice(after)}`;
}
function cut(text, map, prop) {
  const n = map.props.indexOf(prop), before = map.props[n - 1];
  let from = prop.start, to = prop.comma >= 0 ? prop.comma + 1 : prop.end;
  if (prop.comma < 0 && before && before.comma >= 0) return text.slice(0, before.comma) + text.slice(before.comma + 1, prop.start).trimEnd() + text.slice(to);
  const line = text.lastIndexOf("\n", from - 1) + 1;
  if (!text.slice(line, from).trim()) { from = line; const rest = /^[ \t]*\r?\n/.exec(text.slice(to)); if (rest) to += rest[0].length; else from = Math.max(0, text[line - 2] === "\r" ? line - 2 : line - 1); }
  return text.slice(0, from) + text.slice(to);
}
const box = (top) => { const m = child(top, "mcp"), s = m && child(m.v, "servers"); return { mcp: m && m.v, servers: s && s.v.kind === "map" && !(s.v.data.type || s.v.data.command || s.v.data.url) ? s.v : undefined }; };  // version 2 keeps them one level deeper
const open = (file) => {
  const text = fs.readFileSync(file, "utf8");
  if (!text.trim()) return { text: "{}\n", top: read("{}\n") };
  let top; try { top = read(text); } catch { if (!add && !text.includes(NAME)) return null; done(4, `The settings of OpenCode could not be read, so they were left as they are: ${file}`); }
  const m = child(top, "mcp"); if (m && m.v.kind !== "map") { if (!add) return null; done(4, `The settings of OpenCode look unusual, so they were left as they are: ${file}`); }
  return { text, top };
};
const there = files.filter((f) => fs.existsSync(f)), all = there.map((f) => [f, open(f)]).filter(([, o]) => o);  // every file is read before the first one is changed
let off = false;
for (const [file, o] of all) {
  const was = o.text;
  for (;;) {
    const { mcp, servers } = box(o.top), holder = [servers, mcp].find((b) => child(b, NAME));
    if (!holder) break;
    const old = child(holder, NAME), d = old.v.data || {}, paused = (d.environment || {}).WRAPLINE_PAUSED, isOff = d.enabled === false || d.disabled === true;
    if (what === "pause") {
      if (isOff || old.v.kind !== "map") break;
      const next = { ...d, environment: { ...d.environment, WRAPLINE_PAUSED: "1" } }; if (holder === servers) next.disabled = true; else next.enabled = false;
      o.text = put(cut(o.text, holder, old), box(read(cut(o.text, holder, old)))[holder === servers ? "servers" : "mcp"], NAME, next); break;
    }
    if (isOff && !paused) off = true;  // what the person switched off stays off
    o.text = cut(o.text, holder, old); o.top = read(o.text);
  }
  if (!add && what !== "pause" && o.text !== was) { const m = child(o.top, "mcp"); if (m && !m.v.props.length && !/[^\s{}]/.test(o.text.slice(m.v.from, m.v.to))) { o.text = cut(o.text, o.top, m); } }
  o.was = was;
}
if (add) {
  const [file, o] = all[all.length - 1] || [files[0], { text: '{\n  "$schema": "https://opencode.ai/config.json"\n}\n' }];
  const environment = { WRAPLINE_CLIENT: "opencode", WRAPLINE_SETUP: String(Date.now()) };  // the new time makes an open app start the new version
  if (!o.top) o.top = read(o.text);
  if (!child(o.top, "mcp")) { o.text = put(o.text, o.top, "mcp", {}); o.top = read(o.text); }
  const { mcp, servers } = box(o.top), command = [program, server];
  o.text = servers ? put(o.text, servers, NAME, { type: "local", command, environment, codemode: false, ...(off ? { disabled: true } : {}) })
    : put(o.text, mcp, NAME, { type: "local", command, environment, codemode: false, timeout: 180000, enabled: !off });
  read(o.text);
  if (fs.existsSync(file) && !fs.existsSync(`${file}.wrapline-backup`)) fs.copyFileSync(file, `${file}.wrapline-backup`);
  if (!all.length) write(file, o.text);
}
for (const [file, o] of all) if (o.text !== o.was) { read(o.text); write(file, o.text); }
if (what === "remove") for (const f of files) fs.rmSync(`${f}.wrapline-backup`, { force: true });
done(0);
