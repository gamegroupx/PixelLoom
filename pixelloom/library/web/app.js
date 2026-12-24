const $ = (id) => document.getElementById(id);

const state = {
  q: "",
  modality: "",
  subtype: "",
  category: "",
  sort: "path",
  offset: 0,
  limit: 60,
  total: 0,
  items: [],
  current: null,
  loading: false,
};

const MODALITIES = [
  { key: "", label: "全部" },
  { key: "audio:sfx", label: "音效" },
  { key: "audio:voice", label: "人声" },
  { key: "audio:bgm", label: "音乐" },
  { key: "image:", label: "图片" },
  { key: "video:", label: "视频" },
  { key: "model3d:", label: "3D 模型" },
  { key: "motion:", label: "动作" },
];

const MODALITY_LABEL = {
  audio: "音频",
  image: "图片",
  video: "视频",
  model3d: "模型",
  motion: "动作",
};

const audio = $("audio");

/* ---------------------------------------------------------------- utils */

async function api(path, opts) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    let message = text || res.statusText;
    try {
      const data = JSON.parse(text);
      message = data.message || data.error || data.detail || message;
      if (typeof message !== "string") message = JSON.stringify(message);
    } catch (e) {}
    throw new Error(message);
  }
  return res.json();
}

function fmtTime(sec) {
  if (sec == null || isNaN(sec)) return "--:--";
  if (sec < 1) return `${sec.toFixed(1)}s`;
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function fmtSize(n) {
  if (!n) return "";
  const units = ["B", "KB", "MB", "GB"];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(i ? 1 : 0)} ${units[i]}`;
}

function hash(str) {
  let h = 2166136261;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return Math.abs(h);
}

function sparkBars(id, count = 22) {
  let seed = hash(id);
  const frag = document.createDocumentFragment();
  for (let i = 0; i < count; i++) {
    seed = (seed * 16807) % 2147483647;
    const h = 12 + (seed % 88);
    const bar = document.createElement("i");
    bar.style.height = `${h}%`;
    frag.appendChild(bar);
  }
  return frag;
}

function toast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.add("on");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove("on"), 1600);
}

function fileUrl(id) {
  return `api/v1/assets/${id}/file`;
}

/* ---------------------------------------------------------------- 侧栏 */

function renderModalities() {
  const box = $("modalities");
  box.innerHTML = "";
  MODALITIES.forEach((m) => {
    const btn = document.createElement("button");
    btn.className = "chip";
    btn.textContent = m.label;
    btn.dataset.key = m.key;
    btn.onclick = () => {
      const [mod, sub] = m.key.split(":");
      state.modality = mod || "";
      state.subtype = sub || "";
      renderModalities();
      reload();
    };
    if (`${state.modality}:${state.subtype}` === m.key) btn.classList.add("on");
    box.appendChild(btn);
  });
}

function renderTree(tree) {
  const box = $("tree");
  box.innerHTML = "";

  function build(nodes, depth, container) {
    nodes.forEach((node) => {
      const row = document.createElement("div");
      row.className = `node depth-${Math.min(depth, 5)}`;
      if (state.category === node.path) row.classList.add("on");

      const caret = document.createElement("span");
      caret.className = "caret";
      const hasKids = node.children.length > 0;
      if (hasKids) {
        caret.textContent = "▶";
        caret.classList.add("open");
      }

      const label = document.createElement("span");
      label.className = "label";
      label.textContent = node.name;
      label.title = node.path;

      const num = document.createElement("span");
      num.className = "num";
      num.textContent = node.count;

      row.append(caret, label, num);
      container.appendChild(row);

      let wrap = null;
      if (hasKids) {
        wrap = document.createElement("div");
        container.appendChild(wrap);
        build(node.children, depth + 1, wrap);
      }

      caret.onclick = (e) => {
        e.stopPropagation();
        if (!wrap) return;
        const open = !caret.classList.contains("open");
        caret.classList.toggle("open", open);
        wrap.hidden = !open;
      };

      row.onclick = () => {
        state.category = state.category === node.path ? "" : node.path;
        state.q = "";
        $("q").value = "";
        reload();
      };
    });
  }

  build(tree, 1, box);
}

/* ---------------------------------------------------------------- 列表 */

async function loadStats() {
  try {
    const st = await api("api/v1/stats");
    $("stat").textContent = `${st.total.toLocaleString()} 个素材 · ${fmtSize(st.bytes)}`;
    if (st.total === 0) {
      $("empty").hidden = false;
      $("empty-title").textContent = "这个库还是空的";
      $("empty-desc").textContent = "把素材放进 assets/ 目录，或直接拖文件到这里。";
    }
  } catch (e) {
    console.warn(e);
  }
}

async function reload() {
  state.offset = 0;
  state.items = [];
  $("grid").innerHTML = "";
  $("grid").scrollTop = 0;
  await loadPage(true);
}

async function loadPage(reset) {
  if (state.loading) return;
  state.loading = true;
  try {
    let data;
    if (state.q.trim()) {
      const p = new URLSearchParams({
        q: state.q.trim(),
        limit: String(state.limit),
        offset: String(state.offset),
      });
      if (state.modality) p.set("modality", state.modality);
      if (state.subtype) p.set("subtype", state.subtype);
      if (state.category) p.set("category", state.category);
      data = await api(`api/v1/search?${p}`);
    } else {
      const p = new URLSearchParams({
        sort: state.sort,
        limit: String(state.limit),
        offset: String(state.offset),
      });
      if (state.modality) p.set("modality", state.modality);
      if (state.subtype) p.set("subtype", state.subtype);
      if (state.category) p.set("category", state.category);
      data = await api(`api/v1/assets?${p}`);
    }

    state.total = data.total || 0;
    state.items = reset ? data.results : state.items.concat(data.results);
    state.offset = state.items.length;

    if (reset) $("grid").innerHTML = "";
    renderCards(data.results, !reset);

    const empty = state.total === 0;
    $("empty").hidden = !empty;
    if (empty) {
      $("empty-title").textContent = state.q ? "没有匹配的素材" : "这个库还是空的";
      $("empty-desc").textContent = state.q
        ? "换个说法试试，比如只用名词：男声、刀剑、洞穴、按钮。"
        : "把素材放进 assets/ 目录，或直接拖文件到这里。";
    }

    const bits = [];
    if (state.q) bits.push(`“${state.q}”`);
    if (data.detected_modality) bits.push(`自动识别为 ${MODALITY_LABEL[data.detected_modality] || data.detected_modality}`);
    if (data.llm_used) bits.push("已用大模型解析");
    if (data.approximate) bits.push("库内无直接匹配，以下为近似结果");
    $("count").innerHTML = `共 <b>${state.total.toLocaleString()}</b> 条${bits.length ? " · " + bits.map(esc).join(" · ") : ""}`;
  } catch (err) {
    toast("加载失败：" + err.message);
  } finally {
    state.loading = false;
  }
}

function esc(s) {
  return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

function renderCards(items, append) {
  const grid = $("grid");
  items.forEach((item) => {
    const card = document.createElement("div");
    card.className = "card";
    card.dataset.id = item.id;

    const head = document.createElement("div");
    head.className = "card-head";

    const isAudio = item.modality === "audio";
    const play = document.createElement("button");
    play.className = "playbtn";
    play.textContent = isAudio ? "▶" : "◎";
    head.appendChild(play);

    const name = document.createElement("div");
    name.className = "card-name";
    name.textContent = item.name;
    name.title = item.rel_path;
    head.appendChild(name);

    card.appendChild(head);

    if (isAudio) {
      const spark = document.createElement("div");
      spark.className = "spark";
      spark.appendChild(sparkBars(item.id));
      card.appendChild(spark);
    }

    const meta = document.createElement("div");
    meta.className = "card-meta";
    const crumb = document.createElement("span");
    crumb.className = "crumb";
    const segs = item.path_segs || [];
    crumb.textContent = segs.length
      ? (segs.length > 2 ? "… / " + segs.slice(-2).join(" / ") : segs.join(" / "))
      : "根目录";
    crumb.title = segs.join(" / ") || "根目录";
    meta.appendChild(crumb);

    if (isAudio && item.duration) {
      const dur = document.createElement("span");
      dur.className = "dur";
      dur.textContent = fmtTime(item.duration);
      meta.appendChild(dur);
    } else {
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = MODALITY_LABEL[item.modality] || item.modality;
      meta.appendChild(badge);
    }
    card.appendChild(meta);

    if (item.why) {
      const why = document.createElement("div");
      why.className = "why";
      why.textContent = item.why;
      why.title = item.why;
      card.appendChild(why);
    }

    card.onclick = (e) => {
      if (e.target === play) return;
      isAudio ? playItem(item) : openModal(item);
    };
    play.onclick = (e) => {
      e.stopPropagation();
      isAudio ? playItem(item) : openModal(item);
    };

    grid.appendChild(card);
  });
  void append;
}

/* ---------------------------------------------------------------- 播放器 */

function playItem(item) {
  state.current = item;
  $("player").hidden = false;
  audio.src = fileUrl(item.id);
  audio.play().catch(() => {});

  $("p-name").textContent = item.name;
  $("p-sub").textContent = item.path_segs.length ? item.path_segs.join(" / ") : "";
  $("p-wave").src = `api/v1/assets/${item.id}/wave?w=1400&h=120`;
  $("p-wave").style.visibility = "visible";
  $("p-prog").style.width = "0%";
  $("p-time").textContent = `00:00 / ${fmtTime(item.duration)}`;

  document.querySelectorAll(".card").forEach((c) => {
    c.classList.toggle("playing", c.dataset.id === item.id);
  });
}

$("p-play").onclick = () => {
  if (audio.paused) audio.play();
  else audio.pause();
};

audio.onplay = () => ($("p-play").textContent = "❚❚");
audio.onpause = () => ($("p-play").textContent = "▶");

audio.ontimeupdate = () => {
  const d = audio.duration || (state.current && state.current.duration) || 0;
  const ratio = d ? audio.currentTime / d : 0;
  $("p-prog").style.width = `${ratio * 100}%`;
  const short = d > 0 && d < 1;
  const fmt = (v) => (short ? `${v.toFixed(1)}s` : fmtTime(v));
  $("p-time").textContent = `${fmt(audio.currentTime)} / ${fmt(d)}`;
};

audio.onerror = () => {
  if (audio.src) toast("这个文件无法播放，可能编码不受支持");
};

$("wavebox").onclick = (e) => {
  if (!audio.duration) return;
  const rect = $("wavebox").getBoundingClientRect();
  const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
  audio.currentTime = ratio * audio.duration;
};

$("p-copy-url").onclick = () => {
  if (!state.current) return;
  const url = new URL(fileUrl(state.current.id), location.href).href;
  navigator.clipboard.writeText(url).then(() => toast("已复制 API 链接"));
};

$("p-copy-path").onclick = () => {
  if (!state.current) return;
  navigator.clipboard.writeText(state.current.abs_path).then(() => toast("已复制本地路径"));
};

$("p-download").onclick = () => {
  if (!state.current) return;
  location.href = `${fileUrl(state.current.id)}?download=1`;
};

/* ---------------------------------------------------------------- 详情弹层 */

const PREVIEWABLE = new Set(["image", "video"]);

function openModal(item) {
  const sheet = $("sheet");
  sheet.innerHTML = "";

  const h = document.createElement("h3");
  h.textContent = item.name;
  const p = document.createElement("div");
  p.className = "path";
  p.textContent = item.abs_path;
  sheet.append(h, p);

  if (PREVIEWABLE.has(item.modality)) {
    const el = document.createElement(item.modality === "image" ? "img" : "video");
    el.src = fileUrl(item.id);
    if (item.modality === "video") el.controls = true;
    sheet.appendChild(el);
  }

  const rows = [
    ["模态", MODALITY_LABEL[item.modality] || item.modality],
    ["分类", item.path_segs.join(" / ") || "根目录"],
    ["体积", fmtSize(item.size)],
  ];
  if (item.duration) rows.push(["时长", fmtTime(item.duration)]);
  if (item.samplerate) rows.push(["采样率", `${item.samplerate} Hz · ${item.channels} 声道`]);
  if (item.width) rows.push(["尺寸", `${item.width} × ${item.height}`]);

  const list = document.createElement("div");
  list.style.cssText = "margin-top:14px;font-size:12.5px;color:#5f5e5a;line-height:1.9";
  rows.forEach(([k, v]) => {
    const line = document.createElement("div");
    line.textContent = `${k}：${v}`;
    list.appendChild(line);
  });
  sheet.appendChild(list);

  const bar = document.createElement("div");
  bar.style.cssText = "margin-top:16px;display:flex;gap:8px";
  const open = document.createElement("button");
  open.className = "btn";
  open.textContent = "在访达中显示";
  open.onclick = () => navigator.clipboard.writeText(item.abs_path).then(() => toast("路径已复制，可在访达中粘贴"));
  const close = document.createElement("button");
  close.className = "btn ghost";
  close.textContent = "关闭";
  close.onclick = () => ($("modal").hidden = true);
  bar.append(open, close);
  sheet.appendChild(bar);

  $("modal").hidden = false;
}

$("modal").onclick = (e) => {
  if (e.target === $("modal")) $("modal").hidden = true;
};

/* ---------------------------------------------------------------- 上传 / 扫描 */

async function uploadFiles(files) {
  if (!files || !files.length) return;
  let ok = 0;
  for (const file of files) {
    const fd = new FormData();
    fd.append("file", file);
    try {
      await api("api/v1/upload", { method: "POST", body: fd });
      ok++;
    } catch (e) {
      toast(`导入失败：${file.name}`);
    }
  }
  toast(`已导入 ${ok} 个文件`);
  await Promise.all([loadStats(), loadTree(), reload()]);
}

$("btn-pick").onclick = async () => {
  const btn = $("btn-pick");
  btn.disabled = true;
  btn.textContent = "选择中…";
  try {
    const res = await api("api/v1/sources/pick", { method: "POST" });
    if (res.cancelled) return;
    toast(`已识别「${res.source.label}」，后台扫描中…`);
    setTimeout(refreshAll, 1500);
  } catch (e) {
    toast(String(e.message || e));
  } finally {
    btn.disabled = false;
    btn.textContent = "识别文件夹";
  }
};

let dragDepth = 0;
window.addEventListener("dragenter", (e) => {
  e.preventDefault();
  dragDepth++;
  $("drop").hidden = false;
});
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("dragleave", (e) => {
  e.preventDefault();
  dragDepth = Math.max(0, dragDepth - 1);
  if (dragDepth === 0) $("drop").hidden = true;
});
window.addEventListener("drop", (e) => {
  e.preventDefault();
  dragDepth = 0;
  $("drop").hidden = true;
  uploadFiles(e.dataTransfer.files);
});

$("btn-scan").onclick = async () => {
  const btn = $("btn-scan");
  btn.disabled = true;
  btn.textContent = "扫描中…";
  try {
    await api("api/v1/scan", { method: "POST" });
    const timer = setInterval(async () => {
      const s = await api("api/v1/scan/status");
      if (s.total) btn.textContent = `扫描中 ${Math.floor((s.done / s.total) * 100)}%`;
      if (!s.running) {
        clearInterval(timer);
        btn.disabled = false;
        btn.textContent = "扫描素材目录";
        if (s.result) toast(`入库完成：新增 ${s.result.added} 个`);
        await Promise.all([loadStats(), loadTree(), reload()]);
      }
    }, 700);
  } catch (e) {
    btn.disabled = false;
    btn.textContent = "扫描素材目录";
    toast("扫描失败：" + e.message);
  }
};

/* ---------------------------------------------------------------- 初始化 */

async function loadTree() {
  const data = await api("api/v1/categories");
  renderTree(data.tree);
}

let searchTimer;
$("q").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  const v = e.target.value;
  searchTimer = setTimeout(() => {
    state.q = v;
    reload();
  }, 260);
});

$("sort").onchange = (e) => {
  state.sort = e.target.value;
  reload();
};

$("grid").addEventListener("scroll", () => {
  const el = $("grid");
  if (el.scrollTop + el.clientHeight > el.scrollHeight - 400) {
    if (!state.loading && state.items.length < state.total) loadPage(false);
  }
});

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    const ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
  toast("已复制");
}

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

function codeBlock(text) {
  const wrap = el("div", "code-block");
  const pre = el("pre", "", text);
  const btn = el("button", "copy-btn", "复制");
  btn.onclick = () => copyText(text);
  wrap.append(pre, btn);
  return wrap;
}

async function openApiPanel() {
  const sheet = $("sheet");
  sheet.innerHTML = "";
  const data = await api("api/v1/discovery");

  sheet.append(el("h3", "", "API 接入"));
  sheet.append(el("p", "muted", data.tagline));

  const sec = (title) => {
    const box = el("div", "api-sec");
    box.append(el("h4", "", title));
    sheet.appendChild(box);
    return box;
  };

  const addr = sec("接入地址");
  const addrRow = el("div", "api-addr");
  addrRow.append(el("code", "", data.base_url));
  const cp = el("button", "btn ghost", "复制地址");
  cp.onclick = () => copyText(data.base_url);
  addrRow.appendChild(cp);
  addr.append(addrRow);

  const cap = sec("能搜到什么");
  Object.entries(data.capabilities.totals).forEach(([mod, n]) => {
    cap.append(el("div", "api-kv",
      `${MODALITY_LABEL[mod] || mod}：${n.toLocaleString()} 条 · ${data.capabilities.formats[mod].join(" ")}`));
  });
  cap.append(el("div", "api-kv",
    "音频细分：" + Object.entries(data.capabilities.audio_subtypes).map(([k, v]) => `${k}（${v}）`).join("、")));
  if (data.capabilities.sources.length) {
    cap.append(el("div", "api-kv",
      "已注册目录源：" + data.capabilities.sources.map(s => `${s.label}（${s.assets} 条）`).join("、")));
  }

  const eps = sec("接口清单");
  const table = el("table", "api-table");
  data.endpoints.forEach((e) => {
    const tr = el("tr");
    tr.append(el("td", "m", e.method), el("td", "p", e.path), el("td", "", e.desc));
    table.appendChild(tr);
  });
  eps.appendChild(table);

  const ex = sec("快速开始");
  ex.append(el("div", "api-kv", "curl"));
  ex.append(codeBlock(data.examples.curl));

  const bar = el("div", "m-actions");
  const close = el("button", "btn", "关闭");
  close.onclick = () => ($("modal").hidden = true);
  bar.appendChild(close);
  sheet.appendChild(bar);
  $("modal").hidden = false;
}

$("btn-api").onclick = () => openApiPanel().catch((e) => toast(String(e.message || e)));

function fmtClock(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return isNaN(d.getTime()) ? "—" : d.toLocaleTimeString();
}

async function refreshAll() {
  await Promise.all([loadStats(), loadTree().catch(() => {}), reload()]);
}

async function openSources() {
  const sheet = $("sheet");
  sheet.innerHTML = "";
  const h = document.createElement("h3");
  h.textContent = "已识别的文件夹";
  const p = document.createElement("p");
  p.className = "muted";
  p.textContent = "文件夹原地建索引：不移动、不复制任何文件。识别后其中的素材与主目录一样可搜索、可被 Agent 调用。";
  sheet.append(h, p);

  const list = document.createElement("div");
  sheet.appendChild(list);

  async function renderList() {
    const data = await api("api/v1/sources");
    list.innerHTML = "";
    const main = document.createElement("div");
    main.className = "src-row";
    main.innerHTML = `<span class="src-label">主目录</span><span class="src-path">${esc(data.main.root)}</span>`;
    list.appendChild(main);
    data.sources.forEach((s) => {
      const row = document.createElement("div");
      row.className = "src-row";
      const info = document.createElement("span");
      info.className = "src-label";
      info.textContent = `${s.label}（${s.assets} 条）`;
      const path = document.createElement("span");
      path.className = "src-path";
      path.textContent = s.root + (s.exists ? "" : " [目录不存在]");
      const rm = document.createElement("button");
      rm.className = "btn ghost";
      rm.textContent = "移除";
      rm.onclick = async () => {
        try {
          await api("api/v1/sources/" + s.id, { method: "DELETE" });
          toast(`已移除「${s.label}」，磁盘文件未动`);
          renderList();
          refreshAll();
        } catch (e) { toast(String(e.message || e)); }
      };
      row.append(info, path, rm);
      list.appendChild(row);
    });
  }

  const form = document.createElement("form");
  form.className = "src-form";
  form.innerHTML =
    '<input name="path" placeholder="目录绝对路径，如 /Users/you/Music/音效包" required />' +
    '<input name="label" placeholder="分类名（可选，默认目录名）" />' +
    '<button class="btn primary" type="submit">添加路径并识别</button>';
  form.onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    try {
      await api("api/v1/sources", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: fd.get("path"), label: fd.get("label") || null }),
      });
      toast("已注册，后台扫描中…");
      form.reset();
      renderList();
      setTimeout(refreshAll, 1500);
    } catch (err) { toast(String(err.message || err)); }
  };
  sheet.appendChild(form);

  const bar = document.createElement("div");
  bar.className = "m-actions";
  const close = document.createElement("button");
  close.className = "btn";
  close.textContent = "关闭";
  close.onclick = () => ($("modal").hidden = true);
  bar.appendChild(close);
  sheet.appendChild(bar);

  $("modal").hidden = false;
  try { await renderList(); } catch (e) { toast(String(e.message || e)); }
}

$("btn-sources").onclick = openSources;

document.addEventListener("keydown", (e) => {
  const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName);
  if (e.key === "/" && !typing) {
    e.preventDefault();
    $("q").focus();
  }
  if (e.key === " " && !typing) {
    e.preventDefault();
    if (state.current) $("p-play").click();
  }
  if (e.key === "Escape") {
    $("modal").hidden = true;
  }
});

(async function init() {
  try {
    const cfg = await api("api/v1/config");
    $("ver").textContent = "v" + cfg.version;
    const base = (cfg.base_url || location.origin).replace(/\/$/, "");
    const origin = location.origin;
    $("api-docs-url").textContent = origin + "/docs";
    $("api-disc-url").textContent = base + "/api/v1/discovery";
    $("copy-docs").onclick = () => copyText(origin + "/docs");
    $("copy-disc").onclick = () => copyText(base + "/api/v1/discovery");
    $("btn-api2").onclick = () => openApiPanel().catch((e) => toast(String(e.message || e)));
  } catch (e) {}

  const params = new URLSearchParams(location.search);
  if (params.get("q")) {
    state.q = params.get("q");
    $("q").value = state.q;
  }
  if (params.get("category")) state.category = params.get("category");
  if (params.get("modality")) state.modality = params.get("modality");
  if (params.get("subtype")) state.subtype = params.get("subtype");
  if (params.get("sort")) {
    state.sort = params.get("sort");
    $("sort").value = state.sort;
  }

  renderModalities();
  await Promise.all([
    loadStats(),
    loadTree().catch(() => {}),
    reload(),
  ]);
})();
