// Draws the night that server.js is running, from the same /api addresses the real pages use.
const $ = id => document.getElementById(id);
const wait = ms => new Promise(done => setTimeout(done, ms));
const clock = t => new Date(t).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone: "America/Edmonton" });
const capital = s => s[0].toUpperCase() + s.slice(1);
const GRID = { normal: "Grid normal", watch: "Grid tight", alert: "Grid alert", emergency: "Grid emergency" };
const WORD = { asked: "The box is asking", waiting: "Hasn't checked in", alert: "No answer", help: "Pressed Help", visitor: "Someone's going" };
const FAST = 30, MIDNIGHT = "2024-01-14";
let S = null, speed = FAST, people = {};      // people: name -> the id and link a neighbour answers with

const server = new Worker("server.js", { type: "module" });
// api.js uses fetch. The server isn't on the network here, so /api goes to the worker.
const network = window.fetch;
window.fetch = (path, init = {}) => !String(path).startsWith("/api/") ? network(path, init) : new Promise(done => {
  const { port1, port2 } = new MessageChannel();
  port1.onmessage = ({ data }) => { port1.close(); done(new Response(data.text, { status: data.status })); };
  server.postMessage({ method: init.method || "GET", path, body: init.body || "" }, [port2]);
});

// Fill a node only when its words change, so a click or a screen reader isn't cut off twice a second.
function put(node, ...children) {
  const next = el("div", {}, ...children);
  if (next.textContent === node.textContent) return;
  const focused = node.contains(document.activeElement);
  node.replaceChildren(...next.childNodes);
  if (focused) (node.querySelector("button") || node).focus();
}

// ---- the box -----------------------------------------------------------------
const dots = Array.from({ length: 104 }, () => $("matrix").appendChild(document.createElement("i")));
let buzzes = null;
function drawBox(b) {
  PATTERNS[b.display].join("").split("").forEach((c, i) => dots[i].classList.toggle("on", c === "#"));
  put($("boxline"), b.text);
  if (buzzes !== null && b.buzz > buzzes) { $("box").classList.remove("buzz"); void $("box").offsetWidth; $("box").classList.add("buzz"); }
  buzzes = b.buzz;
}
async function press(kind) {
  await send("/api/residents/margaret/press", { kind });
  if (kind === "help") setSpeed(FAST);      // the server slows to real time for a Help call, and here that's five minutes a neighbour
}
function story({ name, status, last_ok_at, alert: a }) {
  if (!a) return status === "asked" ? `The box is asking ${name} to press I'm OK.` : `${name} is fine. Press Help and see who gets asked.`;
  const next = a.chain[a.step + 1], then = next ? `it asks ${next}` : "this page turns red";
  if (a.nobody) return `Everyone on ${name}'s list has been asked and nobody is going, so this page stays red until somebody does.`;
  if (a.going) return `${capital(a.going)} said yes and should be there by ${a.eta}. If there's no word by ${clock(a.due)}, ${then}.`;
  const pressed = a.rule === "help" && last_ok_at > a.opened_at ? "I'm OK doesn't cancel a Help call, because somebody still has to look in. " : "";
  return pressed + `It's asking ${a.asking}. If nobody says yes by ${clock(a.due)}, ${then}.`;
}

// ---- who gets asked ------------------------------------------------------------
function person(r) {
  return [el("h3", {}, r.name, " ", el("small", {}, r.community), " ",
            el("span", { class: "status " + r.status }, r.status === "ok" ? `OK at ${r.last_ok}` : WORD[r.status])),
          r.alert && r.status !== "help" ? el("p", { class: "why" }, r.alert.reason) : null,
          r.alert ? el("ol", {}, r.alert.chain.map((name, i) => turn(r, r.alert, name, i))) : null];
}
function turn(r, a, name, i) {
  const { id } = people[name], going = a.going === name, asked = a.asked.includes(id);
  const moves = S.feed.filter(f => f.kind === "escalated" && f.rid === r.id);     // newest first, one for each step
  const at = i ? moves[a.step - i]?.t : a.opened_at;
  const when = going ? `going, there by ${a.eta}` : asked ? (at ? `asked at ${clock(at)}` : "asked") : i <= a.step ? "can't go"
    : i === a.step + 1 ? `next, at ${clock(a.due)}` : `after ${a.chain[i - 1]}`;
  const say = (action, words) => el("button", { class: "btn", "aria-label": `${capital(name)}: ${words} (${r.name})`, onclick: () => answer(name, a.id, action) }, words);
  return el("li", { class: going || (asked && !a.going) ? "now" : "" }, el("b", {}, capital(name)), " ", el("span", {}, when),
    el("div", {}, going ? [say("resolved", "I'm there"), say("cant", "I can't after all")] : asked && !a.going ? [say("going", "I'm going"), say("cant", "I can't")] : []));
}
function answer(name, alert, action) {
  const { token } = people[name];
  return send(token ? `/api/v/${token}/alerts/${alert}` : `/api/alerts/${alert}/${action}`, { action, eta_min: 15 });
}
async function send(path, body) {
  try { await api(path, body); } catch { /* the night moved on before the click landed, and refresh shows where to */ }
  await refresh();
}

// ---- the clock --------------------------------------------------------------------
async function refresh() {
  S = await api("/api/state");
  const over = S.now >= MIDNIGHT;
  if (over && speed) setSpeed(0);
  put($("time"), S.time);
  put($("mode"), S.date, over ? ". That's the end of the night." : speed ? `, ${FAST} times faster than it happened` : ", paused");
  put($("outside"), `${Math.round(S.conditions.temp_c)} °C outside`);
  put($("grid"), GRID[S.conditions.level]);
  $("grid").className = "level " + S.conditions.level;
  document.querySelectorAll("#pause, #skip, .press").forEach(b => { b.disabled = over; });
  const margaret = S.residents.find(r => r.id === "margaret");
  drawBox(margaret.box);
  put($("story"), story(margaret));
  for (const r of S.residents) put($(r.id) || $("people").appendChild(el("li", { id: r.id, tabindex: -1 })), ...person(r));
  put($("log"), S.feed.filter(f => f.kind !== "mode").map(f => el("li", {}, el("time", {}, clock(f.t)), " ", el("span", { class: f.kind }, f.text))));
  drawNobody(S.residents, r => el("button", { class: "btn", onclick: () => answer("the coordinator", r.alert.id, "going") }, "I'm going"));
}
function setSpeed(to) {
  speed = to;
  put($("pause"), to ? "Pause" : "Play");
  return api("/api/speed", { speed: to });
}
// From 3:15 PM, skip ahead until somebody hasn't answered.
async function begin() {
  await api("/api/mode", { mode: "replay", speed: FAST });
  await setSpeed(FAST);
  do { await api("/api/skip", {}); await wait(700); await refresh(); } while (!S.residents.some(r => r.alert));
}

$("reading").innerHTML = readingButtons();
drawBox({ display: "idle", text: "", buzz: 0 });
fetch("../data/demo_people.json").then(r => r.json()).then(d => {
  const name = id => d.volunteers.find(v => v.id === id).name;
  if (!S) $("people").replaceChildren(...d.residents.map(r => el("li", { id: r.id, tabindex: -1 },
    el("h3", {}, r.name, " ", el("small", {}, r.community)), el("p", { class: "why" }, `Asks ${r.volunteers.map(name).join(", then ")}, then the coordinator.`))));
});

const failed = why => { $("mode").textContent = `The server couldn't start in this browser (${why}). The picture on GitHub shows the same night.`; };
server.onerror = e => failed(e.message || "it didn't load");
server.onmessage = async ({ data }) => {
  if (data.failed) return failed(data.failed);
  people = Object.fromEntries((await api("/api/volunteer-links")).map(v => [v.name, v]));
  people["the coordinator"] = { id: "coordinator" };
  await begin();
  $("again").disabled = false;
  const look = () => api("/api/speed", { speed: document.hidden ? 0 : speed });     // the night waits while nobody's looking
  document.addEventListener("visibilitychange", look);
  look();
  for (;;) { await wait(500); await refresh().catch(console.error); }
};
