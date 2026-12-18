(() => {
  "use strict";

  const $ = id => document.getElementById(id);

  const store = {
    get(k) {
      try { return localStorage.getItem(k); }
      catch { return null; }
    },
    set(k, v) {
      try { localStorage.setItem(k, v); }
      catch {}
    },
    del(k) {
      try { localStorage.removeItem(k); }
      catch {}
    }
  };

  let token = store.get("scooby_token") || "";
  let ws = null;
  let wsReady = false;
  let retry = 1000;
  let reconnectTimer = null;
  let rec = null;
  let speaking = false;
  let manuallyClosed = false;

  const pending = new Map();

  const $core = document.querySelector(".ast-core");
  const $status = document.querySelector(".ast-status");
  const $sub = document.querySelector(".ast-sub");

  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };

  // --------------------------------------------------
  // AI CORE STATES
  // --------------------------------------------------

  function setCore(state) {
    if ($core) {
      $core.dataset.state = state;
      $core.classList.remove(
        "idle", "listening", "thinking", "speaking"
      );
      $core.classList.add(state);
    }

    const labels = {
      idle: ["SYSTEM ONLINE", "YOUR PERSONAL AI ASSISTANT"],
      listening: ["LISTENING", "SCOOBY IS HEARING YOU"],
      thinking: ["PROCESSING", "ANALYSING YOUR REQUEST"],
      speaking: ["RESPONDING", "SCOOBY IS SPEAKING"],
      offline: ["SYSTEM OFFLINE", "WAITING FOR CONNECTION"]
    };

    const label = labels[state] || labels.idle;

    if ($status) $status.textContent = label[0];
    if ($sub) $sub.textContent = label[1];
  }

  // --------------------------------------------------
  // API CONNECTION
  // --------------------------------------------------

  async function api(path, opts = {}) {
    const headers = {
      ...(opts.headers || {}),
      Authorization: "Bearer " + token
    };

    if (opts.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }

    const response = await fetch(path, {
      ...opts,
      headers
    });

    if (response.status === 401) {
      signOut();
      throw new Error("Unauthorized");
    }

    const data = await response.json().catch(() => ({}));

    if (!response.ok) {
      throw new Error(data.error || "HTTP " + response.status);
    }

    return data;
  }

  // --------------------------------------------------
  // NOTIFICATIONS
  // --------------------------------------------------

  function toast(message) {
    const t = $("toast");

    if (t) {
      t.textContent = message;
      t.style.display = "block";

      clearTimeout(toast.timer);
      toast.timer = setTimeout(() => {
        t.style.display = "none";
      }, 5000);
    }

    if (
      document.hidden &&
      "Notification" in window &&
      Notification.permission === "granted"
    ) {
      new Notification("SCOOBY ASTRA", {
        body: message
      });
    }
  }

  // --------------------------------------------------
  // LOGIN AND LOGOUT
  // --------------------------------------------------

  function show(logged) {
    $("login").hidden = logged;
    $("app").hidden = !logged;
  }

  function signOut() {
    manuallyClosed = true;
    token = "";

    store.del("scooby_token");

    clearTimeout(reconnectTimer);

    if (ws) {
      ws.onclose = null;
      ws.close();
      ws = null;
    }

    wsReady = false;
    setCore("offline");
    show(false);
  }

  // --------------------------------------------------
  // CHAT
  // --------------------------------------------------

  function bubble(role, text, meta) {
    const b = el("div", "msg " + role, text);

    if (meta) {
      b.appendChild(el("small", null, meta));
    }

    $("msgs").appendChild(b);
    b.scrollIntoView({ block: "end" });

    return b;
  }

  async function loadMessages() {
    const data = await api("/api/messages");

    $("msgs").replaceChildren();

    (data.messages || []).forEach(m => {
      bubble(
        m.role,
        m.content,
        m.provider ? "via " + m.provider : ""
      );
    });

    pending.forEach(b => {
      $("msgs").appendChild(b);
    });
  }

  async function send(text) {
    text = text.trim();

    if (!text || !token) return;

    bubble("user", text);

    const wait = bubble(
      "assistant pending",
      "Scooby is thinking..."
    );

    setCore("thinking");

    try {
      const result = await api("/api/chat", {
        method: "POST",
        body: JSON.stringify({ text })
      });

      pending.set(result.task_id, wait);

    } catch (error) {
      wait.textContent = "Could not send: " + error.message;
      wait.classList.remove("pending");
      setCore("idle");
    }
  }

  // --------------------------------------------------
  // TASK RESULTS
  // --------------------------------------------------

  function onTask(task) {
    renderTasks();

    const b = pending.get(task.id);

    if (!b) return;

    if (task.status === "done") {
      pending.delete(task.id);

      loadMessages()
        .then(() => speak(task.result))
        .catch(() => setCore("idle"));

    } else if (task.status === "failed") {
      pending.delete(task.id);

      b.classList.remove("pending");
      b.textContent = "⚠ " + (task.error || "Task failed");

      setCore("idle");
    }
  }

  $("f").addEventListener("submit", event => {
    event.preventDefault();

    const q = $("q");
    const value = q.value;

    q.value = "";
    send(value);
  });

  // --------------------------------------------------
  // TASK LIST
  // --------------------------------------------------

  async function renderTasks() {
    if (!$("v-tasks").classList.contains("on")) return;

    try {
      const data = await api("/api/tasks");

      $("tasklist").replaceChildren(
        ...(data.tasks || []).map(task => {
          const card = el("div", "card");
          const row = el("div", "row");

          row.append(
            el("b", null, (task.prompt || "").slice(0, 60)),
            el(
              "span",
              "tag " +
                (task.status === "done"
                  ? "ok"
                  : task.status === "failed"
                  ? "bad"
                  : ""),
              task.status
            )
          );

          card.append(
            row,
            el(
              "div",
              "mut",
              new Date(task.ts * 1000).toLocaleString()
            )
          );

          return card;
        })
      );

    } catch (error) {
      toast("Task loading failed");
    }
  }

  // --------------------------------------------------
  // AI PROVIDERS AND BUDGET
  // --------------------------------------------------

  async function renderAI() {
    try {
      const data = await api("/api/providers");

      $("provs").replaceChildren(
        ...data.providers.map(provider => {
          const card = el("div", "card");
          const row = el("div", "row");

          row.append(
            el(
              "b",
              null,
              provider.name +
                (provider.free ? " (free tier)" : "")
            ),
            el(
              "span",
              "tag " +
                (provider.configured && !provider.blocked
                  ? "ok"
                  : "bad"),
              provider.configured
                ? provider.blocked || "ready"
                : "no key"
            )
          );

          card.append(
            row,
            el(
              "div",
              "mut",
              provider.model +
                " · " +
                provider.requests_today +
                " requests today"
            )
          );

          return card;
        })
      );

      $("appr").checked = data.budget.paid_approved;
      $("lim").value = data.budget.daily_usd_limit;
      $("lim").max = data.budget.max_usd_limit;

      $("spent").textContent =
        "Spent today: $" +
        data.budget.spent_today_usd +
        " | Maximum: $" +
        data.budget.max_usd_limit;

    } catch (error) {
      toast("Could not load AI settings");
    }
  }

  $("savebud").onclick = async () => {
    try {
      await api("/api/budget", {
        method: "POST",
        body: JSON.stringify({
          approve_paid: $("appr").checked,
          daily_usd_limit: parseFloat($("lim").value || "0")
        })
      });

      toast("Budget settings saved");
      renderAI();

    } catch (error) {
      toast(error.message);
    }
  };

  // --------------------------------------------------
  // VOICE RECOGNITION
  // --------------------------------------------------

  const SR =
    window.SpeechRecognition ||
    window.webkitSpeechRecognition;

  $("mic").onclick = () => {
    if (!SR) {
      toast("Voice recognition is unavailable in this browser.");
      return;
    }

    if (rec) {
      rec.stop();
      return;
    }

    rec = new SR();

    rec.lang = navigator.language || "en-US";
    rec.interimResults = false;
    rec.continuous = false;

    rec.onstart = () => {
      setCore("listening");
      $("mic").classList.add("rec");
    };

    rec.onresult = event => {
      const text =
        event.results[0][0].transcript;

      $("q").value = text;
      $("q").value = "";

      send(text);
    };

    rec.onerror = event => {
      toast("Voice error: " + event.error);
    };

    rec.onend = () => {
      rec = null;
      $("mic").classList.remove("rec");

      if (!speaking) setCore("idle");
    };

    try {
      rec.start();
    } catch {
      rec = null;
      toast("Could not start microphone");
      setCore("idle");
    }
  };

  // --------------------------------------------------
  // SPOKEN RESPONSES
  // --------------------------------------------------

  function speak(text) {
    if (
      !$("speak").checked ||
      !text ||
      !("speechSynthesis" in window)
    ) {
      setCore("idle");
      return;
    }

    speechSynthesis.cancel();

    const utterance = new SpeechSynthesisUtterance(
      String(text).slice(0, 600)
    );

    utterance.lang = navigator.language || "en-US";
    utterance.rate = 1;
    utterance.pitch = 1;

    utterance.onstart = () => {
      speaking = true;
      setCore("speaking");
    };

    utterance.onend = () => {
      speaking = false;
      setCore("idle");
    };

    utterance.onerror = () => {
      speaking = false;
      setCore("idle");
    };

    speechSynthesis.speak(utterance);
  }

  $("speak").checked =
    store.get("scooby_speak") === "1";

  $("speak").onchange = () => {
    store.set(
      "scooby_speak",
      $("speak").checked ? "1" : "0"
    );
  };

  // --------------------------------------------------
  // NOTIFICATION SETTINGS
  // --------------------------------------------------

  $("notif").onclick = async () => {
    if (!("Notification" in window)) {
      toast("Notifications are not supported here.");
      return;
    }

    const permission =
      await Notification.requestPermission();

    toast(
      permission === "granted"
        ? "Notifications enabled"
        : "Notifications not allowed"
    );
  };

  $("logout").onclick = signOut;

  // --------------------------------------------------
  // WEBSOCKET CONNECTION
  // --------------------------------------------------

  function setStatus(online) {
    $("dot").classList.toggle("on", online);

    $("wsl").textContent =
      online ? "online" : "reconnecting";

    if (!online) setCore("offline");
    else setCore("idle");
  }

  function connect() {
    if (!token || manuallyClosed) return;

    if (
      ws &&
      (ws.readyState === WebSocket.OPEN ||
       ws.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }

    const protocol =
      location.protocol === "https:" ? "wss://" : "ws://";

    ws = new WebSocket(
      protocol + location.host + "/ws"
    );

    ws.onopen = () => {
      ws.send(JSON.stringify({ token }));
    };

    ws.onmessage = event => {
      let message;

      try {
        message = JSON.parse(event.data);
      } catch {
        return;
      }

      if (message.type === "ready") {
        wsReady = true;
        retry = 1000;
        setStatus(true);
      }

      if (message.type === "task") {
        onTask(message.task);
      }

      if (message.type === "notice") {
        toast(message.text);
      }
    };

    ws.onerror = () => {
      wsReady = false;
      setStatus(false);
    };

    ws.onclose = () => {
      wsReady = false;
      setStatus(false);
      ws = null;

      if (!token || manuallyClosed) return;

      clearTimeout(reconnectTimer);

      reconnectTimer = setTimeout(() => {
        connect();
      }, retry);

      retry = Math.min(retry * 2, 15000);
    };
  }

  // --------------------------------------------------
  // POLLING BACKUP
  // --------------------------------------------------

  setInterval(async () => {
    if (wsReady || !token || !pending.size) return;

    for (const id of [...pending.keys()]) {
      try {
        const task = await api("/api/tasks/" + id);

        if (
          task.status === "done" ||
          task.status === "failed"
        ) {
          onTask(task);
        }
      } catch {}
    }
  }, 3000);

  // --------------------------------------------------
  // NAVIGATION
  // --------------------------------------------------

  document.querySelectorAll("nav button").forEach(button => {
    button.onclick = () => {
      document.querySelectorAll("nav button")
        .forEach(item => {
          item.classList.toggle("on", item === button);
        });

      document.querySelectorAll(".view")
        .forEach(view => {
          view.classList.toggle(
            "on",
            view.id === "v-" + button.dataset.v
          );
        });

      if (button.dataset.v === "tasks") {
        renderTasks();
      }

      if (button.dataset.v === "ai") {
        renderAI();
      }
    };
  });

  // --------------------------------------------------
  // APPLICATION STARTUP
  // --------------------------------------------------

  async function start() {
    manuallyClosed = false;
    show(true);

    setCore("thinking");

    try {
      await loadMessages();
      connect();
    } catch (error) {
      setCore("offline");
      toast("Connection failed: " + error.message);
    }
  }

  $("tokgo").onclick = async () => {
    token = $("tok").value.trim();

    if (!token) {
      $("loginerr").textContent =
        "Please enter your access token.";
      return;
    }

    try {
      await api("/api/messages");

      store.set("scooby_token", token);
      $("tok").value = "";
      $("loginerr").textContent = "";

      start();

    } catch {
      $("loginerr").textContent =
        "That token didn't work.";
      token = "";
    }
  };

  // --------------------------------------------------
  // SERVICE WORKER
  // --------------------------------------------------

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker
      .register("/sw.js")
      .catch(() => {});
  }

  // --------------------------------------------------
  // BOOT
  // --------------------------------------------------

  if (token) {
    start();
  } else {
    show(false);
  }

  setCore("idle");

})();
