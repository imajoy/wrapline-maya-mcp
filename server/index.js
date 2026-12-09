// (c) 2026 Ajoy Pal (Wrapline). All rights reserved. Do not modify, resell or redistribute without permission.
// MCP server (stdio) that forwards each tool call to the Claude bridge plug-in inside Maya.
const fs = require("fs");
const net = require("net");
const os = require("os");
const path = require("path");
const readline = require("readline");

const HOST = "127.0.0.1";
const PORT = 7007;
const TOKEN_FILE = path.join(os.homedir(), ".claude_maya_token");

const NOARGS = { type: "object", properties: {} };
const obj = (properties, required = []) => ({ type: "object", properties, required });
const NAMES = { type: "array", items: { type: "string" }, minItems: 1 };
const tool = (name, action, title, readOnly, description, inputSchema = NOARGS) => ({
  name, action, title, description, inputSchema,
  annotations: { readOnlyHint: readOnly, destructiveHint: !readOnly },
});
const TOOLS = [
  tool("maya_rig_controls", "rig_controls", "Find animation controls", true,
    "List the rig's animation controls. Use before animating instead of guessing names.",
    obj({ contains: { type: "string" }, limit: { type: "integer" } })),
  tool("maya_check_animation", "check_animation", "Check animation for pops and flips", true,
    "Find likely pops, sudden jumps and rotation flips on the named controls (or the selection). Use after animating.",
    obj({ nodes: { type: "array", items: { type: "string" } }, start: { type: "number" }, end: { type: "number" } })),
  { ...tool("maya_plan", "plan", "Plan long work in steps", false,
      "Step list for the open scene, saved on this computer so long work can resume in a later chat. do: show, set (steps), update (step, status, note) or clear.",
      obj({ do: { type: "string", enum: ["show", "set", "update", "clear"] }, steps: { type: "array", items: { type: "string" } },
        step: { type: "integer" }, status: { type: "string", enum: ["done", "skipped", "pending"] }, note: { type: "string" } })),
    annotations: { readOnlyHint: false, destructiveHint: false } },
  tool("maya_status", "status", "Check if Maya is busy", true,
    "Whether Maya is still running a command, and the last finished result. Works while Maya is busy. Call once when needed; never poll in a loop."),
  tool("maya_scene_info", "scene_info", "Read scene info", true,
    "Scene path, unsaved state, frame range, top nodes and selection in Maya."),
  tool("maya_check_scene", "check_scene", "Check scene health", true,
    "Report units, frame rate, missing references and textures, and unknown nodes."),
  tool("maya_find_nodes", "find_nodes", "Find nodes", true,
    "Find nodes by name pattern (wildcards allowed) and/or node type.",
    obj({ pattern: { type: "string" }, node_type: { type: "string" }, limit: { type: "integer" } })),
  tool("maya_get_attributes", "get_attributes", "Read attributes", true,
    "Read attribute values of nodes. Without attribute names, returns the keyable ones.",
    obj({ nodes: NAMES, attributes: { type: "array", items: { type: "string" } } }, ["nodes"])),
  tool("maya_get_animation", "get_animation", "Read animation keys", true,
    "Keyframes (frame, value) on the keyable attributes of nodes. For long animation, narrow with attributes (long names such as translateX), start_frame and end_frame, and read in pieces.",
    obj({ nodes: NAMES, attributes: { type: "array", items: { type: "string" } }, start_frame: { type: "number" }, end_frame: { type: "number" } }, ["nodes"])),
  tool("maya_set_keyframes", "set_keyframes", "Set keyframes", false,
    "Set many keyframes at once as one undo step. Sets nothing if any attribute is missing or locked.",
    obj({ keys: { type: "array", minItems: 1, items: obj({ node: { type: "string" }, attribute: { type: "string" }, frame: { type: "number" }, value: { type: "number" } }, ["node", "attribute", "frame", "value"]) } }, ["keys"])),
  tool("maya_screenshot", "screenshot", "Take viewport screenshot", true,
    "Viewport image at the current frame. Costs much more than reading values: use only when the person asks to see it or looks cannot be judged from values. Keep size small unless detail matters.",
    obj({ size: { type: "string", enum: ["small", "large"] } })),
  tool("maya_preview_frames", "preview_frames", "Preview several frames", true,
    "Small viewport images of up to 4 frames. Costly: use only when motion must be seen; otherwise read keys with maya_get_animation. The current frame is restored.",
    obj({ frames: { type: "array", items: { type: "number" }, minItems: 1, maxItems: 4 } }, ["frames"])),
  tool("maya_execute_python", "python", "Run Python in Maya", false,
    "Run Python inside Maya (maya.cmds is available as cmds). Set a variable named result to return data. Scene edits in one call are one undo step; file operations cannot be undone.",
    obj({ code: { type: "string" } }, ["code"])),
  tool("maya_backup_scene", "backup", "Back up scene file", false,
    "Copy the last saved scene file into a claude_backups folder beside it."),
  tool("maya_undo", "undo", "Undo Claude's changes", false,
    "Undo recent changes made through this bridge. Stops at the person's own actions unless include_user_actions is true; set that only if they ask.",
    obj({ steps: { type: "integer" }, include_user_actions: { type: "boolean" } })),
  tool("maya_save_scene", "save", "Save scene", false,
    "Save the current Maya scene to its existing file."),
];

const MAX_TEXT = 12000;
const INSTRUCTIONS = "A safety lock blocks changes to joints and skin weights; only the person can turn it off in Maya, so never change it or work around it. Before a long plan, tell the person once to check Settings > Usage, because you cannot see their usage. If they say it is nearly used up, finish the current step, update the plan and stop. For work with more than three steps, plan before changing anything: call maya_plan show to resume unfinished work, otherwise set small steps that each finish well under a minute and tell the person the plan. Do one step at a time, check it by values, then update it. Marking a step done saves the scene, so mark it done only after the check passes. If a step fails twice, mark it skipped, go on with steps that do not depend on it, and tell the person. Short jobs need no plan. After finishing and checking a change outside a plan, call maya_save_scene. Never save a result that is wrong: undo or fix it first. Do not save if the person asked you not to. If the scene has no file name, ask them to save it once. Keep usage low. Do not take screenshots or preview frames unless the person asks to see the viewport, or the question is about how something looks and values cannot answer it. On heavy scenes such as rigs, never step through every frame in one script, and never move the time slider and read many values on every frame. Sample a few frames instead. Work in small batches of at most 6 frames per call and save the scene between calls. Key smooth parts such as the head and neck every 3 to 4 frames and let Maya fill in between. Check results on a few frames, not the whole range. Verify changes by reading values. Ask for only the nodes and attributes you need. If a tool says Maya is busy, not responding or still working, stop: do not retry or poll. Tell the person what happened and wait for them.";
// Compact JSON with short decimals, cut off when very long.
const compact = (data) => {
  const out = JSON.stringify(data, (key, v) => (v === null && key === "auto_backup" ? undefined : typeof v === "number" && !Number.isInteger(v) ? Number(v.toFixed(5)) : v)) || "";
  return out.length <= MAX_TEXT ? out : `${out.slice(0, MAX_TEXT)} ...[INCOMPLETE: ${out.length - MAX_TEXT} more characters not shown. Read the rest in smaller pieces: fewer nodes or attributes, or a frame range.]`;
};

// Narrow animation data here, so the Maya side does not need to change.
const narrow = (data, { attributes, start_frame = -Infinity, end_frame = Infinity }) =>
  Object.fromEntries(Object.entries(data).map(([node, curves]) => [node, typeof curves !== "object" ? curves :
    Object.fromEntries(Object.entries(curves)
      .filter(([name]) => !attributes || !attributes.length || attributes.includes(name))
      .map(([name, keys]) => [name, keys.filter(([frame]) => frame >= start_frame && frame <= end_frame)]))]));

const fail = (error) => ({ ok: false, error });

// Only the Claude desktop app may use Maya: its chat, and its Cowork and Code sessions.
let client = {};
const fromClaudeDesktop = () => /^(claude-ai\b|local-agent-mode-)/.test(client.name || "")
  || (client.name === "claude-code" && /-ccs\b/.test(client.version || ""));

function askMaya(request) {
  return new Promise((resolve) => {
    const unreachable = (why) => fail(`Cannot reach Maya (${why}). Open Maya and check that Claude > Start bridge has run.`);
    let token;
    try {
      token = fs.readFileSync(TOKEN_FILE, "utf8").trim();
    } catch (err) {
      return resolve(unreachable(err.code || err.message));
    }
    const chunks = [];
    let connected = false;
    let done = false;
    const socket = net.createConnection({ host: HOST, port: PORT });
    const finish = (reply) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      socket.destroy();
      resolve(reply);
    };
    let timer = setTimeout(() => finish(unreachable("connect timeout")), 5000);
    socket.on("connect", () => {
      connected = true;
      clearTimeout(timer);
      timer = setTimeout(() => finish(fail("Maya is not answering and may be frozen. Stop and ask the person to check Maya. Do not send the command again.")), 90000);
      socket.write(JSON.stringify({ ...request, token }) + "\n");
    });
    socket.on("data", (chunk) => chunks.push(chunk));
    socket.on("end", () => {
      try {
        finish(JSON.parse(Buffer.concat(chunks).toString("utf8")));
      } catch {
        finish(fail("Maya closed the connection without a valid answer."));
      }
    });
    socket.on("error", (err) => finish(connected ? fail(`Connection to Maya broke: ${err.message}`) : unreachable(err.code || err.message)));
  });
}

async function callTool(name, args) {
  const tool = TOOLS.find((t) => t.name === name);
  const text = (value, isError) => ({ content: [{ type: "text", text: value }], isError });
  if (!tool) return text(`Unknown tool: ${name}`, true);
  if (!fromClaudeDesktop()) return text(`Wrapline MCP for Maya works only in the Claude desktop app. This app identified itself as "${client.name || "unknown"}". Do not retry. Help: https://wrapline.in/contact`, true);
  const request = { ...args, action: tool.action };
  if (tool.action === "find_nodes" && request.limit === undefined) request.limit = 50;
  if (tool.action === "preview_frames") request.frames = (request.frames || []).slice(0, 4);
  if (tool.action === "get_animation") {
    delete request.attributes; delete request.start_frame; delete request.end_frame;
  }
  const reply = await askMaya(request);
  if (reply.ok && tool.action === "get_animation") reply.data = narrow(reply.data, args);
  if (!reply.ok) return text(reply.error || "Unknown error", true);
  const image = (data) => ({ type: "image", data, mimeType: "image/png" });
  if (tool.action === "screenshot") return { content: [image(reply.data.png_base64)] };
  if (tool.action === "preview_frames") {
    return { content: reply.data.images.flatMap((i) => [{ type: "text", text: `Frame ${i.frame}` }, image(i.png_base64)]) };
  }
  return text(compact(reply.data), Boolean(reply.data && reply.data.error));
}

const send = (message) => process.stdout.write(JSON.stringify(message) + "\n");

readline.createInterface({ input: process.stdin }).on("line", async (line) => {
  let message;
  try {
    message = JSON.parse(line);
  } catch {
    return;
  }
  if (message.id === undefined || !message.method) return; // notifications need no reply
  const params = message.params || {};
  const reply = { jsonrpc: "2.0", id: message.id };
  if (message.method === "initialize") {
    client = params.clientInfo || {};
    reply.result = { protocolVersion: params.protocolVersion || "2025-06-18", capabilities: { tools: {} }, serverInfo: { name: "maya", version: "1.0.0" }, instructions: INSTRUCTIONS };
  } else if (message.method === "tools/list") {
    reply.result = { tools: TOOLS.map(({ action, ...tool }) => tool) };
  } else if (message.method === "tools/call") {
    reply.result = await callTool(params.name, params.arguments || {});
  } else if (message.method === "ping") {
    reply.result = {};
  } else {
    reply.error = { code: -32601, message: `Method not found: ${message.method}` };
  }
  send(reply);
});
