// Optional sign-in for invited people who work without Maya: a small window where the person types the mail ID. The same as Wrapline MCP > About > Sign in in Maya.
// Sent to Wrapline: the mail ID, this computer's name and a fingerprint of its number. Nothing else, and only after the person has pressed the button.
const fs = require("fs"), os = require("os"), path = require("path"), crypto = require("crypto"), { execFileSync } = require("child_process");
const win = process.platform === "win32", FILE = path.join(os.homedir(), ".wrapline_pro.json"), MAIL = /^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/;
const GATE = process.env.WRAPLINE_GATE || "@@GATE@@";
const SAY = { mail: "That does not look like a mail ID.", invited: "This mail ID is not invited. Check the spelling or write to support@wrapline.in.", full: "This mail ID is already used on its number of computers. Write to support@wrapline.in.",
  tries: "Too many tries. Please wait 15 minutes.", error: "Something went wrong at Wrapline. Please try again in a minute.", net: "No answer. Is this computer online?" };

function computer() {
  try {
    const out = win ? execFileSync(path.join(process.env.SystemRoot || "C:\\Windows", "System32", "reg.exe"), ["query", "HKLM\\SOFTWARE\\Microsoft\\Cryptography", "/v", "MachineGuid", "/reg:64"], { windowsHide: true, timeout: 5000 })
      : execFileSync("/usr/sbin/ioreg", ["-rd1", "-c", "IOPlatformExpertDevice"], { timeout: 5000 });
    const number = (/(?:MachineGuid\s+REG_SZ\s+|"IOPlatformUUID" = ")([0-9A-Za-z-]+)/.exec(String(out)) || [])[1];
    return number ? crypto.createHash("sha256").update(`wrapline|${number.toLowerCase()}`).digest("hex") : "";
  } catch { return ""; }
}

const WIN_ASK = String.raw`$ErrorActionPreference='Stop'
$q=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:WL_ASK))|ConvertFrom-Json
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$f=New-Object Windows.Forms.Form
$f.Text='Wrapline MCP'; $f.StartPosition='CenterScreen'; $f.FormBorderStyle='FixedDialog'; $f.MaximizeBox=$false; $f.MinimizeBox=$false; $f.ClientSize=New-Object Drawing.Size(420,210); $f.BackColor=[Drawing.Color]::FromArgb(43,43,43); $f.ForeColor=[Drawing.Color]::White; $f.Font=New-Object Drawing.Font('Segoe UI',10); $f.TopMost=$true
$h=New-Object Windows.Forms.Label; $h.Text=$q.title; $h.Font=New-Object Drawing.Font('Segoe UI Semibold',13); $h.UseMnemonic=$false; $h.SetBounds(24,18,372,30); $f.Controls.Add($h)
$t=New-Object Windows.Forms.Label; $t.Text=$q.text; $t.UseMnemonic=$false; $t.SetBounds(24,52,372,50); $f.Controls.Add($t)
$m=New-Object Windows.Forms.TextBox; $m.Text=$q.mail; $m.SetBounds(24,108,372,28); if($q.field){$f.Controls.Add($m)}
$k=New-Object Windows.Forms.Button; $k.Text='Close'; $k.DialogResult='Cancel'; $k.FlatStyle='Flat'; $k.SetBounds(180,158,100,34); $f.Controls.Add($k); $f.CancelButton=$k
if($q.ok){$d=New-Object Windows.Forms.Button; $d.Text=$q.ok; $d.DialogResult='OK'; $d.FlatStyle='Flat'; $d.BackColor=[Drawing.Color]::FromArgb(47,111,237); $d.SetBounds(296,158,100,34); $f.Controls.Add($d); if($q.field){$f.AcceptButton=$d}}
$f.Add_Shown({$f.Activate(); if($q.field){$m.Focus()|Out-Null; $m.SelectAll()}})
if($env:WL_TEST){$f.Add_Shown({$f.Close()})}
$a=$f.ShowDialog(); if($env:WL_TEST){$a='OK'}
[Console]::OutputEncoding=[Text.Encoding]::UTF8
@{ok=("$a" -eq 'OK');mail=$m.Text}|ConvertTo-Json -Compress`;
const MAC_ASK = `ObjC.import("Foundation");function run(){const app=Application.currentApplication();app.includeStandardAdditions=true;
const env=$.NSProcessInfo.processInfo.environment,q=JSON.parse(ObjC.unwrap($.NSString.alloc.initWithDataEncoding($.NSData.alloc.initWithBase64EncodedStringOptions(env.objectForKey("WL_ASK"),0),4)));
if(ObjC.unwrap(env.objectForKey("WL_TEST")))return JSON.stringify({ok:true,mail:q.mail||""});
const o={withTitle:"Wrapline MCP: "+q.title,buttons:q.ok?["Close",q.ok]:["Close"],defaultButton:q.field?q.ok:"Close"};if(q.field)o.defaultAnswer=q.mail||"";
try{app.activate();const a=app.displayDialog(q.text,o);return JSON.stringify({ok:!!q.ok&&a.buttonReturned===q.ok,mail:a.textReturned||""})}catch(e){return JSON.stringify({ok:false,mail:""})}}`;

function show(q) {
  if (process.env.WRAPLINE_SIGN_TEST) { const next = JSON.parse(process.env.WRAPLINE_SIGN_TEST); show.n = (show.n || 0) + 1; console.log(`SHOWN ${JSON.stringify(q)}`); return next[show.n - 1] || { ok: false, mail: "" }; }
  const [program, given] = win ? [path.join(process.env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe"), ["-NoProfile", "-STA", "-Command", WIN_ASK]] : ["/usr/bin/osascript", ["-l", "JavaScript", "-e", MAC_ASK]];
  const out = execFileSync(program, given, { env: { ...process.env, WL_ASK: Buffer.from(JSON.stringify(q), "utf8").toString("base64") }, windowsHide: true, maxBuffer: 1e6 });
  if (process.env.WL_TEST) { console.log(`WINDOW ${String(out).trim().split("\n").pop()}`); process.exit(0); }
  return JSON.parse(String(out).trim().split("\n").pop());
}
async function gate(data) {
  try {
    const answer = await fetch(GATE, { method: "POST", body: JSON.stringify(data), redirect: "follow", signal: AbortSignal.timeout(25000), headers: { "content-type": "text/plain;charset=utf-8" } });
    return answer.ok ? await answer.json() : { ok: false, why: "net" };
  } catch { return { ok: false, why: "net" }; }
}
const known = () => { try { const d = JSON.parse(fs.readFileSync(FILE, "utf8")); return d.key && d.mail ? d : null; } catch { return null; } };

(async () => {
  const now = known();
  if (now) {
    if (!show({ title: "Signed in", text: `You are signed in as ${now.mail}.`, ok: "Sign out" }).ok) return;
    fs.rmSync(FILE, { force: true });
    await gate({ do: "leave", key: now.key });
    show({ title: "Signed out", text: "Everything else works as before." });
    return;
  }
  const pc = computer();
  if (!pc) { show({ title: "Sign in", text: "This computer's system number could not be read. Write to support@wrapline.in." }); return; }
  let text = "Type your mail ID. Only for invited people; everything else works without it.", mail = "";
  for (;;) {
    const got = show({ title: "Sign in", text, field: true, mail, ok: "Sign in" });
    if (!got.ok) return;
    mail = String(got.mail || "").trim().toLowerCase();
    if (!MAIL.test(mail)) { text = SAY.mail; continue; }
    const answer = await gate({ do: "join", mail, pc, name: os.hostname().slice(0, 40) });
    if (answer.ok && answer.key) {
      fs.rmSync(FILE, { force: true });
      fs.writeFileSync(FILE, JSON.stringify({ mail, key: answer.key }), { mode: 0o600 });  // for this user only
      show({ title: "Signed in", text: `You are signed in as ${mail}. Close Claude fully, open it again and start a new chat.` });
      return;
    }
    text = SAY[answer.why] || SAY.error;
  }
})().catch(() => process.exit(1));
