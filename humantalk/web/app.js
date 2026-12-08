// HumanTalk local preview: talks to the server started by `humantalk polish`.
// Loaded in <head> so the saved language and theme apply before the page paints; the rest waits for the DOM.
(function () {
  "use strict";
  const root = document.documentElement;
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (e) {} },
  };
  const savedLang = store.get("ht-lang");
  root.dataset.lang = savedLang || ((navigator.language || "").toLowerCase().startsWith("zh") ? "zh" : "en");
  root.lang = root.dataset.lang === "en" ? "en" : "zh-CN";
  const savedTheme = store.get("ht-theme");
  if (savedTheme === "dark" || (!savedTheme && window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches)) {
    root.dataset.theme = "dark";
  }

  // ───────────────────────────────────────────── helpers

  const $ = (s) => document.querySelector(s);
  const lang = () => (root.dataset.lang === "en" ? "en" : "zh");
  const tr = (zh, en) => (lang() === "en" ? en : zh);
  const L = (zh, en) => `<span class="l-zh">${zh}</span><span class="l-en" lang="en">${en}</span>`;
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const escBr = (s) => esc(s).replace(/\n/g, "<br>");
  const fmt = (n) => Number(n || 0).toLocaleString("en-US");
  const Lerr = (e) => (e && e.zh ? L(esc(e.zh), esc(e.en || e.zh)) : L("出错了。", "Something went wrong."));

  const S = {
    status: null,         // /api/status
    max: 6000,            // characters per piece, from the server (--max-chars)
    ctrl: null,           // AbortController of the running request
    run: null,            // progress of the running request
    activeId: null,       // history entry shown in the editor
    history: [],
  };

  let toastTimer = null;
  function toast(html, error) {
    let el = $(".toast");
    if (!el) { el = document.createElement("div"); el.className = "toast"; el.setAttribute("role", "status"); document.body.appendChild(el); }
    el.innerHTML = html;
    el.classList.toggle("error", !!error);
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.hidden = true; }, error ? 6000 : 2600);
  }

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* fall through */ }
    }
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    ta.remove();
    return ok;
  }

  function flash(btn, ok) {
    if (!btn || btn.dataset.busy) return;
    btn.dataset.busy = "1";
    const html = btn.innerHTML;
    btn.innerHTML = ok ? "✓" : "×";
    setTimeout(() => { btn.innerHTML = html; delete btn.dataset.busy; }, 1200);
  }

  function stamp(iso) {
    const d = iso ? new Date(iso) : new Date();
    const p = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}`;
  }

  function when(iso) {
    const d = new Date(iso);
    if (isNaN(d)) return iso;
    const p = (n) => String(n).padStart(2, "0");
    const day = `${p(d.getMonth() + 1)}-${p(d.getDate())}`;
    const year = d.getFullYear() === new Date().getFullYear() ? "" : `${d.getFullYear()}-`;
    return `${year}${day} ${p(d.getHours())}:${p(d.getMinutes())}`;
  }

  function download(text, iso) {
    const url = URL.createObjectURL(new Blob([text], { type: "text/markdown;charset=utf-8" }));
    const a = document.createElement("a");
    a.href = url; a.download = `humantalk-${stamp(iso)}.md`;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  async function api(path, opts) {
    const r = await fetch(path, opts);
    const j = await r.json().catch(() => null);
    if (!r.ok) throw (j && j.error) || { zh: `服务返回 ${r.status}`, en: `The server returned ${r.status}` };
    return j;
  }

  const OFFLINE = { zh: "无法连接本地服务，请确认 humantalk polish 是否仍在运行。", en: "Cannot reach the local server. Has humantalk polish stopped?" };

  // ───────────────────────────────────────────── status, counter, controls

  async function poll() {
    try {
      S.status = await api("/api/status");
      S.max = S.status.max_chars || S.max;
    } catch (e) {
      S.status = { state: "offline" };
    }
    renderStatus();
    updateCount();
    if (S.status.state !== "ready" && S.status.state !== "error") setTimeout(poll, 2000);
  }

  function renderStatus() {
    const el = $("#status");
    const st = S.status || {};
    el.className = "status " + (st.state === "ready" ? "ready" : st.state === "error" || st.state === "offline" ? "error" : "loading");
    el.title = st.error || "";
    const txt = el.querySelector(".txt");
    if (st.state === "ready") txt.innerHTML = L("模型已就绪", "Model ready") + (st.backend ? ` · ${esc(st.backend)}` : "");
    else if (st.state === "loading") txt.innerHTML = L("正在加载模型（首次运行会先下载）…", "Loading the model (downloaded on first run)…");
    else if (st.state === "error") txt.innerHTML = L("模型加载失败", "Model failed to load");
    else txt.innerHTML = L("服务未连接", "Server offline");
    if (S.pane === "empty") renderEmpty();
    const hf = st.history_file;
    $("#note").innerHTML = L(
      `这个页面由 <code>humantalk polish</code> 在本机提供，润色方式与命令行相同：分片打开时，超过 ${fmt(S.max)} 字的稿件在段落处切开，逐片润色；关闭时整篇一次润色，最多 ${fmt(S.max)} 字。` +
      `输出异常的片段会重试一次，仍不行就保留原文。` + (hf ? `润色记录保存在 <code>${esc(hf)}</code>。` : "润色记录只保存在内存里，停止服务后清除。") +
      ` 按 <code>Ctrl</code>/<code>⌘</code> + <code>Enter</code> 开始润色。`,
      `This page is served by <code>humantalk polish</code> on this computer and polishes exactly like the command line: with splitting on, drafts longer than ${fmt(S.max)} characters are cut at paragraph breaks and polished piece by piece; with it off, the draft is polished in one piece, up to ${fmt(S.max)} characters. ` +
      `A piece whose output looks broken is retried once, then kept as it was. ` + (hf ? `History is saved to <code>${esc(hf)}</code>.` : "History is kept in memory only and cleared when the server stops.") +
      ` Press <code>Ctrl</code>/<code>⌘</code> + <code>Enter</code> to polish.`);
  }

  function draftLen() { return $("#draft").value.trim().length; }

  function updateCount() {
    const n = draftLen(), split = $("#split").checked, max = S.max;
    const box = $("#draft-count");
    if (split) {
      box.innerHTML = `<b>${fmt(n)}</b> ${L("字", "chars")}` + (n > max ? ` · ${L("将分片润色", "will be split")}` : "");
      box.classList.remove("over");
      $("#split-hint").innerHTML = L(`分片：超过 ${fmt(max)} 字时在段落处切开，逐片润色，不限总长。`,
        `Split: drafts over ${fmt(max)} characters are cut at paragraph breaks and polished piece by piece; no total limit.`);
    } else {
      box.innerHTML = `<b>${fmt(n)}</b> <span class="lim">/ ${fmt(max)}</span> ${L("字", "chars")}`;
      box.classList.toggle("over", n > max);
      $("#split-hint").innerHTML = n > max
        ? L(`不分片时一次最多 ${fmt(max)} 字。请打开分片，或删减后再润色。`, `Without splitting the limit is ${fmt(max)} characters. Turn splitting on, or shorten the draft.`)
        : L(`不分片：整篇一次润色，最多 ${fmt(max)} 字。`, `No split: the whole draft in one piece, up to ${fmt(max)} characters.`);
    }
    updateControls();
  }

  function updateControls() {
    const running = !!S.ctrl, go = $("#go");
    const ready = S.status && S.status.state === "ready";
    const n = draftLen(), tooLong = !$("#split").checked && n > S.max;
    go.classList.toggle("stop", running);
    go.innerHTML = running ? L("停止", "Stop") : L("润色", "Polish");
    go.disabled = !running && (!ready || n === 0 || tooLong);
    go.title = running ? "" : !ready ? tr("模型还没有就绪", "The model is not ready") : n === 0 ? tr("请先输入原稿", "Enter a draft first") : tooLong ? tr("超出长度上限", "Too long") : "";
    $("#split").disabled = running;
    $("#draft").readOnly = running;
    document.querySelectorAll("[data-act=import],[data-act=clear],.ex-btn,[data-act=open]").forEach((b) => { b.disabled = running; });
  }

  function applyLabels() {
    $("#draft").placeholder = tr("粘贴 AI 写出来、翻出来的中文……", "Paste Chinese written or translated by AI…");
    document.querySelectorAll(".seg button").forEach((b) => b.classList.toggle("on", b.dataset.setlang === lang()));
    const m = $(".draft-marked");
    if (m) m.title = tr("点击继续编辑原稿", "Click to edit the draft");
    updateControls();
  }

  function setLang(l) {
    root.dataset.lang = l;
    root.lang = l === "en" ? "en" : "zh-CN";
    store.set("ht-lang", l);
    applyLabels();
  }

  function setTheme(t) {
    if (t === "dark") root.dataset.theme = "dark"; else delete root.dataset.theme;
    store.set("ht-theme", t);
  }

  function setDraft(text) {
    const ta = $("#draft");
    exitMarked();
    ta.value = text;
    S.activeId = null; markActive();
    updateCount();
    ta.focus();
    ta.scrollTop = 0;
  }

  // ───────────────────────────────────────────── draft pane: deletions marked after a run

  function showMarked(html) {
    const sheet = $(".draft-sheet"), ta = $("#draft");
    exitMarked();
    const view = document.createElement("div");
    view.className = "textview ruled draft-marked";
    view.title = tr("点击继续编辑原稿", "Click to edit the draft");
    view.innerHTML = html;
    ta.before(view);
    sheet.classList.add("marked-on");
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "tool quiet"; btn.dataset.act = "edit-draft";
    btn.innerHTML = L("继续编辑", "Edit draft");
    sheet.querySelector(".sheet-head").appendChild(btn);
  }

  function exitMarked() {
    document.querySelectorAll(".draft-marked,[data-act=edit-draft]").forEach((n) => n.remove());
    $(".draft-sheet").classList.remove("marked-on");
  }

  // ───────────────────────────────────────────── output pane

  const HEAD = `<div class="sheet-head"><h2 class="sheet-title">${L("润色", "Polished")}</h2>`;

  function renderEmpty() {
    S.pane = "empty";
    const st = (S.status || {}).state;
    let body = L("润色结果会写在这里，新写的文字用荧光笔标出，原稿里会同时标出被删去的文字。",
      "The polished text appears here with new wording highlighted, while the draft marks what was deleted.");
    let note = "";
    if (st === "loading") note = `<p class="out-note soft">${L("模型正在加载。第一次运行要先下载模型（7–24 GB），进度见启动服务的终端。",
      "The model is loading. The first run downloads it (7–24 GB); see the terminal that started the server for progress.")}</p>`;
    if (st === "error") note = `<p class="out-note">${L("模型加载失败：", "The model failed to load: ")}${esc(S.status.error || "")}</p>`;
    if (st === "offline") note = `<p class="out-note">${Lerr(OFFLINE)}</p>`;
    $("#out").innerHTML = `<div class="out-wrap">${HEAD}</div>${note}<div class="textview ruled empty"><p>${body}</p></div></div>`;
  }

  function composed(run) {
    return run.chunks.map((c, k) => {
      if (run.outs[k] != null) return c.prefix + run.outs[k] + c.sep;
      if (k === run.current) return c.prefix + run.partial;
      return "";
    }).join("");
  }

  let frame = 0;
  function renderStream() {
    if (frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      const run = S.run;
      if (!run || run.done || run.error) return;
      S.pane = "stream";
      const prev = $("#out .textview");
      const stick = !prev || prev.scrollHeight - prev.scrollTop - prev.clientHeight < 80;
      const top = prev ? prev.scrollTop : 0;
      const where = run.of > 1 ? L(`正在润色第 ${run.n}/${run.of} 片`, `Polishing piece ${run.n}/${run.of}`) : L("正在润色", "Polishing");
      const notes = run.notes.map((n) => `<p class="out-note soft">${n}</p>`).join("");
      const text = composed(run);
      $("#out").innerHTML = `<div class="out-wrap">${HEAD}<span class="meta live"><i class="dot"></i>${where}</span></div>${notes}
<div class="textview ruled streaming">${text ? escBr(text) : `<span class="muted">${run.of ? "" : L("正在准备…", "Preparing…")}</span>`}<span class="caret"></span></div></div>`;
      const tv = $("#out .textview");
      tv.scrollTop = stick ? tv.scrollHeight : top;
    });
  }

  function renderDone(item) {
    S.shown = item;
    S.pane = "done";
    const m = item.marks || {};
    const parts = [];
    if (m.rewritten && item.chunks <= 1) parts.push(L(`整段重写，${fmt(item.chars_in)} 字改为 ${fmt(item.chars_out)} 字`, `Rewritten as a whole, ${fmt(item.chars_in)} → ${fmt(item.chars_out)} chars`));
    else parts.push(L(`删去 <b class="n-del">${fmt(item.n_del)}</b> 字，新写 <b class="n-ins">${fmt(item.n_ins)}</b> 字`,
      `<b class="n-del">${fmt(item.n_del)}</b> deleted, <b class="n-ins">${fmt(item.n_ins)}</b> added`));
    if (item.chunks > 1) parts.push(L(`${item.chunks} 片`, `${item.chunks} pieces`));
    parts.push(`${Math.round(item.seconds)} ${L("秒", "s")}`);
    let notes = "";
    if (item.kept_original) notes += `<p class="out-note">${L(`有 ${item.kept_original} 片输出异常，重试后仍不行，已保留原文（详情见终端）。`, `${item.kept_original} piece(s) produced broken output even after a retry and were kept as they were (see the terminal).`)}</p>`;
    else if (item.retried) notes += `<p class="out-note soft">${L(`有 ${item.retried} 片第一次输出异常，重试后通过。`, `${item.retried} piece(s) were retried once and then passed.`)}</p>`;
    $("#out").innerHTML = `<div class="out-wrap">${HEAD}<span class="meta">${parts.join(" · ")}</span></div>${notes}
<div class="textview ruled out-ins">${m.right != null ? m.right : escBr(item.text)}</div>
<div class="sheet-foot end"><button type="button" class="tool" data-act="download">${L("下载 .md", "Download .md")}</button>
<button type="button" class="tool strong" data-act="copy">${L("复制润色结果", "Copy result")}</button></div></div>`;
    showMarked(m.left != null ? m.left : escBr(item.draft));
  }

  function renderStopped(run, error) {
    S.shown = null;
    S.pane = "stopped";
    const text = composed(run);
    const note = error ? `<p class="out-note">${Lerr(error)}</p>`
      : `<p class="out-note soft">${L("已停止。这次的结果不完整，没有保存到记录。", "Stopped. The result is incomplete and was not saved to the history.")}</p>`;
    $("#out").innerHTML = `<div class="out-wrap">${HEAD}<span class="meta">${error ? L("出错", "Error") : L("已停止", "Stopped")}</span></div>${note}
<div class="textview ruled ${text ? "" : "empty"}">${text ? escBr(text) : ""}</div></div>`;
  }

  // ───────────────────────────────────────────── polishing

  async function polish() {
    const text = $("#draft").value, split = $("#split").checked;
    if (!text.trim() || S.ctrl) return;
    exitMarked();
    S.activeId = null; markActive();
    S.shown = null;
    const run = S.run = { chunks: [], outs: [], current: null, partial: "", n: 0, of: 0, notes: [], done: false, error: null };
    const ctrl = S.ctrl = new AbortController();
    updateControls();
    renderStream();
    try {
      const resp = await fetch("/api/polish", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, split }), signal: ctrl.signal,
      });
      if (!resp.ok) {
        const j = await resp.json().catch(() => null);
        throw (j && j.error) || { zh: `服务返回 ${resp.status}`, en: `The server returned ${resp.status}` };
      }
      const reader = resp.body.getReader(), dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, i); buf = buf.slice(i + 1);
          if (line.trim()) handle(run, JSON.parse(line));
        }
      }
      if (!run.done && !run.error) throw { zh: "连接中断，润色没有完成。", en: "The connection dropped before polishing finished." };
    } catch (e) {
      if (ctrl.signal.aborted) renderStopped(run, null);
      else {
        const err = e instanceof TypeError ? OFFLINE : (e && e.zh ? e : { zh: String(e), en: String(e) });
        renderStopped(run, err);
        toast(Lerr(err), true);
      }
    } finally {
      if (S.run === run) S.run = null;
      S.ctrl = null;
      updateControls();
    }
  }

  function handle(run, ev) {
    switch (ev.type) {
      case "plan":
        run.chunks = ev.chunks;
        run.outs = ev.chunks.map(() => null);
        run.of = ev.chunks.filter((c) => c.polish).length;
        break;
      case "chunk_start":
        run.current = ev.index; run.n = ev.n; run.of = ev.of; run.partial = "";
        break;
      case "text":
        if (ev.index === run.current) run.partial = ev.text;
        break;
      case "retry": {
        run.partial = "";
        const piece = run.of > 1 ? L(`第 ${run.n} 片`, `Piece ${run.n}`) : L("输出", "The output");
        run.notes.push(piece + L(`异常（${esc(ev.problem)}），正在重试一次。`, ` looked broken (${esc(ev.problem)}); retrying once.`));
        break;
      }
      case "chunk_done":
        run.outs[ev.index] = ev.text;
        if (ev.status === "kept_original") {
          const piece = run.of > 1 ? L(`第 ${run.n} 片`, `Piece ${run.n}`) : L("输出", "The output");
          run.notes.push(piece + L("重试后仍异常，保留原文。", " was still broken after the retry; keeping the original."));
        }
        if (ev.index === run.current) { run.current = null; run.partial = ""; }
        break;
      case "done":
        run.done = true;
        S.activeId = ev.item.id;
        renderDone(ev.item);
        loadHistory();
        return;
      case "error":
        run.error = ev.error;
        renderStopped(run, ev.error);
        toast(Lerr(ev.error), true);
        return;
    }
    renderStream();
  }

  // ───────────────────────────────────────────── history

  async function loadHistory() {
    try { S.history = await api("/api/history"); } catch (e) { S.history = []; }
    renderHistory();
  }

  function renderHistory() {
    const list = $("#history-list"), items = S.history;
    $("#history-count").innerHTML = items.length ? L(`${fmt(items.length)} 条`, `${fmt(items.length)} runs`) : "";
    $("[data-act=clear-history]").hidden = !items.length;
    if (!items.length) {
      list.innerHTML = `<li><p class="h-empty">${L("还没有记录。每次润色完成后，原稿和结果会保存在这里，可以随时打开、复制或删除。",
        "Nothing yet. Each finished run is kept here with its draft and result, to reopen, copy or delete.")}</p></li>`;
      return;
    }
    list.innerHTML = items.map((it) => {
      const meta = [
        `<span>${esc(when(it.time))}</span>`,
        `<span>${fmt(it.chars_in)} → ${fmt(it.chars_out)} ${L("字", "chars")}</span>`,
        `<span>${L(`删 ${fmt(it.n_del)} · 增 ${fmt(it.n_ins)}`, `−${fmt(it.n_del)} · +${fmt(it.n_ins)}`)}</span>`,
        `<span>${it.split ? (it.chunks > 1 ? L(`分 ${it.chunks} 片`, `${it.chunks} pieces`) : L("分片", "split")) : L("不分片", "no split")}</span>`,
        `<span>${Math.round(it.seconds)} ${L("秒", "s")}</span>`,
        it.backend ? `<span>${esc(it.backend)}</span>` : "",
        it.kept_original ? `<span class="warn">${L(`${it.kept_original} 片保留原文`, `${it.kept_original} kept original`)}</span>` : "",
      ].join("");
      const line = (s) => esc(s.replace(/\s+/g, " ").trim());
      return `<li class="h-item${it.id === S.activeId ? " active" : ""}" data-id="${esc(it.id)}">
<div class="h-texts"><div class="h-meta">${meta}</div>
<p class="h-line"><span class="tag">${L("原", "Draft")}</span>${line(it.draft_head)}</p>
<p class="h-line after"><span class="tag">${L("改", "Result")}</span>${line(it.text_head)}</p></div>
<div class="h-actions"><button type="button" class="tool" data-act="open">${L("打开", "Open")}</button>
<button type="button" class="tool quiet" data-act="copy-item">${L("复制结果", "Copy")}</button>
<button type="button" class="tool quiet danger" data-act="delete-item">${L("删除", "Delete")}</button></div></li>`;
    }).join("");
    updateControls();
  }

  function markActive() {
    document.querySelectorAll(".h-item").forEach((li) => li.classList.toggle("active", li.dataset.id === S.activeId));
  }

  async function openItem(id) {
    if (S.ctrl) return;
    try {
      const item = await api(`/api/history/${encodeURIComponent(id)}`);
      $("#draft").value = item.draft;
      $("#split").checked = !!item.split;
      updateCount();
      S.activeId = id; markActive();
      renderDone(item);
      $("#editor").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) { toast(Lerr(e.zh ? e : OFFLINE), true); }
  }

  // ───────────────────────────────────────────── import

  async function importFile(file) {
    if (!file) return;
    if (file.size > 20 * 1024 * 1024) return toast(L("文件超过 20 MB。", "The file is larger than 20 MB."), true);
    try {
      const j = await api("/api/import", {
        method: "POST", body: file,
        headers: { "Content-Type": "application/octet-stream", "X-Filename": encodeURIComponent(file.name) },
      });
      setDraft(j.text);
      const n = j.text.length;
      if (!$("#split").checked && n > S.max) {
        toast(L(`导入了 ${fmt(n)} 字，超过不分片时的上限 ${fmt(S.max)} 字。请打开分片，或删减后再润色。`,
          `Imported ${fmt(n)} characters, over the ${fmt(S.max)} limit without splitting. Turn splitting on, or shorten it.`), true);
      } else {
        const fx = j.fixed ? L(`已将 ${fmt(j.fixed)} 处异体或不可见字符替换为常规字符。`,
          ` Replaced ${fmt(j.fixed)} look-alike or invisible character(s).`) : "";
        toast(L(`已导入 ${esc(file.name)}，共 ${fmt(n)} 字。`, `Imported ${esc(file.name)}: ${fmt(n)} characters.`) + fx);
      }
    } catch (e) { toast(Lerr(e.zh ? e : OFFLINE), true); }
  }

  // ───────────────────────────────────────────── wiring

  async function loadExamples() {
    try {
      const ex = await api("/examples.json");
      S.examples = Object.fromEntries(ex.map((e) => [e.id, e.draft]));
      $("#examples").innerHTML = ex.map((e) => `<button type="button" class="ex-btn" data-sample="${esc(e.id)}">${L(esc(e.zh), esc(e.en))}</button>`).join("");
      updateControls();
    } catch (e) { /* examples are optional */ }
  }

  function start() {
    applyLabels();
    renderEmpty();
    updateCount();
    poll();
    loadExamples();
    loadHistory();

    $("#draft").addEventListener("input", () => { updateCount(); if (S.activeId) { S.activeId = null; markActive(); } });
    $("#split").addEventListener("change", updateCount);
    $("#file").addEventListener("change", (ev) => { importFile(ev.target.files[0]); ev.target.value = ""; });
    $("#go").addEventListener("click", () => { if (S.ctrl) S.ctrl.abort(); else polish(); });

    document.addEventListener("keydown", (ev) => {
      if ((ev.metaKey || ev.ctrlKey) && ev.key === "Enter" && ev.target.closest && ev.target.closest(".draft-sheet")) {
        ev.preventDefault();
        if (!$("#go").disabled && !S.ctrl) polish();
      }
    });

    document.addEventListener("click", async (ev) => {
      if (ev.target.closest(".draft-marked")) { exitMarked(); $("#draft").focus(); return; }
      const t = ev.target.closest("[data-setlang],[data-act],[data-sample]");
      if (!t || t.disabled) return;
      if (t.dataset.setlang) return setLang(t.dataset.setlang);
      if (t.dataset.sample) return setDraft((S.examples || {})[t.dataset.sample] || "");
      const act = t.dataset.act;
      const li = t.closest(".h-item"), id = li && li.dataset.id;
      switch (act) {
        case "theme": return setTheme(root.dataset.theme === "dark" ? "light" : "dark");
        case "import": return $("#file").click();
        case "clear": setDraft(""); if (S.pane !== "stream") { S.shown = null; renderEmpty(); } return;
        case "edit-draft": exitMarked(); return $("#draft").focus();
        case "copy": return S.shown && flash(t, await copyText(S.shown.text));
        case "download": return S.shown && download(S.shown.text, S.shown.time);
        case "open": return openItem(id);
        case "copy-item":
          try { flash(t, await copyText((await api(`/api/history/${encodeURIComponent(id)}`)).text)); } catch (e) { flash(t, false); }
          return;
        case "delete-item":
          try { await api(`/api/history/${encodeURIComponent(id)}`, { method: "DELETE" }); } catch (e) { return toast(Lerr(e.zh ? e : OFFLINE), true); }
          S.history = S.history.filter((h) => h.id !== id);
          if (S.activeId === id) S.activeId = null;
          return renderHistory();
        case "clear-history":
          if (!confirm(tr("删除全部润色记录？此操作不能撤销。", "Delete the whole history? This cannot be undone."))) return;
          try { await api("/api/history", { method: "DELETE" }); } catch (e) { return toast(Lerr(e.zh ? e : OFFLINE), true); }
          S.history = []; S.activeId = null;
          return renderHistory();
      }
    });

    window.addEventListener("beforeunload", (ev) => { if (S.ctrl) { ev.preventDefault(); ev.returnValue = ""; } });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
