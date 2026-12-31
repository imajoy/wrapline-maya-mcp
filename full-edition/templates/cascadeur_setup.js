// Puts the Wrapline start file where Cascadeur finds it, or takes it out again. node cascadeur_setup.js add|remove
// Cascadeur's program folder is never touched: only the person's own settings.json gets one more script folder.
const fs = require("fs"), os = require("os"), path = require("path");
const win = process.platform === "win32", up = path.join(os.homedir(), "Library", "Application Support"), base = win ? process.env.LOCALAPPDATA || path.join(os.homedir(), "AppData", "Local") : up;
const DATA = process.env.WRAPLINE_CASCADEUR_DATA || path.join(base, "Nekki Limited", "Cascadeur"), HOME = process.env.WRAPLINE_CASCADEUR_HOME || path.join(base, "Wrapline", "Cascadeur");
const FILE = path.join(DATA, "settings.json"), MENU = "wrapline_menu", add = process.argv[2] === "add", same = (a, b) => path.resolve(String(a)).toLowerCase() === path.resolve(b).toLowerCase();
const done = (code, say) => { if (say) console.log("      " + say); process.exit(code); };
const write = (to, text) => { fs.mkdirSync(path.dirname(to), { recursive: true }); const part = `${to}.wrapline-new`; fs.writeFileSync(part, text); fs.renameSync(part, to); };

if (!fs.existsSync(DATA)) { if (!add) fs.rmSync(HOME, { recursive: true, force: true }); done(3); }  // not here, or never opened
let set = { ScriptsDir: "", Python: { Path: [], Commands: ["commands"], Scripts: ["scripts"] } };
if (fs.existsSync(FILE)) {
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
