"use strict";
const $ = (s, r = document) => r.querySelector(s);
const csrf = $('meta[name="csrf"]').content;
const post = (url, body, type = "application/x-www-form-urlencoded", signal) =>
  fetch(url, { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": type }, body: body || "", signal });

document.addEventListener("htmx:configRequest", (e) => { e.detail.headers["X-CSRF-Token"] = csrf; });
document.addEventListener("htmx:responseError", (e) => flash(e.detail.xhr.responseText || "That did not work."));
document.addEventListener("htmx:sendError", () => flash("Hearth is not running. In a terminal, run: ask dashboard"));

// Short messages
let flashTimer;
function flash(text) {
  const f = $("#flash");
  f.textContent = text;
  f.hidden = false;
  clearTimeout(flashTimer);
  flashTimer = setTimeout(() => { f.hidden = true; }, 6000);
}
document.addEventListener("flash", (e) => flash(e.detail.value));

// Theme
const themes = ["auto", "light", "dark"];
const themeNow = () => document.documentElement.dataset.theme || "auto";
$("#theme-name").textContent = themeNow();
$("#theme").onclick = () => {
  const next = themes[(themes.indexOf(themeNow()) + 1) % 3];
  if (next === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = next;
  try { localStorage.setItem("theme", next); } catch {}
  $("#theme-name").textContent = next;
};

// Counts in the menu
const live = new EventSource("/events");
let before = null;
live.addEventListener("live", (e) => {
  const now = JSON.parse(e.data);
  for (const b of document.querySelectorAll("[data-live]")) {
    b.textContent = now[b.dataset.live];
    b.hidden = !now[b.dataset.live];
  }
  const page = $("#main").dataset.page;
  const moved = before && Object.keys(now).some((k) => (page === "approvals" ? k === "approvals" : true) && now[k] !== before[k]);
  // Never swap a form or an open panel from under the reader
  if (moved && (page === "jobs" || page === "approvals") && !$("#main details[open]"))
    htmx.ajax("GET", location.pathname + location.search, { target: "#main", select: "#main", swap: "outerHTML" });
  before = now;
});

// Chart tooltips
document.addEventListener("pointermove", (e) => {
  const mark = e.target.closest?.("[data-tip]");
  let tip = $("#tip");
  if (!mark) { tip?.remove(); return; }
  if (!tip) { tip = document.createElement("div"); tip.id = "tip"; document.body.append(tip); }
  tip.textContent = mark.dataset.tip;
  tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + "px";
  tip.style.top = Math.min(e.clientY + 14, innerHeight - tip.offsetHeight - 8) + "px";
});

// Reply drafts: the link always carries the text as edited
document.addEventListener("input", (e) => {
  if (!e.target.matches(".draft-text")) return;
  const a = $(".open-draft", e.target.closest(".draft"));
  a.href = a.href.replace(/&body=.*$/, "&body=" + encodeURIComponent(e.target.value));
});
document.addEventListener("click", async (e) => {
  if (!e.target.matches("[data-copy]")) return;
  const text = e.target.dataset.copy;
  await navigator.clipboard.writeText(text || $(".draft-text", e.target.closest(".draft")).value);
  flash(text ? "Copied. Paste it in the Terminal app." : "Copied");
});

// Find or do
const palette = $("#palette"), words = $("#palette-text"), choices = $("#palette-list");
let at = 0;
function offers() {
  const text = words.value.trim(), low = text.toLowerCase();
  const pages = [...document.querySelectorAll("nav a[data-key]")].map((a) => ({ name: a.lastChild.nodeType === 3 ? a.lastChild.data.trim() : a.childNodes[1].data.trim(), go: () => { location.href = a.href; } }));
  const hits = pages.filter((p) => p.name.toLowerCase().includes(low));
  if (!text) return hits;
  return [...hits,
    { name: `Ask: ${text}`, go: () => { sessionStorage.setItem("ask", text); location.href = "/"; } },
    { name: `Search: ${text}`, go: () => { location.href = "/search?q=" + encodeURIComponent(text); } },
    { name: `Remind me: ${text}`, go: async () => {
      const r = await post("/today/remind", new URLSearchParams({ text }));
      flash(JSON.parse(r.headers.get("HX-Trigger") || "{}").flash || "That did not work.");
      if ($("#main").dataset.page === "today") setTimeout(() => location.reload(), 900);
    } }];
}
function showOffers() {
  const all = offers();
  at = Math.max(0, Math.min(at, all.length - 1));
  choices.replaceChildren(...all.map((x, i) => {
    const li = document.createElement("li");
    li.id = "offer-" + i; li.role = "option"; li.textContent = x.name;
    li.setAttribute("aria-selected", String(i === at));
    li.onclick = () => { palette.close(); x.go(); };
    return li;
  }));
  words.setAttribute("aria-activedescendant", "offer-" + at);
  choices.children[at]?.scrollIntoView({ block: "nearest" });
}
function openPalette() { words.value = ""; at = 0; showOffers(); palette.showModal(); words.focus(); }
$("#find").onclick = openPalette;
words.oninput = () => { at = 0; showOffers(); };
words.onkeydown = (e) => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); at += e.key === "ArrowDown" ? 1 : -1; showOffers(); }
  else if (e.key === "Enter") { e.preventDefault(); choices.children[at]?.click(); }
};
palette.onclick = (e) => { if (e.target === palette) palette.close(); };

// From a search to a question about it
document.addEventListener("click", (e) => {
  if (e.target.id !== "ask-all") return;
  sessionStorage.setItem("ask", $("#prompt").value); sessionStorage.setItem("from", "@all"); location.href = "/";
});
document.addEventListener("htmx:afterSwap", () => { const b = $("#ask-all"); if (b) b.hidden = !$("#found .hit-row"); });

// Shortcuts
let g = 0;
$("#keys").onclick = () => $("#help").showModal();
document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); if (palette.open) palette.close(); else openPalette(); return; }
  if (palette.open) return;
  const typing = e.target.matches("input, textarea, select");
  if (e.key === "Escape") {
    if (chat?.stop) chat.stop.abort();
    else if (document.body.classList.contains("quick") && $("#drawer")?.hidden && !document.querySelector("dialog[open]"))
      return window.webkit?.messageHandlers?.hearth?.postMessage("hide");
    else if ($("#drawer")) $("#drawer").hidden = true;
    if (typing) e.target.blur();
    return;
  }
  if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "?") $("#help").showModal();
  else if (e.key === "/") { e.preventDefault(); $("#prompt")?.focus(); }
  else if (e.key === "g") g = Date.now();
  else if (Date.now() - g < 1200) { const a = $(`nav a[data-key="${CSS.escape(e.key)}"]`); if (a) location.href = a.href; }
});

// Chat
const box = $("#chat");
const chat = box && { id: box.dataset.chat, files: [], stop: null, locked: box.dataset.locked === "true" };
if (chat) {
  const log = $("#log"), form = $("#ask"), prompt = $("#prompt"), tier = $("#tier");
  const NOTES = {
    private: "Private: answered on this Mac only.",
    internal: "Internal: this Mac, or a cloud model with a checked no train policy.",
    public: "Public: may go to a free cloud model, and its vendor may keep what you send.",
  };
  // Private questions use earlier chats as in Settings. For any other tier a person has to say so each time.
  const memory = $("#memory");
  const showMemory = () => { memory.checked = tier.value === "private" && memory.dataset.on === "true"; };
  const showTier = () => {
    const pick = $("#model").selectedOptions[0]?.dataset || {};
    let note = NOTES[tier.value] + (chat.locked ? " Fixed for this conversation." : "");
    if (pick.kind && pick.kind !== "mac" && tier.value === "private")
      note = "This model is not on this Mac, so it cannot see private questions. " + (chat.locked ? "Start a new chat with the public tier to use it." : "Choose the public tier to use it.");
    else if (pick.note) note = "Goes to the model's vendor. " + pick.note;
    if (form.elements.folder.value === "@web")
      note = tier.value === "public" ? note + " The words of this question also go to Wikipedia."
        : "Only a public question can use Wikipedia. " + (chat.locked ? "Start a new chat for it." : "Choose the public tier for it.");
    $("#tier-note").textContent = note;
    tier.disabled = chat.locked;
  };
  showTier(); showMemory();
  // Loading a model on this Mac takes seconds, so it starts with the first letter. Only the tier and model are sent.
  let warmed = "", warmedAt = 0;
  const warm = () => {
    const f = new URLSearchParams({ tier: tier.value, model: $("#model").value }), what = f.toString();
    if (!prompt.value || (what === warmed && Date.now() - warmedAt < 300000)) return;
    warmed = what; warmedAt = Date.now();
    post("/chat/warm", what).catch(() => {});
  };
  prompt.addEventListener("input", warm);
  $("#model").onchange = () => { showTier(); warm(); };
  tier.onchange = () => { showTier(); showMemory(); warm(); };
  form.elements.folder.addEventListener("change", (e) => {
    if (e.target.value === "@web" && !chat.locked) { tier.value = "public"; showMemory(); }
    showTier(); warm();
  });
  $("#project")?.addEventListener("change", (e) => {
    const t = e.target.selectedOptions[0].dataset.tier;
    if (t && !chat.locked) { tier.value = t; showTier(); showMemory(); }
  });
  log.scrollTop = log.scrollHeight;
  if (sessionStorage.getItem("from")) { form.elements.folder.value = sessionStorage.getItem("from"); sessionStorage.removeItem("from"); }
  if (sessionStorage.getItem("ask")) { prompt.value = sessionStorage.getItem("ask"); sessionStorage.removeItem("ask"); }

  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text) n.textContent = text; return n; };
  const showFiles = () => {
    const f = $("#files");
    f.replaceChildren(...chat.files.map((x, i) => {
      const b = el("button", "quiet", `${x.name} ✕`);
      b.type = "button"; b.title = "Remove";
      b.onclick = () => { chat.files.splice(i, 1); showFiles(); };
      return b;
    }));
    f.hidden = !chat.files.length;
  };
  const attach = async (list) => {
    for (const f of list) {
      if (/\.(pdf|png|jpe?g|hei[cf]|tiff?|webp|bmp|gif)$/i.test(f.name)) {
        if (f.size > 25_000_000) { flash(`${f.name} is larger than 25 MB`); continue; }
        flash(`Reading ${f.name} on this Mac…`);
        const r = await fetch("/chat/read", { method: "POST", headers: { "X-CSRF-Token": csrf, "X-File-Name": encodeURIComponent(f.name) }, body: f }).catch(() => null);
        if (!r?.ok) { flash(r ? (await r.json().catch(() => ({}))).detail || "It could not be read." : "Hearth is not running."); continue; }
        const got = await r.json();
        flash(got.text.trim() ? `Read ${got.text.length.toLocaleString()} characters from ${got.name}` : `No text was found in ${got.name}`);
        if (got.text.trim()) chat.files.push(got);
        continue;
      }
      if (f.size > 1_000_000) { flash(`${f.name} is larger than 1 MB`); continue; }
      const text = await f.text();
      if (text.includes("\0")) { flash(`${f.name} is not a text file`); continue; }
      chat.files.push({ name: f.name, text });
    }
    showFiles();
  };
  $("#attach").onchange = (e) => { attach(e.target.files); e.target.value = ""; };
  form.onpaste = (e) => {  // a screenshot from the clipboard
    if (!e.clipboardData.files.length || e.clipboardData.getData("text/plain")) return;  // text wins
    e.preventDefault(); attach(e.clipboardData.files);
  };
  form.ondragover = (e) => e.preventDefault();
  form.ondrop = (e) => { e.preventDefault(); attach(e.dataTransfer.files); };

  // Read server sent events from a POST
  async function* events(res) {
    const read = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let buf = "";
    for (;;) {
      const { done, value } = await read.read();
      if (done) return;
      buf += value;
      let cut;
      while ((cut = buf.indexOf("\n\n")) >= 0) {
        const m = /^event: (\w+)\ndata: (.*)$/s.exec(buf.slice(0, cut));
        buf = buf.slice(cut + 2);
        if (m) yield [m[1], JSON.parse(m[2])];
      }
    }
  }

  async function answer(body, article) {
    if (chat.stop) return false;
    const out = el("div", "body streaming", "…");
    article.replaceChildren(out);
    article.setAttribute("aria-busy", "true");
    chat.stop = new AbortController();
    $("#send").hidden = true; $("#stop").hidden = false;
    let text = "", sources = [], links = [], ok = false;
    const say = (t) => { const p = el("p", "error", t); if (text) article.append(p); else article.replaceChildren(p); };
    try {
      const res = await post("/chat/send", JSON.stringify(body), "application/json", chat.stop.signal);
      if (!res.ok) throw new Error(await res.text());
      for await (const [kind, data] of events(res)) {
        const low = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
        if (kind === "start") { sources = data.sources; links = data.links; }
        else if (kind === "say" && !text) out.textContent = data + "…";
        else if (kind === "chunk") { text += data; out.textContent = text; }
        else if (kind === "error") say(data);
        else if (kind === "done") {
          ok = true;
          out.classList.remove("streaming");
          out.innerHTML = data.html; // made by the server from escaped text, without links, images or HTML
          if (sources.length || links.length) {
            const p = el("p", "sources", "Sources: " + sources.join(", "));
            links.forEach((x, i) => {
              if (i || sources.length) p.append(", ");
              const a = el("a", "", x.name);
              if (/^https:\/\/[a-z-]+\.wikipedia\.org\/wiki\//.test(x.url)) { a.href = x.url; a.target = "_blank"; a.rel = "noopener noreferrer"; }
              p.append(a);
            });
            article.append(p);
          }
          if (data.id) {
            const t = $("#tools").content.cloneNode(true);
            $(".tools", t).dataset.id = data.id;
            $(".by", t).textContent = data.model.split("/").slice(1).join("/");
            article.append(t);
          }
          if (data.memory) { const d = el("div"); d.innerHTML = data.memory; article.append(...d.childNodes); } // escaped by the server
        }
        if (low) log.scrollTop = log.scrollHeight;
      }
      if (!ok && !$(".error", article)) say("The answer was cut off.");
    } catch (e) {
      say(e.name === "AbortError" ? "Stopped." : e instanceof TypeError ? "Hearth is not running. In a terminal, run: ask dashboard" : e.message);
    }
    article.removeAttribute("aria-busy");
    chat.stop = null;
    $("#send").hidden = false; $("#stop").hidden = true;
    return ok;
  }

  form.onsubmit = async (e) => {
    e.preventDefault();
    const text = prompt.value.trim();
    if (!text || chat.stop) return;
    $("#empty")?.remove();
    const f = new FormData(form), files = chat.files;
    const you = el("article", "you"), reply = el("article", "reply");
    you.append(el("p", "", text));
    if (files.length) you.append(el("p", "dim", "with " + files.map((x) => x.name).join(", ")));
    log.append(you, reply);
    log.scrollTop = log.scrollHeight;
    prompt.value = ""; chat.files = []; showFiles();
    const body = { chat: chat.id, prompt: text, tier: tier.value, model: f.get("model") || null, think: f.has("think"), long: f.has("long"), memory: memory.disabled ? false : memory.checked,
      files, folder: f.get("folder") || "", project: f.get("project") || "" };
    if (await answer(body, reply)) {
      if (!chat.locked) { chat.locked = true; showTier(); history.replaceState(null, "", location.pathname + "?c=" + chat.id); }
    } else { prompt.value = prompt.value || text; if (files.length) { chat.files = files; showFiles(); } }
    prompt.focus();
  };
  if ($("#forget")) $("#forget").onclick = async () => {
    if (!window.confirm("Delete this whole conversation from this Mac? This cannot be undone. Backups keep a copy for about a week.")) return;
    const r = await post(`/chat/${chat.id}/delete`);
    if (r.ok) location.href = quick ? "/quick" : "/"; else flash("That did not work.");
  };
  const quick = document.body.classList.contains("quick"); // the window of the shortcut, where Return sends
  prompt.onkeydown = (e) => {
    if (e.key !== "Enter" || e.isComposing || !(e.metaKey || e.ctrlKey || (quick && !e.shiftKey))) return;
    e.preventDefault(); form.requestSubmit();
  };
  if (quick) prompt.placeholder = "Ask Hearth. Return sends, Shift Return starts a new line, Esc closes";
  $("#stop").onclick = () => chat.stop?.abort();

  box.onclick = async (e) => {
    const b = e.target.closest("[data-do]");
    if (!b) return;
    const what = b.dataset.do, drawer = $("#drawer");
    if (what === "close") { drawer.hidden = true; return; }
    const article = b.closest(".reply"), tools = $(".tools", article), id = tools.dataset.id, note = b.closest("li[data-ref]");
    if (["pin", "unpin", "replaced"].includes(what)) {
      const r = await post("/memory/" + what, new URLSearchParams({ ref: note?.dataset.ref || "answer:" + id, new: b.dataset.new || "" }));
      flash(r.ok ? await r.text() : (await r.json().catch(() => ({}))).detail || "That did not work.");
      if (r.ok && what === "replaced") b.remove();
      else if (r.ok) { b.dataset.do = what === "pin" ? "unpin" : "pin"; b.textContent = what === "pin" ? "Unpin" : "Pin"; }
      return;
    }
    if (what === "why") {
      const r = await fetch("/why/" + id);
      if (!r.ok) return flash(await r.text());
      drawer.innerHTML = await r.text(); // our own page, escaped by the server
      drawer.hidden = false;
    } else if (what === "copy") {
      await navigator.clipboard.writeText($(".body", article).innerText);
      flash("Copied");
    } else if (what === "up" || what === "down" || what === "flag") {
      const reason = what === "flag" ? window.prompt("What was wrong with it?") : "";
      if (what === "flag" && !reason) return;
      const r = await post(`/rate/${id}/${what}`, new URLSearchParams({ reason }));
      flash(await r.text());
      if (r.ok) for (const x of ["up", "down"]) $(`[data-do=${x}]`, tools).setAttribute("aria-pressed", String(x === what || (x === "down" && what === "flag")));
    } else if (what === "check") {
      if (chat.stop) return;
      const pick = $("#model").selectedOptions[0], other = pick.value && pick.value.split("/").slice(1).join("/") !== $(".by", tools).textContent;
      if (other && pick.dataset.kind === "paid" && !window.confirm(`Ask ${pick.textContent} to check? It is charged to your account.`)) return;
      $(".checked", article)?.remove();
      const box = el("div", "checked", "Looking for a second model…");
      box.setAttribute("aria-live", "polite");
      article.append(box);
      box.scrollIntoView({ block: "nearest" });
      chat.stop = new AbortController();
      $("#send").hidden = true; $("#stop").hidden = false;
      let ok = false;
      try {
        const r = await post("/check/" + id, new URLSearchParams({ model: other ? pick.value : "" }), undefined, chat.stop.signal);
        if (!r.ok) throw new Error(await r.text());
        for await (const [kind, data] of events(r)) {
          if (kind === "say") box.textContent = data + "…";
          else if (kind === "error") throw new Error(data);
          else if (kind === "done") {
            ok = true;
            box.dataset.verdict = data.verdict;
            const why = el("div");
            why.innerHTML = data.html; // made by the server from escaped text, without links, images or HTML
            box.replaceChildren(el("strong", "", data.title), why, el("p", "dim", "A second opinion, not a proof. Both can be wrong."));
          }
        }
        if (!ok) throw new Error("The check was cut off.");
      } catch (e) {
        box.textContent = e.name === "AbortError" ? "Stopped." : e instanceof TypeError ? "Hearth is not running. In a terminal, run: ask dashboard" : e.message;
      }
      chat.stop = null;
      $("#send").hidden = false; $("#stop").hidden = true;
      box.scrollIntoView({ block: "nearest" });
    } else if (what === "redo" || what === "compare" || what === "leave-out") {
      if (chat.stop) return;
      let you = article.previousElementSibling;
      if (article.parentElement.classList.contains("pair")) you = article.parentElement.previousElementSibling;
      const body = { chat: chat.id, prompt: $("p", you).textContent, tier: tier.value, model: $("#model").value || null, redo: Number(id), compare: what === "compare",
        without: what === "leave-out" ? [note.dataset.ref] : [] };
      if (what === "compare") {
        if (!body.model) return flash("Choose the other model in the Model menu first.");
        const pair = el("div", "pair"), other = el("article", "reply");
        article.replaceWith(pair);
        pair.append(article, other);
        await answer(body, other);
      } else {
        const old = [...article.childNodes];
        if (!(await answer(body, article))) { const why = $(".error", article); article.replaceChildren(...old); flash(why?.textContent || "Kept the earlier answer."); }
      }
    }
  };
}
