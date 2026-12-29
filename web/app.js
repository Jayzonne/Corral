const TOKEN = document.querySelector("meta[name=corral]").content, $ = s => document.querySelector(s);
let state = null, d = null, conf = null, words = {}, lang = "en";
let page = "overview", sel = null, tab = "apps", err = null, snaps = null, logApp = null, logText = "", seq = 0, frame = "", timer, quitting = false;

// ---- language, numbers, theme
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const t = (key, p = {}) => (words[key] ?? key).replace(/\{(\w+)\}/g, (_, k) => p[k] ?? "");
const say = m => t(m.code, m.params);
const fmt = (n, o) => new Intl.NumberFormat(lang, o).format(n);
const pct = v => v == null ? "–" : fmt(v / 100, { style: "percent", maximumFractionDigits: v < 10 ? 1 : 0 });
function size(v) {
  if (v == null) return "–";
  const [div, unit, dec] = v >= 2 ** 30 ? [2 ** 30, "gigabyte", 1] : v >= 2 ** 20 ? [2 ** 20, "megabyte", 0] : [1024, "kilobyte", 0];
  return fmt(v / div, { style: "unit", unit, maximumFractionDigits: dec });
}
const unit = (n, u) => fmt(n, { style: "unit", unit: u, unitDisplay: "short" });
const when = s => new Date(s * 1000).toLocaleString(lang, { dateStyle: "medium", timeStyle: "short" });
function dur(s) {
  const m = Math.max(0, Math.floor((Date.now() / 1000 - s) / 60));
  return m < 60 ? unit(m, "minute") : `${unit(Math.floor(m / 60), "hour")} ${unit(m % 60, "minute")}`;
}
const dark = matchMedia("(prefers-color-scheme: dark)");
const paint = () => document.documentElement.dataset.theme = conf.theme === "system" ? (dark.matches ? "dark" : "light") : conf.theme;
dark.addEventListener("change", () => conf && paint());
async function speak() {
  const want = conf.language === "auto" ? navigator.languages.map(l => l.slice(0, 2)).find(l => conf.languages[l]) ?? "en" : conf.language;
  const load = l => fetch(`/i18n/${l}.json`).then(r => r.json());
  words = { ...await load("en"), ...(want === "en" ? {} : await load(want)) };
  lang = document.documentElement.lang = want;
}

// ---- server
async function api(path, body) {
  const r = await fetch("/api/" + path, { method: body ? "POST" : "GET", headers: { "X-Corral": TOKEN, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  const j = await r.json();
  if (!r.ok) throw Object.assign(Error(j.code), { view: j });
  return j;
}
const problem = e => e.view ? say(e.view) : t(quitting ? "quit_done" : conf?.close_all ? "offline_all" : "offline");
async function act(path, body = {}) {
  err = null;
  try { await api(path, { id: sel, ...body }); } catch (e) { err = problem(e); }
  await refresh();
}
async function configure(change) {
  conf = await api("settings", change);
  paint(); await speak(); frame = ""; $("#side")._h = null; $("#main")._h = null;
  await refresh();
}
function ask(text, yes) {
  const D = $("#ask");
  D.querySelector("p").textContent = text; $("#yes").textContent = yes; $("#no").textContent = t("cancel");
  D.returnValue = ""; D.showModal(); $("#no").focus();
  return new Promise(r => { $("#yes").onclick = () => D.close("yes"); $("#no").onclick = () => D.close(""); D.onclose = () => r(D.returnValue === "yes"); });
}
async function refresh() {
  const my = ++seq;
  try {
    const s = await api("state"), want = page === "project" ? sel : null;
    if (want && !s.projects.some(p => p.id === want)) { state = s; return go("overview"); }
    const next = want ? await api("project?id=" + want) : null;
    if (my !== seq) return;
    quitting = s.quitting;
    if (d?.task && !next?.task) snaps = null;
    state = s; d = next;
  } catch (e) {
    if (my !== seq) return;
    frame = ""; $("#main")._h = null;
    $("#main").innerHTML = `<div class="empty">${esc(problem(e))}</div>`;
    return;
  }
  side(); render();
}
function go(to, id = null) {
  page = to; sel = id; d = null; err = null; snaps = null; logText = ""; frame = "";
  return refresh();
}

// Only touches what changed, and keeps keyboard focus.
function put(el, html) {
  if (!el || el._h === html) return;
  const a = document.activeElement, key = el.contains(a) && JSON.stringify(a.dataset);
  el.innerHTML = html; el._h = html;
  if (key && key !== "{}") for (const b of el.querySelectorAll("button,select")) if (JSON.stringify(b.dataset) === key) { b.focus(); break; }
}
const ST = { running: ["on", "running"], closing: ["wait", "closing_state"], stopped: ["muted", "stopped"] };
const badge = s => `<span class="${ST[s][0]}">${s === "stopped" ? "○" : "●"} ${esc(t(ST[s][1]))}</span>`;
const themes = () => `<div class="themes" role="group" aria-label="${esc(t("theme"))}">${["light", "dark", "system"].map(k => `<button data-theme-set="${k}" aria-pressed="${conf.theme === k}">${esc(t("theme_" + k))}</button>`).join("")}</div>`;

function side() {
  const nav = (to, label) => `<button class="nav" data-go="${to}" aria-current="${page === to}">${esc(t(label))}</button>`;
  if (!$("#list")) $("#side").innerHTML = `<div class="brand"><img src="/logo.svg" alt="">Corral</div><button id="searchb" data-act="find"></button><div id="top"></div><div class="side-h"></div><div id="list"></div><div id="bottom"></div>`;
  put($("#searchb"), `<span>${esc(t("search"))}</span><kbd>Ctrl K</kbd>`);
  const n = state.requests.length;
  put($("#top"), nav("overview", "overview") + (n || page === "requests" ? `<button class="nav" data-go="requests" aria-current="${page === "requests"}">${esc(t("requests"))} <span class="count num">${n}</span></button>` : ""));
  put($(".side-h"), `<span>${esc(t("projects"))}</span><button class="small" data-go="new">+ ${esc(t("new_project"))}</button>`);
  put($("#list"), state.projects.map(p => `<button class="nav" data-go="project" data-id="${p.id}" aria-current="${p.id === sel}">${esc(p.name)}<small>${badge(p.status)}${p.now ? `<span class="num"> · ${pct(p.now.cpu)} · ${size(p.now.mem)}</span>` : ""}</small></button>`).join(""));
  put($("#bottom"), nav("agents", "agents") + nav("settings", "settings") + themes());
}
function render() {
  if (page === "new" || page === "edit") return;
  ({ overview, project, settings, requests, agents })[page]();
}
const notice = (text, buttons = "", cls = "") => `<div class="notice ${cls}"${cls ? ' role="alert"' : ""}><span>${esc(text)}</span>${buttons}</div>`;
const button = (action, label, extra = "", cls = "small") => `<button class="${cls}" data-act="${action}" ${extra}>${esc(t(label))}</button>`;
const pending = () => state.requests.length ? notice(t("requests_waiting", { n: state.requests.length }), `<button class="small primary" data-go="requests">${esc(t("review"))}</button>`, "warn") : "";
const errors = () => pending() + problems();
const problems = () => err ? notice(err, button("ok", "dismiss"), "warn") : "";

// ---- overview
const METRICS = [["cpu", pct, () => 100], ["mem", size, () => state.machine.mem_total], ["gpu", pct, () => 100], ["vram", size, () => state.machine.vram_total]];
function meter(v, max, f) {
  if (v == null) return "–";
  return `${f(v)}${max ? `<span class="meter"><i style="width:${Math.min(100, v / max * 100).toFixed(1)}%"></i></span>` : ""}`;
}
function overview() {
  const m = state.machine, ps = state.projects;
  if (!ps.length) return put($("#main"), `${errors()}<div class="empty"><h1>${esc(t("empty_title"))}</h1><p>${esc(t("empty_text"))}</p><button class="primary" data-go="new">${esc(t("new_project"))}</button></div>`);
  const rows = ps.map(p => {
    const n = p.now, id = `data-id="${p.id}"`;
    return `<tr><td><button class="link" data-go="project" ${id}>${esc(p.name)}</button><div>${badge(p.status)}</div></td>${METRICS.map(([k, f, max]) => `<td class="num">${n ? meter(n[k], max(), f) : "–"}</td>`).join("")}<td class="num">${p.started ? dur(p.started) : "–"}</td><td>${p.status === "running" ? button("stop", "stop", id) : p.status === "stopped" ? button("start", "start", id) : ""}</td></tr>`;
  }).join("");
  put($("#main"), `<header><div><h1>${esc(t("overview"))}</h1><div class="muted num">${esc(t("computer"))} · ${esc(t("cpu"))} ${pct(m.cpu)} · ${esc(t("mem"))} ${size(m.mem)} ${esc(t("of", { max: size(m.mem_total) }))}</div></div><div class="actions">${ps.some(p => p.status === "running") ? button("stopall", "stop_all", "", "") : ""}<button class="primary" data-go="new">${esc(t("new_project"))}</button></div></header>${errors()}
  <div class="box" style="margin-top:20px"><table><thead><tr><th>${esc(t("name"))}</th>${METRICS.map(x => `<th>${esc(t(x[0]))}</th>`).join("")}<th>${esc(t("uptime"))}</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`);
}

// ---- one project
function trace(k, max, w, h) {
  const all = d.history.filter(p => p[k] != null);
  if (all.length < 2) return null;
  const end = all.at(-1).t, peak = Math.max(...all.map(p => p[k])), top = Math.max(peak * 1.15, (max || 0) * .05, 1);
  const pts = all.map(p => [(1 - (end - p.t) / 300) * w, h - 1 - p[k] / top * (h - 4)]).filter(p => p[0] >= 0);
  const line = pts.map(p => p[0].toFixed(1) + "," + p[1].toFixed(1));
  return { top, svg: `<path d="M${pts[0][0].toFixed(1)},${h}L${line.join("L")}L${w},${h}Z" fill="var(--series)" opacity=".15"/><polyline points="${line.join(" ")}" fill="none" stroke="var(--series)" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/>` };
}
function caption(k, v, max) {
  if (v == null) return t("no_reading");
  if (k === "mem" || k === "vram") return max ? t("of", { max: size(max) }) : "";
  return k === "cpu" && d.cfg.cpu_limit ? t("capped", { max: pct(d.cfg.cpu_limit) }) : "";
}
function project() {
  const M = $("#main");
  if (frame !== sel) { M._h = null; M.innerHTML = `<header></header><div id="notes"></div><div class="tiles"></div><div role="tablist"></div><section id="pane"></section>`; frame = sel; }
  const on = d.status === "running", closing = d.status === "closing", busy = d.task ? "disabled" : "";
  put(M.querySelector("header"), `<div><h1>${esc(d.name)}</h1><div>${badge(d.status)}${d.started ? `<span class="muted num"> · ${dur(d.started)}</span>` : ""}</div><div class="muted path">${esc(d.folder)}</div></div><div class="actions">${button("snapshot", "snapshot_do", busy, "")}${button("edit", "edit", "", "")}${on ? button("restart", "restart", "", "") + button("stop", "stop", "", "primary") : closing ? "" : button("start", "start", "", "primary")}</div>`);
  let n = errors();
  if (closing) n += notice(d.waiting.length ? t("waiting_for", { names: d.waiting.join(", ") }) : t("finishing"), button("cancel", "cancel_stop") + button("force", "force", "", "small danger"), "warn");
  if (d.task) n += notice(t("task_" + d.task));
  if (d.message) n += notice(say(d.message));
  const now = d.now, alert = d.cfg.mem_alert;
  if (now && alert && now.mem > alert * 2 ** 30) n += notice(t("mem_over", { used: size(now.mem), max: size(alert * 2 ** 30) }), "", "warn");
  for (const e of d.externals) n += notice(t("external", e), button("adopt", "adopt", `data-app="${e.app}" data-pid="${e.pid}"`));
  put($("#notes"), n);
  const T = M.querySelector(".tiles");
  T.hidden = tab === "stats"; T.style.display = T.hidden ? "none" : "";
  put(T, METRICS.map(([k, f, max]) => `<div class="tile"><div class="muted">${esc(t(k))}</div><div class="v num">${now ? f(now[k]) : "–"}</div><div class="cap muted num">${now ? esc(caption(k, now[k], max())) : ""}</div><svg data-k="${k}" viewBox="0 0 200 40" preserveAspectRatio="none" role="img" aria-label="${esc(t(k))}, ${esc(t("last_minutes"))}">${trace(k, max(), 200, 40)?.svg ?? ""}</svg></div>`).join(""));
  const L = M.querySelector("[role=tablist]");
  L.style.marginTop = tab === "stats" ? "20px" : "";
  put(L, ["apps", "stats", "logs", "snaps"].map(k => `<button role="tab" data-tab="${k}" aria-selected="${tab === k}">${esc(t({ apps: "applications", snaps: "snapshots" }[k] ?? k))}</button>`).join(""));
  const P = $("#pane");
  if (P._t !== tab) { P._t = tab; P._h = null; P.innerHTML = ""; }
  ({ apps, stats, logs, snaps: snapshots })[tab](P);
}
const cells = r => `<td class="num">${pct(r.cpu)}</td><td class="num">${size(r.mem)}</td><td class="num">${pct(r.gpu)}</td><td class="num">${size(r.vram)}</td><td class="num">${size(r.io)}/s</td>`;
function sum(rows) {
  const s = k => rows.some(r => r[k] == null) ? null : rows.reduce((a, r) => a + r[k], 0), cap = v => v == null ? null : Math.min(100, v);
  return { cpu: cap(s("cpu")), mem: s("mem"), gpu: cap(s("gpu")), vram: s("vram"), io: s("io") };
}
function apps(P) {
  if (!d.cfg.apps.length) return put(P, `<div class="empty">${esc(t("no_apps_yet"))}</div>`);
  const off = d.status === "closing" ? "disabled" : "";
  const body = [...d.cfg.apps, { id: null, name: t("other_processes") }].map(a => {
    const rows = d.rows.filter(r => (r.app ?? null) === a.id), id = `data-app="${a.id}" ${off}`;
    if (a.id === null && !rows.length) return "";
    return `<tr><td><b>${esc(a.name)}</b></td>${rows.length ? cells(sum(rows)) : `<td class="muted" colspan="5">${esc(t("stopped"))}</td>`}<td>${a.id === null ? "" : rows.length ? button("stopapp", "stop", id) : button("startapp", "launch", id)}</td></tr>`
      + rows.slice(0, 12).map(r => `<tr class="p"><td>${esc(r.name)} · ${r.pid}</td>${cells(r)}<td></td></tr>`).join("")
      + (rows.length > 12 ? `<tr class="p"><td colspan="7">${esc(t("more_processes", { n: rows.length - 12 }))}</td></tr>` : "");
  }).join("");
  put(P, `<div class="box"><table><thead><tr><th>${esc(t("application"))}</th>${["cpu", "mem", "gpu", "vram", "io"].map(k => `<th>${esc(t(k))}</th>`).join("")}<th></th></tr></thead><tbody>${body}</tbody></table></div>`);
}
function stats(P) {
  if (!d.now) return put(P, `<div class="empty">${esc(t("stats_empty"))}</div>`);
  const rate = v => size(v) + "/s";
  put(P, `<div class="charts">${[...METRICS, ["io", rate, () => 0]].map(([k, f, max]) => {
    const g = trace(k, max(), 400, 170);
    return `<div class="chart"><div class="top"><span class="muted">${esc(t(k))}</span><span class="muted num">${g ? f(g.top) : ""}</span></div><div class="v num">${f(d.now[k])}</div><svg data-k="${k}" viewBox="0 0 400 170" preserveAspectRatio="none" role="img" aria-label="${esc(t(k))}, ${esc(t("last_minutes"))}"><path d="M0,1H400M0,85H400M0,169H400" stroke="var(--line)" vector-effect="non-scaling-stroke"/>${g?.svg ?? ""}</svg><div class="axis muted num"><span>−${esc(unit(5, "minute"))}</span><span>${g ? esc(t("now")) : esc(t("no_reading"))}</span></div></div>`;
  }).join("")}</div>`);
}
function showLog() {
  const l = $("#log"); if (!l) return;
  const q = $("#logq").value.toLowerCase(), end = l.scrollTop + l.clientHeight >= l.scrollHeight - 20;
  const text = (q ? logText.split("\n").filter(x => x.toLowerCase().includes(q)).join("\n") : logText) || t(q ? "no_match" : "log_empty");
  if (l.textContent !== text) { l.textContent = text; if (end) l.scrollTop = l.scrollHeight; }
}
function logs(P) {
  const list = d.cfg.apps.filter(a => a.kind !== "console");
  if (!list.length) return put(P, `<div class="empty">${esc(t(d.cfg.apps.length ? "console_logs" : "no_apps_yet"))}</div>`);
  if (!list.some(a => a.id === logApp)) logApp = list[0].id;
  if (!$("#log")) P.innerHTML = `<div class="row"><select id="logs" aria-label="${esc(t("application"))}">${list.map(a => `<option value="${a.id}" ${a.id === logApp ? "selected" : ""}>${esc(a.name)}</option>`).join("")}</select><input id="logq" type="search" placeholder="${esc(t("log_filter"))}" aria-label="${esc(t("log_filter"))}">${button("copylog", "copy", "", "")}</div><div class="box"><pre id="log" tabindex="0"></pre></div>`;
  const id = logApp;
  api(`log?id=${sel}&app=${id}`).then(r => { if (id === logApp) { logText = r.text; showLog(); } }).catch(() => {});
}
function snapshots(P) {
  if (!$("#note")) P.innerHTML = `<div class="row"><input id="note" maxlength="200" placeholder="${esc(t("note_hint"))}" aria-label="${esc(t("note_hint"))}">${button("snapshot", "snapshot_do", "", "")}</div><div class="muted" style="margin-bottom:12px">${esc(t("snap_help"))}</div><div id="snaps"></div>`;
  if (!snaps) {
    const id = sel; snaps = {};
    api("snapshots?id=" + id).then(r => { if (id === sel) { snaps = r; snapList(); } }).catch(e => { snaps = { error: problem(e) }; snapList(); });
  }
  snapList();
}
function snapList() {
  const S = $("#snaps"); if (!S) return;
  if (!snaps?.items) return put(S, `<div class="empty">${esc(snaps?.error ?? t("loading"))}</div>`);
  if (!snaps.items.length) return put(S, `<div class="empty">${esc(t("no_snapshots"))}</div>`);
  const names = (list, n = list.length) => list.slice(0, 6).join(", ") + (n > 6 ? ", " + t("more_processes", { n: n - 6 }) : "");
  put(S, `<div class="box">${snaps.items.map(s => `<div class="snap"><div><b>${esc(s.note || t("no_note"))}</b><div class="muted">${esc(when(s.at))}${s.apps?.length ? " · " + esc(t("was_open", { names: s.apps.join(", ") })) : ""}</div>${s.nested?.length ? `<div class="wait">${esc(t("nested", { names: names(s.nested) }))}</div>` : ""}${s.ignored_count ? `<div class="muted">${esc(t("ignored", { names: names(s.ignored, s.ignored_count) }))}</div>` : ""}</div>${button("restore", "restore", `data-sha="${s.sha}" ${d.task ? "disabled" : ""}`)}</div>`).join("")}</div><p class="muted">${esc(t("disk_used", { size: size(snaps.size) }))}</p>`);
}

// ---- requests from agents and corral.json
function requests() {
  const M = $("#main"), kinds = k => esc(t("kind_" + k));
  const card = q => {
    const old = q.current?.apps ?? [], c = q.cfg;
    const same = (a, b) => ["name", "command", "args", "kind", "auto"].every(k => a[k] === b[k]);
    const rows = c?.apps.map(a => {
      const was = old.find(o => o.id === a.id), tag = q.kind === "create" ? "" : !was ? "new_tag" : same(a, was) ? "" : "changed_tag";
      return `<tr><td><b>${esc(a.name)}</b>${tag ? ` <span class="wait">${esc(t(tag))}</span>` : ""}</td><td class="cmd">${esc(a.command)}</td><td class="cmd">${esc(a.args) || "–"}</td><td>${kinds(a.kind)}</td></tr>`;
    }).join("");
    const gone = old.filter(o => c && !c.apps.some(a => a.id === o.id)).map(o => o.name);
    const limits = c ? [c.cpu_limit && `${t("cpu_limit")} : ${c.cpu_limit}`, c.mem_alert && `${t("mem_alert")} : ${c.mem_alert}`].filter(Boolean) : [];
    return `<div class="request box"><div class="pad"><b>${esc(t("req_" + q.kind, { by: q.by, name: q.name }))}</b><div class="muted path">${esc(c?.folder ?? q.current?.folder)}</div>${limits.map(l => `<div class="muted">${esc(l)}</div>`).join("")}${gone.length ? `<div class="wait">${esc(t("removed_apps", { names: gone.join(", ") }))}</div>` : ""}</div>${rows ? `<table><thead><tr><th>${esc(t("application"))}</th><th>${esc(t("program"))}</th><th>${esc(t("options"))}</th><th>${esc(t("opens_in"))}</th></tr></thead><tbody>${rows}</tbody></table>` : ""}<div class="pad row"><span class="grow muted">${rows ? esc(t("req_warning")) : ""}</span>${button("decline", "decline", `data-request="${q.id}"`, "")}${button("approve", "approve", `data-request="${q.id}"`, "primary")}</div></div>`;
  };
  put(M, `<h1>${esc(t("requests"))}</h1>${problems()}${state.requests.map(card).join("") || `<div class="empty">${esc(t("no_requests"))}</div>`}`);
}

// ---- connect an agent
function agents() {
  const M = $("#main");
  if (frame === "agents") return put($("#serr"), errors());
  frame = "agents"; M._h = null;
  const quoted = `"${conf.python}" "${conf.agent}"`;
  const json = JSON.stringify({ mcpServers: { corral: { command: conf.python, args: [conf.agent] } } }, null, 2);
  const block = (title, help, text) => `<h2>${esc(title)}</h2><div class="muted">${esc(t(help))}</div><div class="box code"><pre>${esc(text)}</pre>${button("copycode", "copy")}</div>`;
  M.innerHTML = `<div class="settings"><h1>${esc(t("agents"))}</h1><div id="serr"></div><p>${esc(t("agents_text"))}</p><div class="box"><div class="set"><label class="check"><input type="checkbox" id="allow" ${conf.agents ? "checked" : ""}>${esc(t("agents_allow"))}</label></div></div>
  ${block("Claude Code", "agents_run", `claude mcp add --scope user corral -- ${quoted}`)}${block("Codex", "agents_run", `codex mcp add corral -- ${quoted}`)}${block(t("agents_other"), "agents_json", json)}<h2>corral.json</h2><p class="muted">${esc(t("agents_file"))}</p></div>`;
}

// ---- settings
function settings() {
  if (frame === "settings") return put($("#serr"), errors());
  frame = "settings"; const M = $("#main"); M._h = null;
  M.innerHTML = `<div class="settings"><h1>${esc(t("settings"))}</h1><div id="serr"></div><div class="box" style="margin-top:18px">
  <div class="set"><label for="lang" class="check">${esc(t("language"))}</label><select id="lang"><option value="auto">${esc(t("language_auto"))}</option>${Object.entries(conf.languages).map(([k, n]) => `<option value="${k}" lang="${k}">${esc(n)}</option>`).join("")}</select></div>
  <div class="set"><span>${esc(t("theme"))}</span>${themes()}</div>
  <div class="set"><label class="check"><input type="checkbox" id="autostart" ${conf.autostart ? "checked" : ""}>${esc(t("autostart"))}</label></div>
  <div class="set"><label class="check"><input type="checkbox" id="closeall" ${conf.close_all ? "checked" : ""}>${esc(t("close_all"))}</label></div>
  <div class="set"><span>${esc(t("data_folder"))}</span><span class="muted path">${esc(conf.data)}</span></div>
  <div class="set"><span>${esc(t("version"))}</span><span class="muted num">${esc(conf.version)}</span></div></div>
  <div class="actions" style="margin-top:16px">${button("quit", "quit", "", "danger")}</div></div>`;
  $("#lang").value = conf.language;
}

// ---- create and edit
const appForm = (a = {}) => `<div class="appf" data-id="${esc(a.id)}"><div class="grid"><label>${esc(t("name"))}<input name="name" value="${esc(a.name)}"></label><label>${esc(t("opens_in"))}<select name="kind">${["window", "console", "background"].map(k => `<option value="${k}" ${a.kind === k ? "selected" : ""}>${esc(t("kind_" + k))}</option>`).join("")}</select></label></div><div class="grid"><label>${esc(t("program"))}<input name="command" value="${esc(a.command)}" spellcheck="false"></label><label>${esc(t("options"))}<input name="args" value="${esc(a.args)}" spellcheck="false"></label></div><div class="row" style="margin:0"><label class="check"><input type="checkbox" name="auto" ${a.auto === false ? "" : "checked"}>${esc(t("auto"))}</label><span class="grow"></span><button type="button" class="small danger" data-act="rmapp">${esc(t("remove"))}</button></div></div>`;
function editor(p) {
  const M = $("#main"); page = p ? "edit" : "new"; frame = ""; M._h = null; if (!p) sel = null;
  const limit = (key, max) => `<label>${esc(t(key))}<input name="${key}" type="number" min="1" ${max ? `max="${max}"` : ""} value="${p?.[key] ?? ""}" placeholder="${esc(t("none"))}"></label>`;
  M.innerHTML = `<form><h1>${esc(t(p ? "edit_project" : "new_project"))}</h1><div id="ferr"></div><div class="grid" style="margin-top:16px"><label>${esc(t("name"))}<input name="pname" value="${esc(p?.name)}"></label><label>${esc(t("folder"))}<input name="folder" value="${esc(p?.folder)}" placeholder="C:\\…" spellcheck="false"></label></div>
  <h2>${esc(t("applications"))}</h2><div id="apps">${(p?.apps ?? []).map(appForm).join("")}</div><div class="row"><button type="button" data-act="detect">${esc(t("detect"))}</button><button type="button" data-act="readfile">${esc(t("manifest_load"))}</button><button type="button" data-act="addapp">${esc(t("add_app"))}</button><span class="muted" id="dmsg" role="status"></span></div>
  <h2>${esc(t("limits"))}</h2><div class="grid">${limit("cpu_limit", 100)}${limit("mem_alert")}</div>
  <div class="row"><button class="primary">${esc(t("save"))}</button><button type="button" data-act="back">${esc(t("cancel"))}</button><span class="grow"></span>${p ? `<button type="button" data-act="export">${esc(t("manifest_save"))}</button><button type="button" class="danger" data-act="delete">${esc(t("delete"))}</button>` : ""}</div></form>`;
  side(); M.scrollTop = 0; M.querySelector("input").focus();
}
const readApps = () => [...document.querySelectorAll(".appf")].map(e => {
  const f = n => e.querySelector(`[name=${n}]`);
  return { id: e.dataset.id || null, name: f("name").value, kind: f("kind").value, command: f("command").value, args: f("args").value, auto: f("auto").checked };
});
const formError = e => { $("#ferr").innerHTML = notice(problem(e), "", "warn"); $("#ferr").scrollIntoView({ block: "center" }); };

// ---- quick search
let hits = [], hit = 0;
function commands() {
  const out = [];
  for (const p of state.projects) {
    out.push([p.name, t(ST[p.status][1]), () => go("project", p.id)]);
    if (p.status === "running") out.push([`${t("stop")} ${p.name}`, "", () => act("stop", { id: p.id })], [`${t("restart")} ${p.name}`, "", () => act("stop", { id: p.id, restart: true })]);
    if (p.status === "stopped") out.push([`${t("start")} ${p.name}`, "", () => act("start", { id: p.id })]);
  }
  out.push([t("overview"), "", () => go("overview")], [t("new_project"), "", () => editor()], [t("agents"), "", () => go("agents")], [t("settings"), "", () => go("settings")]);
  for (const k of ["light", "dark", "system"]) out.push([`${t("theme")} · ${t("theme_" + k)}`, "", () => configure({ theme: k })]);
  for (const [k, n] of Object.entries(conf.languages)) out.push([`${t("language")} · ${n}`, "", () => configure({ language: k })]);
  return out;
}
function search() {
  const q = $("#q").value.toLowerCase().trim().split(/\s+/);
  hits = commands().filter(c => q.every(w => c[0].toLowerCase().includes(w))).slice(0, 12); hit = Math.min(hit, Math.max(0, hits.length - 1));
  $("#hits").innerHTML = hits.map((h, i) => `<button data-hit="${i}" aria-selected="${i === hit}"><span>${esc(h[0])}</span><span class="muted">${esc(h[1])}</span></button>`).join("") || `<div class="empty">${esc(t("no_match"))}</div>`;
  $("#hits [aria-selected=true]")?.scrollIntoView({ block: "nearest" });
}
function find() {
  if (!state || $("#ask").open || $("#find").open || page === "edit" || page === "new") return;
  hit = 0; $("#q").value = ""; $("#q").placeholder = t("search_hint"); $("#q").setAttribute("aria-label", t("search_hint")); $("#find").showModal(); search();
}
const pick = i => { $("#find").close(); hits[i]?.[2](); };
$("#q").addEventListener("input", () => { hit = 0; search(); });
$("#q").addEventListener("keydown", e => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); hit = (hit + (e.key === "ArrowDown" ? 1 : -1) + hits.length) % (hits.length || 1); search(); }
  if (e.key === "Enter") { e.preventDefault(); pick(hit); }
});
$("#find").addEventListener("click", e => { if (e.target === $("#find")) $("#find").close(); });
document.addEventListener("keydown", e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); find(); } });

// ---- events
document.addEventListener("submit", async e => {
  e.preventDefault(); const f = e.target.elements;
  try {
    const r = await api("save", { id: page === "new" ? null : sel, name: f.pname.value, folder: f.folder.value, cpu_limit: f.cpu_limit.value, mem_alert: f.mem_alert.value, apps: readApps() });
    tab = "apps"; go("project", r.id);
  } catch (x) { formError(x); }
});
document.addEventListener("input", e => { if (e.target.id === "logq") showLog(); });
document.addEventListener("change", async e => {
  if (e.target.id === "logs") { logApp = e.target.value; logText = ""; showLog(); render(); }
  if (e.target.id === "lang") configure({ language: e.target.value });
  if (e.target.id === "closeall") conf = await api("settings", { close_all: e.target.checked });
  if (e.target.id === "allow") conf = await api("settings", { agents: e.target.checked });
  if (e.target.id === "autostart") { try { conf = await api("settings", { autostart: e.target.checked }); } catch (x) { err = problem(x); e.target.checked = conf.autostart; render(); } }
});
document.addEventListener("click", async e => {
  const b = e.target.closest("button"); if (!b) return;
  const { id, app } = b.dataset, of = id ? { id } : {};
  if (b.dataset.hit) return pick(+b.dataset.hit);
  if (b.dataset.themeSet) { if (page !== "new" && page !== "edit") return configure({ theme: b.dataset.themeSet }); conf = await api("settings", { theme: b.dataset.themeSet }); paint(); return side(); }
  if (b.dataset.go) return b.dataset.go === "new" ? editor() : go(b.dataset.go, id);
  if (b.dataset.tab) { tab = b.dataset.tab; if (tab === "snaps") snaps = null; return project(); }
  switch (b.dataset.act) {
    case "find": return find();
    case "approve": case "decline": {
      b.disabled = true; err = null;
      const yes = b.dataset.act === "approve";
      try { const r = await api("decide", { request: b.dataset.request, approve: yes }); if (yes && r.project) { tab = "apps"; return go("project", r.project); } } catch (x) { err = problem(x); }
      return refresh();
    }
    case "copycode": await navigator.clipboard.writeText(b.parentNode.querySelector("pre").textContent); b.textContent = t("copied"); setTimeout(() => b.textContent = t("copy"), 1500); return;
    case "readfile":
      try {
        const f = document.querySelector("form").elements, m = await api("manifest?folder=" + encodeURIComponent(f.folder.value));
        f.pname.value ||= m.name; f.cpu_limit.value = m.cpu_limit ?? ""; f.mem_alert.value = m.mem_alert ?? "";
        $("#apps").innerHTML = (Array.isArray(m.apps) ? m.apps : []).map(a => appForm({ ...a, id: readApps().find(x => x.name === a.name)?.id })).join("");
      } catch (x) { formError(x); }
      return;
    case "export": if (await ask(t("manifest_save_ask"), t("manifest_save"))) { try { await api("export", { id: sel }); go("project", sel); } catch (x) { formError(x); } } return;
    case "edit": return editor(d.cfg);
    case "back": return page === "edit" ? go("project", sel) : go("overview");
    case "ok": err = null; return render();
    case "start": b.disabled = true; return act("start", of);
    case "stop": b.disabled = true; return act("stop", of);
    case "restart": b.disabled = true; return act("stop", { restart: true });
    case "startapp": b.disabled = true; return act("start", { app });
    case "stopapp": b.disabled = true; return act("stop", { app });
    case "cancel": return act("cancel");
    case "force": if (await ask(t("force_ask"), t("force"))) return act("stop", { force: true }); return;
    case "stopall":
      if (await ask(t("stop_all_ask"), t("stop_all"))) for (const p of state.projects.filter(p => p.status === "running")) await act("stop", { id: p.id });
      return;
    case "adopt": return act("adopt", { app, pid: +b.dataset.pid });
    case "snapshot": { const n = $("#note"), note = n?.value ?? ""; if (n) n.value = ""; tab = "snaps"; return act("snapshot", { note }); }
    case "restore": if (await ask(t("restore_ask"), t("restore"))) return act("restore", { sha: b.dataset.sha }); return;
    case "copylog": await navigator.clipboard.writeText($("#log").textContent); b.textContent = t("copied"); setTimeout(() => b.textContent = t("copy"), 1500); return;
    case "addapp": $("#apps").insertAdjacentHTML("beforeend", appForm()); $("#apps").lastElementChild.querySelector("input").focus(); return;
    case "rmapp": return b.closest(".appf").remove();
    case "detect":
      try {
        const r = await api("detect?folder=" + encodeURIComponent($("[name=folder]").value)), have = new Set(readApps().map(a => a.command.toLowerCase()));
        const add = r.apps.filter(a => !have.has(a.command.toLowerCase()));
        $("#apps").insertAdjacentHTML("beforeend", add.map(appForm).join(""));
        $("#dmsg").textContent = add.length ? t("detected", { n: add.length }) : t("detected_none");
      } catch (x) { formError(x); }
      return;
    case "delete": if (await ask(t("delete_ask"), t("remove"))) { try { await api("delete", { id: sel }); go("overview"); } catch (x) { formError(x); } } return;
    case "quit":
      if (await ask(t(conf.close_all ? "quit_all_ask" : "quit_ask"), t("quit"))) {
        quitting = true;
        try { await api("quit", {}); } catch { /* the server is gone, as asked */ }
        go("overview");
      }
  }
});
// Closing the window closes the projects too, so the browser asks first.
addEventListener("beforeunload", e => { if (conf?.close_all && !quitting && $("#main") && state?.projects.some(p => p.status === "running")) e.preventDefault(); });
document.addEventListener("pointermove", e => {
  const s = e.target.closest?.("svg[data-k]"), T = $("#tip"), k = s?.dataset.k, h = s && d?.history?.filter(p => p[k] != null);
  if (!h || h.length < 2) { T.style.display = "none"; return; }
  const r = s.getBoundingClientRect(), at = h.at(-1).t - 300 * (1 - (e.clientX - r.left) / r.width);
  const p = h.reduce((a, b) => Math.abs(b.t - at) < Math.abs(a.t - at) ? b : a), ago = Math.round(h.at(-1).t - p.t);
  const f = METRICS.find(m => m[0] === k)?.[1] ?? (v => size(v) + "/s");
  T.textContent = f(p[k]) + " · " + (ago ? new Intl.RelativeTimeFormat(lang).format(ago < 60 ? -ago : -Math.round(ago / 60), ago < 60 ? "second" : "minute") : t("now"));
  T.style.display = "block"; T.style.left = Math.min(innerWidth - T.offsetWidth - 8, e.clientX + 12) + "px"; T.style.top = e.clientY - 34 + "px";
});

(async () => {
  conf = await api("settings"); paint(); await speak();
  await refresh(); timer = setInterval(refresh, 2000);
})();
