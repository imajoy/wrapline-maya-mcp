// Puts the Wrapline start file where Cascadeur finds it, or takes it out again. node cascadeur_setup.js add|remove
// Cascadeur's program folder is never touched: only the person's own settings.json gets one more script folder.
const fs = require("fs"), os = require("os"), path = require("path");
const win = process.platform === "win32", up = path.join(os.homedir(), "Library", "Application Support"), base = win ? process.env.LOCALAPPDATA || path.join(os.homedir(), "AppData", "Local") : up;
const DATA = process.env.WRAPLINE_CASCADEUR_DATA || path.join(base, "Nekki Limited", "Cascadeur"), HOME = process.env.WRAPLINE_CASCADEUR_HOME || path.join(base, "Wrapline", "Cascadeur");
const FILE = path.join(DATA, "settings.json"), MENU = "wrapline_menu", add = process.argv[2] === "add", same = (a, b) => path.resolve(String(a)).toLowerCase() === path.resolve(b).toLowerCase();
const done = (code, say) => { if (say) console.log("      " + say); process.exit(code); };
process.on("uncaughtException", (e) => done(5, `Windows or macOS did not let the setup change Cascadeur's settings (${e.code || e.message}). Nothing in them was changed.`));
const HELD = ["EPERM", "EACCES", "EBUSY"], WAIT = Number(process.env.WRAPLINE_WAIT_MS || 20000), nap = (ms) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
let told = false, left = WAIT;
// A program that has just closed, or a virus scanner, can hold a file for some seconds: try again until it is free.
const patient = (job) => { for (;;) try { return job(); } catch (e) {
  if (!HELD.includes(e.code) || left <= 0) throw e;
  if (!told) console.log("      Waiting until Cascadeur's settings are free..."); told = true; left -= 500; nap(500); } };
const write = (to, text) => {
  fs.mkdirSync(path.dirname(to), { recursive: true });
  const part = `${to}.wrapline-new`, mode = fs.existsSync(to) ? fs.statSync(to).mode : 0, locked = mode && !(mode & 0o200);
  if (locked) fs.chmodSync(to, mode | 0o200);  // marked read-only: opened for this one change, marked again after it
  try {
    fs.writeFileSync(part, text);
    try { patient(() => fs.renameSync(part, to)); }
    catch (e) { if (!HELD.includes(e.code)) throw e; fs.writeFileSync(to, text); }  // may not be swapped, but perhaps written into
  } finally { fs.rmSync(part, { force: true }); if (locked) fs.chmodSync(to, mode); }
};

if (!fs.existsSync(DATA)) { if (!add) fs.rmSync(HOME, { recursive: true, force: true }); done(3); }  // not here, or never opened
let set = { ScriptsDir: "", Python: { Path: [], Commands: ["commands"], Scripts: ["scripts"] } };
if (fs.existsSync(FILE)) {
  if (win) try { patient(() => fs.renameSync(FILE, FILE)); } catch {}  // changes nothing, but waits until Cascadeur has written its last settings
  const raw = fs.readFileSync(FILE, "utf8").replace(/^\uFEFF/, "");
  if (raw.trim()) try { set = JSON.parse(raw); } catch { done(4, "Cascadeur's settings.json could not be read, so it was left alone."); }
  if (add && !fs.existsSync(`${FILE}.wrapline-backup`)) fs.copyFileSync(FILE, `${FILE}.wrapline-backup`);
}
if (!set || typeof set !== "object" || Array.isArray(set)) done(4, "Cascadeur's settings.json looks unusual, so it was left alone.");
const py = set.Python && typeof set.Python === "object" ? set.Python : (set.Python = {});
const list = (key, start = []) => (Array.isArray(py[key]) ? py[key] : start);
py.Path = list("Path").filter((p) => !same(p, HOME));
py.Scripts = list("Scripts", ["scripts"]).filter((p) => p !== MENU);
if (add) {
  const put = (from, ...to) => write(path.join(HOME, ...to), fs.readFileSync(path.join(__dirname, "cascadeur", from), "utf8"));
  put("start.py", "cascadeur_startup", "wrapline_start.py");
  put("menu.py", MENU, "with_cascadeur.py");
  if (fs.existsSync(path.join(__dirname, "cascadeur", "uninstall.py"))) put("uninstall.py", MENU, "uninstall.py");
  if (fs.existsSync(path.join(__dirname, "sign_in.js"))) {
    put("sign_in.py", MENU, "sign_in.py");
    write(path.join(HOME, "sign_in.js"), fs.readFileSync(path.join(__dirname, "sign_in.js"), "utf8"));
    write(path.join(HOME, "node.json"), JSON.stringify({ node: process.execPath }));
  }
  write(path.join(HOME, MENU, "__init__.py"), "");
  py.Path.push(HOME.replace(/\\/g, "/"));
  py.Scripts.push(MENU);
}
if (add || fs.existsSync(FILE)) write(FILE, JSON.stringify(set, null, 4) + "\n");
if (!add) { fs.rmSync(HOME, { recursive: true, force: true }); fs.rmSync(`${FILE}.wrapline-backup`, { force: true }); }
done(0);
