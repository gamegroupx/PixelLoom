(() => {
  "use strict";

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const TAG_LABELS = {
    feedback: "战斗反馈",
    ui: "界面",
    tutorial: "新手引导",
    environment: "环境氛围",
    combat: "战斗",
    status: "状态提示",
    boss: "Boss",
    weather: "天气",
    transition: "转场",
    movement: "位移",
    fantasy: "奇幻",
    action: "动作",
    loop: "循环",
    windup: "前摇",
    fade: "消散",
    impact: "命中",
  };
  const GROUP_LABELS = {
    explosion: "爆炸",
    hit: "命中",
    laser: "激光",
    lightning: "雷电",
    trail: "拖尾",
    glow: "光晕",
    ambient: "环境",
    projectile: "弹道",
    ui: "界面",
    icon: "图标",
    prop: "道具",
    tileset: "地砖",
    ui_art: "UI 组件",
  };
  const AGENT_PROMPTS = [
    "用 PixelLoom 给 Boss 战做一套技能预警：先列出可用的 Boss 特效，选 3 个 Hero 资产并导出到我的游戏项目。",
    "用 render_art 生成一套冰霜主题的技能栏图标和面板，保持统一的像素风格与配色。",
    "检索所有火焰、爆炸和激光主题的特效，给我每个资产的 recipe_id 和推荐使用场景。",
  ];
  const AGENTS = [
    ["WorkBuddy", "WorkBuddy MCP 设置"],
    ["Trae", "Trae MCP 设置"],
    ["Qoder", "Qoder MCP 设置"],
    ["Cursor", "Cursor MCP 设置"],
    ["Claude", "Claude Desktop / Claude Code MCP 设置"],
  ];
  const TILE_SIZE = 96;
  const TILE_STEP = 106;
  const TILE_LEFT = 10;
  const TILE_TOP = 26;

  const state = {
    view: "assets",
    showcase: null,
    assets: [],
    packs: [],
    assetMap: {},
    packMap: {},
    filters: { q: "", domain: "all", style: "all", group: "all", pack: "" },
    detail: null,
    detailAsset: null,
    player: null,
    configMode: "http",
  };

  async function api(path, opts) {
    const res = await fetch(path, { headers: { Accept: "application/json" }, ...(opts || {}) });
    let data = null;
    try { data = await res.json(); } catch (_) {}
    return { ok: res.ok, status: res.status, data };
  }

  let noticeTimer = 0;
  function showNotice(text, ok = false) {
    const el = $("#notice");
    if (!el) return;
    el.textContent = text;
    el.className = "notice" + (ok ? " ok" : "");
    el.hidden = false;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => { el.hidden = true; }, ok ? 3600 : 6000);
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch (_) {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); } catch (__) {}
      ta.remove();
      return true;
    }
  }

  function tagLabel(tag) {
    return TAG_LABELS[tag] || tag;
  }

  // ---------------- 卡片 / 套件预览动画 ----------------
  const previewCache = new Map();
  const previewItems = new Map();
  let previewObserver = null;

  function initPreviewCanvases(root) {
    if (!previewObserver) {
      previewObserver = new IntersectionObserver((entries) => {
        for (const ent of entries) {
          const item = previewItems.get(ent.target);
          if (!item) continue;
          item.visible = ent.isIntersecting;
          if (ent.isIntersecting && !item.img && !item.failed) loadPreviewImage(item);
        }
      }, { rootMargin: "140px 0px" });
    }
    $$("canvas[data-preview-url]", root).forEach((canvas) => {
      observePreviewCanvas(canvas);
    });
  }

  function observePreviewCanvas(canvas) {
    if (!canvas || previewItems.has(canvas)) return;
    const url = canvas.dataset.previewUrl || "";
    if (!url) return;
    const frames = Math.max(1, parseInt(canvas.dataset.frames || "4", 10) || 4);
    const style = canvas.dataset.previewStyle || "strip";
    const item = { canvas, url, frames, style, img: null, idx: 0, visible: false, failed: false };
    previewItems.set(canvas, item);
    previewObserver.observe(canvas);
  }

  function loadPreviewImage(item) {
    const cached = previewCache.get(item.url);
    if (cached && cached.img && cached.img.complete && cached.img.naturalWidth) {
      item.img = cached.img;
      drawPreviewItem(item);
      return;
    }
    let entry = cached;
    if (!entry) {
      const img = new Image();
      entry = { img, waiters: [] };
      previewCache.set(item.url, entry);
      img.onload = () => {
        const waiters = entry.waiters.slice();
        entry.waiters.length = 0;
        waiters.forEach((fn) => fn(img));
      };
      img.onerror = () => {
        const waiters = entry.waiters.slice();
        entry.waiters.length = 0;
        waiters.forEach((fn) => fn(null));
      };
      img.src = item.url;
    }
    if (entry.img.complete && entry.img.naturalWidth) {
      item.img = entry.img;
      drawPreviewItem(item);
      return;
    }
    entry.waiters.push((img) => {
      if (img) { item.img = img; drawPreviewItem(item); }
      else { item.failed = true; }
    });
  }

  function drawPreviewItem(item) {
    if (!item.img || !item.canvas.isConnected) return;
    const ctx = item.canvas.getContext("2d");
    if (!ctx) return;
    const i = item.idx % Math.max(1, item.frames);
    ctx.imageSmoothingEnabled = false;
    ctx.clearRect(0, 0, item.canvas.width, item.canvas.height);
    try {
      if (item.style === "strip") {
        const fw = item.img.naturalWidth / item.frames;
        const fh = item.img.naturalHeight;
        const size = Math.min(fw, fh);
        ctx.drawImage(item.img, i * fw, 0, size, size, 0, 0, item.canvas.width, item.canvas.height);
      } else {
        ctx.drawImage(item.img, TILE_LEFT + TILE_STEP * i, TILE_TOP, TILE_SIZE, TILE_SIZE, 0, 0, item.canvas.width, item.canvas.height);
      }
    } catch (_) {}
  }

  function prunePreview() {
    for (const canvas of Array.from(previewItems.keys())) {
      if (!canvas.isConnected) {
        if (previewObserver) previewObserver.unobserve(canvas);
        previewItems.delete(canvas);
      }
    }
  }

  let previewLast = 0;
  function previewTick(ts) {
    if (ts - previewLast >= 120) {
      previewLast = ts;
      for (const item of previewItems.values()) {
        if (item.visible && item.img) {
          item.idx = (item.idx + 1) % Math.max(1, item.frames);
          drawPreviewItem(item);
        }
      }
    }
    requestAnimationFrame(previewTick);
  }
  requestAnimationFrame(previewTick);

  // ---------------- 筛选与渲染 ----------------
  function packCoverInfo(packId, fallbackAsset) {
    const pack = state.packMap[packId];
    if (pack && pack.cover_url) {
      const first = state.assetMap[(pack.asset_ids || [])[0]];
      return { url: pack.cover_url, frames: (first && first.preview_frames) || 4, style: (first && first.preview_style) || "strip" };
    }
    if (fallbackAsset) {
      return { url: fallbackAsset.preview_url, frames: fallbackAsset.preview_frames || 4, style: fallbackAsset.preview_style || "strip" };
    }
    return { url: "", frames: 4, style: "strip" };
  }

  function renderStats() {
    const stats = (state.showcase && state.showcase.stats) || {};
    $("#stat-assets").textContent = stats.assets != null ? stats.assets : "—";
    $("#stat-packs").textContent = stats.packs != null ? stats.packs : "—";
    $("#stat-hero").textContent = stats.hero != null ? stats.hero : "—";
  }

  function renderFilters() {
    const show = state.showcase || {};
    const f = state.filters;
    const cats = show.categories || [];
    const chips = [{ id: "all", label: "全部", count: state.assets.length }, ...cats];
    $("#category-chips").innerHTML = chips.map((c) => (
      `<button type="button" class="chip${f.group === c.id ? " active" : ""}" data-group="${esc(c.id)}">${esc(c.label)}<span class="count">${esc(c.count)}</span></button>`
    )).join("");

    const domainSel = $("#filter-domain");
    domainSel.innerHTML = (show.domains || [{ id: "all", label: "全部领域", count: state.assets.length }]).map((d) => (
      `<option value="${esc(d.id)}">${esc(d.label)} · ${esc(d.count)}</option>`
    )).join("");
    domainSel.value = f.domain;

    const styleSel = $("#filter-style");
    styleSel.innerHTML = `<option value="all">全部风格</option>` + (show.styles || []).map((s) => (
      `<option value="${esc(s.id)}">${esc(s.label)} · ${esc(s.count)}</option>`
    )).join("");
    styleSel.value = f.style;
  }

  function applyFilters() {
    const f = state.filters;
    const q = f.q.trim().toLowerCase();
    return state.assets.filter((a) => {
      if (f.pack && a.pack_id !== f.pack) return false;
      if (f.domain !== "all" && a.domain !== f.domain) return false;
      if (f.style !== "all" && a.palette !== f.style) return false;
      if (f.group !== "all" && a.group !== f.group) return false;
      if (q) {
        const hay = [
          a.name, a.id, a.kind_label, a.group_label, a.pack_name, a.description,
          ...(a.tags || []), ...(a.tags || []).map(tagLabel), ...(a.use_cases || []),
        ].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function assetCardHtml(a) {
    const tags = (a.tags || []).slice(0, 2).map((t) => `<span class="tag-dot">${esc(tagLabel(t))}</span>`).join("");
    const selected = state.detailAsset && state.detailAsset.id === a.id ? " selected" : "";
    return `<article class="asset-card${a.hero ? " hero" : ""}${selected}" data-asset-id="${esc(a.id)}" tabindex="0" role="button" aria-label="${esc(a.name)}">
      <div class="card-thumb">
        <canvas class="sprite-canvas" width="96" height="96" data-preview-url="${esc(a.preview_url)}" data-frames="${esc(a.preview_frames || 4)}" data-preview-style="${esc(a.preview_style || "strip")}"></canvas>
        ${a.hero ? '<span class="corner-badge">HERO</span>' : ""}
      </div>
      <div class="card-body">
        <div class="card-name" title="${esc(a.name)}">${esc(a.name)}</div>
        <div class="card-meta"><span>${esc(a.group_label || GROUP_LABELS[a.group] || a.kind_label)}</span><span>${esc(a.palette_label || a.palette)}</span></div>
        <div class="card-tags">${tags}</div>
        <div class="card-pack" title="${esc(a.pack_name)}">${esc(a.pack_name || "未归属套件")}</div>
      </div>
    </article>`;
  }

  function renderAssets() {
    const list = applyFilters();
    const f = state.filters;
    $("#gallery-count").innerHTML = `共 <b>${list.length}</b> 套资产 · 全部开源免费使用`;
    const banner = $("#active-pack-filter");
    if (f.pack && state.packMap[f.pack]) {
      banner.hidden = false;
      banner.innerHTML = `当前套件：${esc(state.packMap[f.pack].name)} <button type="button" id="clear-pack-filter" aria-label="清除套件筛选">✕</button>`;
    } else {
      banner.hidden = true;
      banner.innerHTML = "";
    }
    const grid = $("#asset-grid");
    grid.innerHTML = list.map(assetCardHtml).join("");
    $("#assets-empty").hidden = list.length > 0;
    initPreviewCanvases(grid);
    prunePreview();
  }

  function packCardHtml(p) {
    const cover = packCoverInfo(p.id);
    return `<article class="pack-card" data-pack-id="${esc(p.id)}">
      <div class="pack-cover">
        <canvas width="96" height="96" data-preview-url="${esc(cover.url)}" data-frames="${esc(cover.frames)}" data-preview-style="${esc(cover.style)}"></canvas>
      </div>
      <div class="pack-body">
        <div class="pack-title"><span>${esc(p.name)}</span></div>
        <p class="pack-summary">${esc(p.summary || "")}</p>
        <div class="pack-meta">
          <span class="meta-pill">${esc(p.asset_count)} 套资产</span>
          <span class="meta-pill">Hero ${esc(p.hero_count || 0)}</span>
        </div>
        <div class="pack-actions"><button class="btn small primary" type="button" data-pack-assets="${esc(p.id)}">查看包含资产</button></div>
      </div>
    </article>`;
  }

  function renderPacks() {
    $("#packs-meta").textContent = `${state.packs.length} 个套件`;
    const lead = $("#packs-lead");
    if (lead) lead.textContent = `${state.packs.length} 个主题套件，覆盖 ${Number(state.assets.length).toLocaleString("en-US")} 套像素特效与美术资产，全部开源免费。`;
    const grid = $("#packs-grid");
    grid.innerHTML = state.packs.map(packCardHtml).join("");
    initPreviewCanvases(grid);
    prunePreview();
  }

  // ---------------- 资产详情抽屉 ----------------
  function detailBase(a) {
    if (!a) return {};
    const pack = a.pack || {
      id: a.pack_id,
      name: a.pack_name,
      summary: "",
      asset_count: 0,
    };
    return { ...a, pack };
  }

  async function openDrawer(assetId) {
    const asset = state.assetMap[assetId];
    if (!asset) return;
    state.detailAsset = asset;
    state.detail = null;
    $$(".asset-card.selected").forEach((el) => el.classList.remove("selected"));
    const card = $(`.asset-card[data-asset-id="${assetId}"]`);
    if (card) card.classList.add("selected");
    const drawer = $("#drawer");
    drawer.hidden = false;
    drawer.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";
    renderDetailContent(detailBase(asset), false);
    try {
      const res = await api(`/api/v1/showcase/assets/${encodeURIComponent(assetId)}`);
      if (!res.ok || !res.data || !res.data.ok) throw new Error("detail");
      if (state.detailAsset.id !== assetId) return;
      state.detail = res.data.asset;
      setupDetailPlayer(res.data.asset, res.data.player);
      renderDetailContent(res.data.asset, true);
    } catch (_) {
      const desc = $("#detail-desc");
      if (desc) desc.textContent = "详情加载失败，请稍后重试。";
    }
  }

  function closeDrawer() {
    const drawer = $("#drawer");
    if (!drawer || drawer.hidden) return;
    stopDetailPlayer();
    drawer.hidden = true;
    drawer.setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
    state.detailAsset = null;
    state.detail = null;
    $$(".asset-card.selected").forEach((el) => el.classList.remove("selected"));
  }

  function renderDetailContent(asset, hasMcp) {
    const a = detailBase(asset);
    $("#drawer-eyebrow").textContent = `${a.domain_label || ""} · ${a.group_label || a.kind_label || ""}`;
    $("#drawer-title").textContent = a.name || a.id;
    $("#detail-desc").textContent = a.description || "像素游戏资产，可在任意项目中使用。";

    const badges = [
      `<span class="badge">${esc(a.domain_label || "")}</span>`,
      `<span class="badge">${esc(a.group_label || a.kind_label || "")}</span>`,
      a.hero ? '<span class="badge hero">HERO</span>' : "",
      a.loop ? '<span class="badge">循环播放</span>' : '<span class="badge">单次播放</span>',
      a.reskin_supported ? '<span class="badge">支持换色</span>' : "",
      a.has_audio ? '<span class="badge">含音频</span>' : "",
      '<span class="badge ok">MIT 开源</span>',
    ].filter(Boolean).join("");
    $("#detail-badges").innerHTML = badges;

    const tags = [];
    const seen = new Set();
    for (const raw of [...(a.tags || []), ...(a.use_cases || [])]) {
      const label = tagLabel(raw);
      if (seen.has(label)) continue;
      seen.add(label);
      tags.push(`<span class="tag">${esc(label)}</span>`);
    }
    $("#detail-tags").innerHTML = tags.join("") || '<span class="hint">暂无标签</span>';

    const pack = a.pack || {};
    const cover = packCoverInfo(pack.id || a.pack_id, a);
    $("#detail-pack").innerHTML = `<div class="detail-pack-card">
      <canvas width="58" height="58" data-preview-url="${esc(cover.url)}" data-frames="${esc(cover.frames)}" data-preview-style="${esc(cover.style)}"></canvas>
      <div class="pack-info">
        <b>${esc(pack.name || a.pack_name || "未归属套件")}</b>
        <span>${esc(pack.asset_count || "")}${pack.asset_count ? " 套资产" : ""}</span>
      </div>
      <button class="btn small ghost" type="button" data-pack-assets="${esc(pack.id || a.pack_id || "")}">查看套件</button>
    </div>`;
    if ($("#detail-pack canvas")) initPreviewCanvases($("#detail-pack"));
    prunePreview();

    const mcpHint = $("#detail-mcp-hint");
    if (mcpHint) mcpHint.textContent = "把下面的工具调用交给 WorkBuddy、Trae、Qoder、Cursor 或 Claude，即可生成这套资产并落地到你的游戏项目。";

    const mcpCode = $("#detail-mcp-code");
    const copyBtn = $("#copy-mcp-example");
    if (hasMcp && a.mcp_example) {
      mcpCode.textContent = `// 在你的 Agent 里这样调用\n${JSON.stringify(a.mcp_example, null, 2)}`;
      if (copyBtn) copyBtn.disabled = false;
    } else {
      mcpCode.textContent = "// 正在加载调用示例…";
      if (copyBtn) copyBtn.disabled = true;
    }

    const meta = [
      ["资产编号", a.id],
      ["领域", a.domain_label || a.domain],
      ["分类", a.group_label || a.kind_label || a.kind],
      ["风格", a.palette_label || a.palette],
      ["帧数 / 帧率", `${a.frames || 0} 帧 · ${a.fps || 24} fps`],
      ["循环播放", a.loop ? "是" : "否"],
      ["支持换色", a.reskin_supported ? "是" : "否"],
      ["音频", a.has_audio ? "包含" : "无"],
    ];
    $("#detail-meta").innerHTML = meta.map(([k, v]) => `<div class="meta-row"><span>${esc(k)}</span><b>${esc(v)}</b></div>`).join("");
  }

  function stopDetailPlayer() {
    if (state.player && state.player.raf) cancelAnimationFrame(state.player.raf);
    state.player = null;
  }

  function setupDetailPlayer(asset, playerData) {
    stopDetailPlayer();
    const canvas = $("#drawer-canvas");
    const rawFrames = Array.isArray(playerData.frames) ? playerData.frames : [];
    const previewOnly = !rawFrames.length || !playerData.sheet_url;
    const previewFrames = Math.max(1, Number(playerData.preview_frames || 4) || 4);
    const frames = previewOnly
      ? Array.from({ length: previewFrames }, (_, i) => ({ previewFrame: i }))
      : rawFrames;
    const fps = previewOnly ? 8 : (Number(playerData.fps || asset.fps || 24) || 24);
    const p = {
      canvas,
      sheetUrl: playerData.sheet_url,
      previewStrip: previewOnly,
      previewFrames,
      img: null,
      frames,
      fps,
      frameMs: 1000 / fps,
      act: previewOnly ? {} : (playerData.act || {}),
      events: Array.isArray(playerData.events) ? playerData.events : [],
      idx: 0,
      elapsed: 0,
      playing: true,
      frozenUntil: 0,
      hitDone: new Set(),
      shakeUntil: 0,
      shakePx: 0,
      flip: false,
      actEnabled: true,
      lastTs: 0,
      raf: 0,
      loaded: false,
    };
    state.player = p;
    const startEv = p.events.find((ev) => ev.name === "impact" || ev.name === "release");
    if (startEv) p.idx = Math.max(0, Math.min(frames.length - 1, Number(startEv.frame) || 0));

    const slider = $("#frame-slider");
    if (slider) {
      slider.min = "0";
      slider.max = String(Math.max(0, frames.length - 1));
      slider.value = String(p.idx);
      slider.disabled = frames.length <= 1;
    }
    const label = $("#frame-label");
    if (label) label.textContent = frames.length ? `${p.idx + 1} / ${frames.length}` : "0 / 0";
    const playBtn = $("#btn-play");
    if (playBtn) playBtn.textContent = "暂停";
    const flip = $("#player-flip");
    if (flip) flip.checked = false;
    const actBox = $("#player-act");
    if (actBox) {
      actBox.checked = true;
      actBox.disabled = previewOnly;
    }

    const marks = $("#event-marks");
    if (marks) {
      marks.innerHTML = p.events.map((ev) => (
        `<button type="button" class="event-chip" data-event-frame="${esc(ev.frame)}" title="跳到 ${esc(ev.name)}">${esc(ev.name)} · #${esc(ev.frame)}</button>`
      )).join("");
    }

    const img = new Image();
    img.onload = () => {
      p.img = img;
      p.loaded = true;
      drawPlayer(p, performance.now());
    };
    img.src = previewOnly ? (playerData.preview_url || asset.preview_url || `/api/v1/showcase/previews/${asset.id}`) : p.sheetUrl;
    p.raf = requestAnimationFrame((ts) => playerTick(p, ts));
  }

  function applyActHit(p, now) {
    if (!p || !p.actEnabled) return;
    const hits = (p.act && p.act.hits) || [];
    if (!hits.length || !p.frames.length) return;
    for (const h of hits) {
      if (p.idx === h.frame && !p.hitDone.has(p.idx) && now >= p.frozenUntil) {
        p.hitDone.add(p.idx);
        const freeze_ms = Number(h.freeze_ms || 0);
        if (freeze_ms > 0) p.frozenUntil = now + freeze_ms;
        const shake_ms = Number(h.shake_ms || 0);
        if (shake_ms > 0) {
          p.shakeUntil = now + shake_ms;
          p.shakePx = Number(h.shake_px || 2);
        }
      }
    }
  }

  function playerTick(p, ts) {
    if (state.player !== p) return;
    const dt = Math.min(100, ts - (p.lastTs || ts));
    p.lastTs = ts;
    if (p.playing && p.frames.length) {
      applyActHit(p, ts);
      if (ts >= p.frozenUntil) {
        p.elapsed += dt;
        while (p.elapsed >= p.frameMs) {
          p.elapsed -= p.frameMs;
          p.idx += 1;
          if (p.idx >= p.frames.length) {
            p.idx = 0;
            p.hitDone.clear();
          }
        }
      }
      const slider = $("#frame-slider");
      if (slider) slider.value = String(p.idx);
      const label = $("#frame-label");
      if (label) label.textContent = `${p.idx + 1} / ${p.frames.length}`;
    }
    drawPlayer(p, ts);
    p.raf = requestAnimationFrame((next) => playerTick(p, next));
  }

  function drawPlayer(p, ts) {
    const canvas = p.canvas;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const W = canvas.width;
    const H = canvas.height;
    ctx.clearRect(0, 0, W, H);
    if (!p.img || !p.frames.length) return;
    let ox = 0;
    let oy = 0;
    if (ts < p.shakeUntil) {
      const remain = (p.shakeUntil - ts) / 1000;
      ox = Math.round(Math.sin(ts / 18) * p.shakePx * Math.min(1, remain * 10));
      oy = Math.round(Math.cos(ts / 23) * p.shakePx * 0.5);
    }
    ctx.imageSmoothingEnabled = false;
    if (p.previewStrip) {
      const i = p.idx % p.previewFrames;
      const fw = p.img.naturalWidth / p.previewFrames;
      const fh = p.img.naturalHeight;
      const size = Math.min(fw, fh);
      const scale = Math.max(1, Math.floor(Math.min(W / size, H / size)));
      const dw = size * scale;
      ctx.save();
      ctx.translate(W / 2 + ox, H / 2 + oy);
      if (p.flip) ctx.scale(-1, 1);
      ctx.drawImage(p.img, i * fw, 0, size, size, -dw / 2, -dw / 2, dw, dw);
      ctx.restore();
      return;
    }
    const f = p.frames[Math.min(p.idx, p.frames.length - 1)];
    if (!f || !f.w || !f.h) return;
    const scale = Math.max(1, Math.floor(Math.min(W / f.w, H / f.h)));
    const dw = f.w * scale;
    const dh = f.h * scale;
    ctx.save();
    ctx.translate(W / 2 + ox, H / 2 + oy);
    if (p.flip) ctx.scale(-1, 1);
    ctx.drawImage(p.img, f.x, f.y, f.w, f.h, -dw / 2, -dh / 2, dw, dh);
    ctx.restore();
  }

  // ---------------- 接入 Agent ----------------
  async function loadAgent() {
    const [discRes, healthRes] = await Promise.all([
      api("/api/v1/discovery").catch(() => null),
      api("/api/v1/health").catch(() => null),
    ]);
    const healthy = !!(healthRes && healthRes.ok && healthRes.data && healthRes.data.ok !== false);
    const statusEl = $("#mcp-status");
    if (statusEl) {
      statusEl.textContent = healthy ? "本地服务运行中" : "服务未响应";
      statusEl.className = "status-pill " + (healthy ? "ok" : "err");
    }
    const endpoint = `${location.origin}/mcp`;
    const endpointEl = $("#mcp-endpoint");
    if (endpointEl) endpointEl.textContent = endpoint;
    const d = (discRes && discRes.data) || {};
    const mcp = d.mcp || {};
    const full = Array.isArray(mcp.tools_full) ? mcp.tools_full.length : 0;
    const current = Array.isArray(mcp.tools) ? mcp.tools.length : 0;
    const metaEl = $("#agent-meta");
    if (metaEl) {
      const parts = [
        full ? `<span>可用工具 <b>${full}</b> 个</span>` : "",
        current ? `<span>核心工具 <b>${current}</b> 个</span>` : "",
        d.version ? `<span>版本 <b>${esc(d.version)}</b></span>` : "",
        "<span>传输 <b>Streamable HTTP / stdio</b></span>",
      ].filter(Boolean);
      metaEl.innerHTML = parts.join("");
    }
    renderPrompts();
    renderAgentConfigs();
  }

  function renderPrompts() {
    const el = $("#agent-prompts");
    if (!el) return;
    el.innerHTML = AGENT_PROMPTS.map((text) => (
      `<div class="prompt-item"><p>${esc(text)}</p><button class="btn small ghost" type="button" data-copy="prompt">复制</button></div>`
    )).join("");
  }

  function renderAgentConfigs() {
    const el = $("#agent-configs");
    if (!el) return;
    const mode = state.configMode;
    const config = mode === "http"
      ? { mcpServers: { pixelloom: { type: "http", url: `${location.origin}/mcp` } } }
      : { mcpServers: { pixelloom: { command: "python3", args: ["-m", "pixelloom", "mcp"] } } };
    const text = JSON.stringify(config, null, 2);
    el.innerHTML = AGENTS.map(([name, hint]) => (
      `<div class="config-card">
        <div class="config-card-head"><b>${esc(name)}</b><span class="hint">${esc(hint)}</span></div>
        <pre><code>${esc(text)}</code></pre>
        <button class="btn small" type="button" data-copy="config">复制配置</button>
      </div>`
    )).join("");
  }

  // ---------------- 视图与事件 ----------------
  function legibleView(name) {
    const map = { assets: "assets", packs: "packs", agent: "agent", api: "agent" };
    return map[name] || "assets";
  }

  function initialView() {
    const tab = new URLSearchParams(location.search).get("tab");
    return tab ? legibleView(tab) : "assets";
  }

  function switchView(name, opts = {}) {
    const view = legibleView(name);
    state.view = view;
    $$(".nav-item[data-view]").forEach((el) => el.classList.toggle("active", el.dataset.view === view));
    $$(".view").forEach((el) => el.classList.toggle("active", el.id === `view-${view}`));
    if (opts.updateUrl !== false) {
      const url = new URL(location.href);
      if (view === "assets") url.searchParams.delete("tab");
      else url.searchParams.set("tab", view);
      history.replaceState(null, "", url.pathname + (url.search || ""));
    }
    if (view === "agent") loadAgent().catch(() => {});
    window.scrollTo({ top: 0, behavior: "auto" });
  }

  function openPackAssets(packId) {
    if (!packId) return;
    state.filters = { q: "", domain: "all", style: "all", group: "all", pack: packId };
    const q = $("#q");
    if (q) q.value = "";
    const ds = $("#filter-domain");
    if (ds) ds.value = "all";
    const ss = $("#filter-style");
    if (ss) ss.value = "all";
    closeDrawer();
    renderFilters();
    renderAssets();
    switchView("assets");
  }

  function bindEvents() {
    $("#main-nav").addEventListener("click", (e) => {
      const btn = e.target.closest(".nav-item[data-view]");
      if (btn) { closeDrawer(); switchView(btn.dataset.view); }
    });
    $("#brand-link").addEventListener("click", (e) => {
      e.preventDefault();
      closeDrawer();
      state.filters.pack = "";
      renderFilters();
      renderAssets();
      switchView("assets");
    });
    $("#category-chips").addEventListener("click", (e) => {
      const chip = e.target.closest(".chip[data-group]");
      if (!chip) return;
      state.filters.group = chip.dataset.group;
      renderFilters();
      renderAssets();
    });
    $("#filter-domain").addEventListener("change", (e) => {
      state.filters.domain = e.target.value;
      renderAssets();
    });
    $("#filter-style").addEventListener("change", (e) => {
      state.filters.style = e.target.value;
      renderAssets();
    });
    let searchTimer = 0;
    $("#q").addEventListener("input", (e) => {
      clearTimeout(searchTimer);
      const value = e.target.value;
      searchTimer = setTimeout(() => {
        state.filters.q = value;
        renderAssets();
      }, 120);
    });
    $("#active-pack-filter").addEventListener("click", (e) => {
      if (e.target.closest("#clear-pack-filter")) {
        state.filters.pack = "";
        renderAssets();
      }
    });
    $("#asset-grid").addEventListener("click", (e) => {
      const card = e.target.closest(".asset-card[data-asset-id]");
      if (card) openDrawer(card.dataset.assetId);
    });
    $("#asset-grid").addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const card = e.target.closest(".asset-card[data-asset-id]");
      if (card) { e.preventDefault(); openDrawer(card.dataset.assetId); }
    });
    document.addEventListener("click", (e) => {
      const goto = e.target.closest("[data-goto]");
      if (goto) { closeDrawer(); switchView(goto.dataset.goto); return; }
      const packAssets = e.target.closest("[data-pack-assets]");
      if (packAssets) { openPackAssets(packAssets.dataset.packAssets); return; }
      const copyBtn = e.target.closest("[data-copy]");
      if (copyBtn) {
        const kind = copyBtn.dataset.copy;
        let text = "";
        if (kind === "config") text = copyBtn.closest(".config-card") ? copyBtn.closest(".config-card").querySelector("pre code").textContent : "";
        else if (kind === "prompt") text = copyBtn.closest(".prompt-item") ? copyBtn.closest(".prompt-item").querySelector("p").textContent : "";
        if (text) copyText(text).then(() => showNotice("已复制到剪贴板。", true));
      }
    });
    $("#config-mode").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-mode]");
      if (!btn) return;
      state.configMode = btn.dataset.mode;
      $$("#config-mode button").forEach((b) => b.classList.toggle("active", b === btn));
      renderAgentConfigs();
    });
    $("#copy-mcp-btn").addEventListener("click", () => {
      const text = $("#mcp-endpoint").textContent.trim();
      if (text && text !== "—") copyText(text).then(() => showNotice("已复制 MCP 地址。", true));
    });
    $("#copy-stdio-btn").addEventListener("click", () => {
      const text = $("#mcp-stdio").textContent.trim();
      if (text) copyText(text).then(() => showNotice("已复制 stdio 命令。", true));
    });
    $("#copy-mcp-example").addEventListener("click", () => {
      const ex = state.detail && state.detail.mcp_example;
      if (!ex) return;
      copyText(JSON.stringify(ex, null, 2)).then(() => showNotice("已复制 MCP 调用示例。", true));
    });
    $("#drawer-close").addEventListener("click", closeDrawer);
    $("#drawer-backdrop").addEventListener("click", closeDrawer);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeDrawer();
    });
    $("#btn-play").addEventListener("click", () => {
      const p = state.player;
      if (!p) return;
      p.playing = !p.playing;
      p.lastTs = 0;
      $("#btn-play").textContent = p.playing ? "暂停" : "播放";
    });
    $("#frame-slider").addEventListener("input", (e) => {
      const p = state.player;
      if (!p) return;
      p.idx = Number(e.target.value) || 0;
      p.elapsed = 0;
      p.hitDone.clear();
      p.playing = false;
      const btn = $("#btn-play");
      if (btn) btn.textContent = "播放";
      const label = $("#frame-label");
      if (label) label.textContent = `${p.idx + 1} / ${p.frames.length}`;
      drawPlayer(p, performance.now());
    });
    $("#player-flip").addEventListener("change", (e) => {
      if (state.player) state.player.flip = !!e.target.checked;
    });
    $("#player-act").addEventListener("change", (e) => {
      if (state.player) state.player.actEnabled = !!e.target.checked;
    });
    $("#event-marks").addEventListener("click", (e) => {
      const chip = e.target.closest("[data-event-frame]");
      if (!chip || !state.player) return;
      const p = state.player;
      p.idx = Math.max(0, Math.min(p.frames.length - 1, Number(chip.dataset.eventFrame) || 0));
      p.elapsed = 0;
      p.hitDone.clear();
      p.playing = false;
      const btn = $("#btn-play");
      if (btn) btn.textContent = "播放";
      const slider = $("#frame-slider");
      if (slider) slider.value = String(p.idx);
      const label = $("#frame-label");
      if (label) label.textContent = `${p.idx + 1} / ${p.frames.length}`;
      drawPlayer(p, performance.now());
    });
  }

  async function init() {
    bindEvents();
    const view = initialView();
    const [showRes, statusRes] = await Promise.all([
      api("/api/v1/showcase"),
      api("/api/v1/status").catch(() => null),
    ]);
    if (!showRes.ok || !showRes.data) {
      showNotice("资产目录加载失败，请刷新页面重试。");
      return;
    }
    state.showcase = showRes.data;
    state.assets = showRes.data.assets || [];
    state.packs = showRes.data.packs || [];
    state.assetMap = Object.fromEntries(state.assets.map((a) => [a.id, a]));
    state.packMap = showRes.data.packs_by_id || Object.fromEntries(state.packs.map((p) => [p.id, p]));
    if (statusRes && statusRes.ok && statusRes.data && statusRes.data.version) {
      $("#ver").textContent = "v" + statusRes.data.version;
    }
    renderStats();
    renderFilters();
    renderPacks();
    renderAssets();
    switchView(view, { updateUrl: false });
  }

  init().catch(() => {
    showNotice("页面初始化失败，请刷新重试。");
  });
})();
