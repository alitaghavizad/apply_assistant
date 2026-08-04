"use strict";

const $ = (id) => document.getElementById(id);

const els = {
  app: $("app"),
  subtitle: $("subtitle"),
  transcript: $("transcript"),
  input: $("input"),
  composer: $("composer"),
  send: $("btn-send"),
  stop: $("btn-stop"),
  reload: $("btn-reload"),
  newChat: $("btn-new"),
  docsBtn: $("btn-docs"),
  panelBtn: $("btn-panel"),
  vncReload: $("btn-reload-vnc"),
  cvFile: $("cv-file"),
  writes: $("page-writes"),
  stCv: $("st-cv"),
  stBrowser: $("st-browser"),
  stActivity: $("st-activity"),
  viewer: $("viewer"),
  vnc: $("vnc"),
  docsDialog: $("docs-dialog"),
  docsList: $("docs-list"),
};

let socket = null;
let mode = "answers";
let state = {};
let novncPort = 0;
const blocks = new Map(); // id -> body element

/* ------------------------------------------------------------ markdown */

function escapeHtml(text) {
  return text.replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function inline(text) {
  return escapeHtml(text)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<em>$2</em>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g,
             '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
    .replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g,
             '$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>');
}

// Small, dependency-free markdown subset: headings, lists, quotes, fences, rules.
function renderMarkdown(source) {
  const lines = String(source).split("\n");
  const out = [];
  let listType = null;
  let inFence = false;
  let fence = [];
  let fenceLang = "";
  let paragraph = [];

  const flushParagraph = () => {
    if (paragraph.length) {
      out.push(`<p>${inline(paragraph.join(" "))}</p>`);
      paragraph = [];
    }
  };
  const closeList = () => {
    if (listType) { out.push(`</${listType}>`); listType = null; }
  };
  const openList = (type) => {
    if (listType !== type) { closeList(); out.push(`<${type}>`); listType = type; }
  };

  for (const raw of lines) {
    const line = raw.replace(/\s+$/, "");

    if (/^\s*```/.test(line)) {
      if (inFence) {
        const cls = fenceLang ? ` class="language-${escapeHtml(fenceLang)}"` : "";
        out.push(`<pre><code${cls}>${escapeHtml(fence.join("\n"))}</code></pre>`);
        inFence = false; fence = []; fenceLang = "";
      } else {
        flushParagraph(); closeList();
        inFence = true;
        fenceLang = line.replace(/^\s*```/, "").trim();
      }
      continue;
    }
    if (inFence) { fence.push(raw); continue; }

    if (!line.trim()) { flushParagraph(); closeList(); continue; }

    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      flushParagraph(); closeList();
      const level = Math.min(heading[1].length, 6);
      out.push(`<h${level}>${inline(heading[2])}</h${level}>`);
      continue;
    }

    if (/^\s*([-*_])\s*\1\s*\1[\s-*_]*$/.test(line)) {
      flushParagraph(); closeList();
      out.push("<hr>");
      continue;
    }

    const quote = line.match(/^\s*>\s?(.*)$/);
    if (quote) {
      flushParagraph(); closeList();
      out.push(`<blockquote>${inline(quote[1])}</blockquote>`);
      continue;
    }

    const bullet = line.match(/^\s*[-*+]\s+(.*)$/);
    if (bullet) {
      flushParagraph(); openList("ul");
      out.push(`<li>${inline(bullet[1])}</li>`);
      continue;
    }

    const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    if (numbered) {
      flushParagraph(); openList("ol");
      out.push(`<li>${inline(numbered[1])}</li>`);
      continue;
    }

    paragraph.push(line.trim());
  }

  if (inFence && fence.length) out.push(`<pre><code>${escapeHtml(fence.join("\n"))}</code></pre>`);
  flushParagraph();
  closeList();
  return out.join("\n");
}

/* ---------------------------------------------------------- transcript */

const WHO = { user: "You", assistant: "Apply Assistant" };

function atBottom() {
  const t = els.transcript;
  return t.scrollHeight - t.scrollTop - t.clientHeight < 90;
}

function scrollDown(force) {
  if (force || atBottom()) els.transcript.scrollTop = els.transcript.scrollHeight;
}

function paint(body, kind, text) {
  if (kind === "assistant") {
    body.innerHTML = renderMarkdown(text);
  } else if (kind === "user") {
    body.textContent = text;
  } else if (kind === "tool") {
    body.textContent = "⚙  " + text;
  } else {
    body.textContent = text;
  }
}

function addBlock(block) {
  const stick = atBottom();
  const wrap = document.createElement("div");
  wrap.className = "block " + block.kind;

  if (WHO[block.kind]) {
    const who = document.createElement("div");
    who.className = "who";
    who.textContent = WHO[block.kind];
    wrap.appendChild(who);
  }

  const body = document.createElement("div");
  body.className = "body";
  paint(body, block.kind, block.text || "");
  wrap.appendChild(body);

  els.transcript.appendChild(wrap);
  blocks.set(block.id, { el: body, kind: block.kind, text: block.text || "" });
  scrollDown(stick);
}

function appendToBlock(id, text) {
  const entry = blocks.get(id);
  if (!entry) return;
  const stick = atBottom();
  entry.text += text;
  entry.el.innerHTML = renderMarkdown(entry.text);
  entry.el.classList.add("cursor");
  scrollDown(stick);
}

function clearCursors() {
  document.querySelectorAll(".cursor").forEach((el) => el.classList.remove("cursor"));
}

function renderSnapshot(list) {
  els.transcript.innerHTML = "";
  blocks.clear();
  list.forEach(addBlock);
  if (!list.length) welcome();
  scrollDown(true);
}

function welcome() {
  addBlock({
    id: -1,
    kind: "status",
    text:
      "Your CV stays in my context for the whole session. Pick ① to have me read the " +
      "application form open in the browser and draft answers, or ② to generate a tailored " +
      "CV and cover letter. Everything I write traces back to your real CV — I ask rather " +
      "than invent.",
  });
}

/* -------------------------------------------------------------- socket */

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${proto}://${location.host}/ws`);

  socket.onmessage = (event) => {
    const msg = JSON.parse(event.data);
    if (msg.t === "snapshot") {
      renderSnapshot(msg.blocks);
      applyState(msg.state);
    } else if (msg.t === "block") {
      clearCursors();
      addBlock(msg.block);
    } else if (msg.t === "append") {
      appendToBlock(msg.id, msg.text);
    } else if (msg.t === "state") {
      applyState(msg.state);
    }
  };

  socket.onclose = () => {
    els.stActivity.textContent = "disconnected — retrying…";
    setTimeout(connect, 1500);
  };
  socket.onerror = () => socket.close();
}

function send(payload) {
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(payload));
}

/* --------------------------------------------------------------- state */

function applyState(next) {
  state = next || {};
  mode = state.mode || mode;

  document.querySelectorAll(".mode").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mode === mode);
  });

  els.stCv.textContent = state.cv_name ? `CV: ${state.cv_name}` : "CV: not loaded";
  els.stBrowser.textContent = state.browser_status || "Chrome: —";
  els.stActivity.textContent = state.busy ? "working…" : (state.ready ? "idle" : "starting…");
  els.send.disabled = !!state.busy;
  els.stop.disabled = !state.busy;
  els.writes.checked = !!state.page_writes;

  if (state.ready) {
    els.subtitle.textContent =
      `${state.model} · ${state.tool_count} tools · ${state.browser_status || ""}`;
  }
  if (!state.busy) clearCursors();
}

/* ------------------------------------------------------------- actions */

function submitInput() {
  const text = els.input.value.trim();
  if (!text || state.busy) return;
  send({ t: "message", text, mode });
  els.input.value = "";
  els.input.style.height = "";
}

els.composer.addEventListener("submit", (event) => {
  event.preventDefault();
  submitInput();
});

els.input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    submitInput();
  }
});

els.input.addEventListener("input", () => {
  els.input.style.height = "auto";
  els.input.style.height = Math.min(els.input.scrollHeight, 180) + "px";
});

document.querySelectorAll(".mode").forEach((btn) => {
  btn.addEventListener("click", () => {
    mode = btn.dataset.mode;
    document.querySelectorAll(".mode").forEach((b) => b.classList.toggle("active", b === btn));
    if (state.busy) { send({ t: "mode", mode }); return; }
    send({ t: "kickoff", mode });
  });
});

els.stop.addEventListener("click", () => send({ t: "cancel" }));
els.reload.addEventListener("click", () => send({ t: "reload_cv" }));
els.newChat.addEventListener("click", () => send({ t: "new_chat" }));
els.writes.addEventListener("change", () => send({ t: "page_writes", value: els.writes.checked }));

els.cvFile.addEventListener("change", async () => {
  const file = els.cvFile.files[0];
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  els.stActivity.textContent = "uploading CV…";
  try {
    const response = await fetch("/api/cv", { method: "POST", body: form });
    const payload = await response.json();
    if (!response.ok) {
      addBlock({ id: Date.now(), kind: "error", text: payload.error || "Upload failed." });
    }
  } catch (error) {
    addBlock({ id: Date.now(), kind: "error", text: "Upload failed: " + error });
  }
  els.cvFile.value = "";
});

els.docsBtn.addEventListener("click", async () => {
  els.docsList.innerHTML = '<li class="dim">Loading…</li>';
  els.docsDialog.showModal();
  try {
    const items = await (await fetch("/api/documents")).json();
    if (!items.length) {
      els.docsList.innerHTML = '<li class="dim">Nothing generated yet.</li>';
      return;
    }
    els.docsList.innerHTML = items
      .map((item) => {
        const when = new Date(item.mtime * 1000).toLocaleString();
        const kb = (item.size / 1024).toFixed(1);
        return `<li><a href="/api/documents/${encodeURIComponent(item.name)}" download>` +
               `${escapeHtml(item.name)}</a><span class="meta">${kb} KB · ${when}</span></li>`;
      })
      .join("");
  } catch (error) {
    els.docsList.innerHTML = `<li class="dim">Could not load: ${escapeHtml(String(error))}</li>`;
  }
});

/* -------------------------------------------------------- browser pane */

function vncUrl() {
  const params = "autoconnect=1&resize=remote&reconnect=1&show_dot=1";
  return `${location.protocol}//${location.hostname}:${novncPort}/vnc.html?${params}`;
}

els.vncReload.addEventListener("click", () => {
  if (novncPort) els.vnc.src = vncUrl();
});

els.panelBtn.addEventListener("click", () => {
  const hidden = els.app.classList.toggle("solo");
  els.panelBtn.textContent = hidden ? "Show browser" : "Hide browser";
});

/* --------------------------------------------------------------- start */

(async function start() {
  try {
    const config = await (await fetch("/api/config")).json();
    novncPort = config.novnc_port || 0;
    if (config.accept) els.cvFile.accept = config.accept.join(",");
    applyState(config.state);
  } catch (_) { /* the socket will fill things in */ }

  if (novncPort) {
    els.vnc.src = vncUrl();
  } else {
    els.viewer.classList.add("empty");
    els.app.classList.add("solo");
    els.panelBtn.style.display = "none";
  }

  connect();
})();
