(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch {} },
    del(k) { try { localStorage.removeItem(k); } catch {} },
  };
  let token = store.get("scooby_token") || "";
  let ws = null, wsReady = false, retry = 1000, pollTimer = null;
  const pending = new Map(); // task id -> bubble element

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

  async function api(path, opts = {}) {
    const r = await fetch(path, { ...opts, headers: { "Authorization": "Bearer " + token, "Content-Type": "application/json" } });
    if (r.status === 401) { signOut(); throw new Error("unauthorized"); }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || ("HTTP " + r.status));
    return data;
  }

  function toast(text) {
    const t = $("toast"); t.textContent = text; t.style.display = "block";
    setTimeout(() => { t.style.display = "none"; }, 6000);
    if (document.hidden && "Notification" in window && Notification.permission === "granted") new Notification("SCOOBY", { body: text });
  }

  function show(logged) { $("login").hidden = logged; $("app").hidden = !logged; }
  function signOut() { token = ""; store.del("scooby_token"); if (ws) ws.close(); show(false); }

  // ---- chat -----------------------------------------------------------
  function bubble(role, text, meta) {
    const b = el("div", "msg " + role, text);
    if (meta) b.appendChild(el("small", null, meta));
    $("msgs").appendChild(b); b.scrollIntoView({ block: "end" }); return b;
  }
  async function loadMessages() {
    const { messages } = await api("/api/messages");
    $("msgs").replaceChildren();
    messages.forEach(m => bubble(m.role, m.content, m.provider ? "via " + m.provider : ""));
    pending.forEach(b => $("msgs").appendChild(b));
  }
  async function send(text) {
    text = text.trim(); if (!text) return;
    bubble("user", text);
    const wait = bubble("assistant pending", "…");
    try {
      const { task_id } = await api("/api/chat", { method: "POST", body: JSON.stringify({ text }) });
      pending.set(task_id, wait);
    } catch (e) { wait.textContent = "Could not send: " + e.message; }
  }
  function onTask(t) {
    renderTasks();
    const b = pending.get(t.id); if (!b) return;
    if (t.status === "done") { pending.delete(t.id); loadMessages().then(() => speak(t.result)); }
    else if (t.status === "failed") { pending.delete(t.id); b.classList.remove("pending"); b.textContent = "⚠ " + (t.error || "failed"); }
  }
  $("f").addEventListener("submit", e => { e.preventDefault(); const q = $("q"); const v = q.value; q.value = ""; send(v); });

  // ---- tasks ----------------------------------------------------------
  async function renderTasks() {
    if (!$("v-tasks").classList.contains("on")) return;
    const { tasks } = await api("/api/tasks");
    $("tasklist").replaceChildren(...tasks.map(t => {
      const c = el("div", "card");
      const r = el("div", "row"); r.append(el("b", null, t.prompt.slice(0, 60)), el("span", "tag " + (t.status === "done" ? "ok" : t.status === "failed" ? "bad" : ""), t.status));
      c.append(r, el("div", "mut", new Date(t.ts * 1000).toLocaleString() + (t.provider ? " · " + t.provider : "") + (t.error ? " · " + t.error : "")));
      return c;
    }));
  }

  // ---- AI & budget ----------------------------------------------------
  async function renderAI() {
    const d = await api("/api/providers");
    $("provs").replaceChildren(...d.providers.map(p => {
      const c = el("div", "card"), r = el("div", "row");
      r.append(el("b", null, p.name + (p.free ? " (free tier)" : "")), el("span", "tag " + (p.configured && !p.blocked ? "ok" : "bad"), p.configured ? (p.blocked || "ready") : "no key"));
      c.append(r, el("div", "mut", p.model + " · " + p.requests_today + " requests today" + (p.free ? "" : " · $" + p.cost_today_usd)));
      return c;
    }));
    $("appr").checked = d.budget.paid_approved; $("lim").value = d.budget.daily_usd_limit;
    $("lim").max = d.budget.max_usd_limit;
    $("spent").textContent = "Spent today on paid providers: $" + d.budget.spent_today_usd + " (max limit allowed: $" + d.budget.max_usd_limit + ")";
  }
  $("savebud").onclick = async () => {
    try { await api("/api/budget", { method: "POST", body: JSON.stringify({ approve_paid: $("appr").checked, daily_usd_limit: parseFloat($("lim").value || "0") }) }); toast("Budget saved"); renderAI(); }
    catch (e) { toast(e.message); }
  };

  // ---- voice ----------------------------------------------------------
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  let rec = null;
  $("mic").onclick = () => {
    if (!SR) { toast("Voice input isn't available in this browser. Use the keyboard dictation key instead."); return; }
    if (rec) { rec.stop(); return; }
    rec = new SR(); rec.lang = navigator.language || "en-US"; rec.interimResults = false;
    rec.onresult = e => { const t = e.results[0][0].transcript; $("q").value = t; send(t); $("q").value = ""; };
    rec.onerror = e => toast("Voice error: " + e.error);
    rec.onend = () => { rec = null; $("mic").classList.remove("rec"); };
    $("mic").classList.add("rec"); rec.start();
  };
  function speak(text) {
    if (!$("speak").checked || !text || !("speechSynthesis" in window)) return;
    speechSynthesis.cancel(); speechSynthesis.speak(new SpeechSynthesisUtterance(text.slice(0, 600)));
  }
  $("speak").checked = store.get("scooby_speak") === "1";
  $("speak").onchange = () => store.set("scooby_speak", $("speak").checked ? "1" : "0");
  $("notif").onclick = async () => {
    if (!("Notification" in window)) { toast("Add SCOOBY to your Home Screen first (Share → Add to Home Screen), then try again."); return; }
    toast((await Notification.requestPermission()) === "granted" ? "Notifications on (while the app is open or recent)" : "Notifications not allowed");
  };
  $("logout").onclick = signOut;

  // ---- live connection (WebSocket, with polling fallback) -------------
  function connect() {
    if (!token) return;
    const proto = location.protocol === "https:" ? "wss://" : "ws://";
    ws = new WebSocket(proto + location.host + "/ws");
    ws.onopen = () => ws.send(JSON.stringify({ token }));
    ws.onmessage = ev => {
      const m = JSON.parse(ev.data);
      if (m.type === "ready") { wsReady = true; retry = 1000; setStatus(true); }
      else if (m.type === "task") onTask(m.task);
      else if (m.type === "notice") toast(m.text);
    };
    ws.onclose = () => { wsReady = false; setStatus(false); if (token) { setTimeout(connect, retry); retry = Math.min(retry * 2, 15000); } };
  }
  function setStatus(on) { $("dot").classList.toggle("on", on); $("wsl").textContent = on ? "online" : "reconnecting"; }
  // If the live connection is down, poll so replies still arrive.
  setInterval(async () => {
    if (wsReady || !token || !pending.size) return;
    for (const id of [...pending.keys()]) { try { const t = await api("/api/tasks/" + id); if (t.status === "done" || t.status === "failed") onTask(t); } catch {} }
  }, 3000);

  // ---- nav / boot -----------------------------------------------------
  document.querySelectorAll("nav button").forEach(b => b.onclick = () => {
    document.querySelectorAll("nav button").forEach(x => x.classList.toggle("on", x === b));
    document.querySelectorAll(".view").forEach(v => v.classList.toggle("on", v.id === "v-" + b.dataset.v));
    if (b.dataset.v === "tasks") renderTasks(); if (b.dataset.v === "ai") renderAI();
  });
  async function start() {
    show(true);
    try { await loadMessages(); } catch { return; }
    connect();
  }
  $("tokgo").onclick = async () => {
    token = $("tok").value.trim();
    try { await api("/api/messages"); store.set("scooby_token", token); $("tok").value = ""; start(); }
    catch (e) { $("loginerr").textContent = "That token didn't work."; token = ""; }
  };
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
  token ? start() : show(false);
})();
