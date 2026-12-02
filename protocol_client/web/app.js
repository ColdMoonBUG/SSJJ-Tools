/* ==========================================================================
   4399 生死狙击 1:1 本地独立客户端前端控制器（纯官服协议驱动）
   ========================================================================== */

const VIEW_W = 1152;
const VIEW_H = 720;
const WH_PAGE_SIZE = 8; // 原版 2列 x 4行 = 8 格

const ui = {
  state: null,
  tab: "hall",
  bagCollapsed: false,
  activeBagIndex: 0,
  whMainTab: "weapons",      // weapons | characters | items
  whSubCat: "全部",          // 全部 | 主武器 | 副武器 | 近战武器 | 投掷武器
  whRarity: "全部",          // Matches the official storage quality dropdown.
  whSearch: "",
  whPage: 1,
  activeModeKey: "channel",  // 默认进入当前频道展示全部真实房间
  selectedChannelId: 0,
  currentChannelName: "",
  roomSearch: "",
  rooms: [],
  roomsLoading: false,
  roomPollTimer: null,
};

const $ = (id) => document.getElementById(id);

function fitViewport() {
  const vp = $("viewport");
  if (!vp) return;
  const s = Math.min(window.innerWidth / VIEW_W, window.innerHeight / VIEW_H);
  vp.style.transform = `scale(${s})`;
  vp.style.left = `${(window.innerWidth - VIEW_W * s) / 2}px`;
  vp.style.top = `${(window.innerHeight - VIEW_H * s) / 2}px`;
}
window.addEventListener("resize", fitViewport);

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function refreshSearchResults(root, render, resultsSelector) {
  // Rebuild only the results and footer. Replacing the input itself breaks
  // typing (including Chinese IME composition) after the first character.
  const staging = document.createElement("div");
  render(staging);
  for (const selector of [resultsSelector, ".wh-pager-bar"]) {
    const current = root.querySelector(selector);
    const updated = staging.querySelector(selector);
    if (current && updated) current.replaceWith(updated);
  }
}

function toast(msg, isErr = false) {
  const box = $("toast-root");
  if (!box) return;
  const el = document.createElement("div");
  el.className = "toast" + (isErr ? " err" : "");
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 2800);
}

function setHud(msg) {
  const el = $("perf-hud");
  if (el) el.textContent = msg;
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json();
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || `请求失败 (${res.status})`);
  }
  return data;
}

function isLoggedIn() {
  return Boolean(ui.state && (ui.state.connected || ui.state.replayMode));
}

function activeBag() {
  const bags = ui.state?.bags || [];
  return bags.find((b) => b.index === ui.activeBagIndex) || bags[0] || { index: 0, name: "配置 1", slots: [] };
}

function activeDisplayChar() {
  const chars = ui.state?.characters || [];
  if (!chars.length) return null;
  const profile = ui.state?.profile || {};
  const team = Number(profile.clientTeam || 1);
  const selectedId = Number(team === 2 ? profile.selectedAvatarTId : profile.selectedAvatarCTId);
  const selected = chars.find((c) => Number(c.id) === selectedId);
  if (selected) return selected;
  const want = team === 2 ? "风暴" : "雷霆";
  return chars.find((c) => (c.faction || "").includes(want) && c.image) || chars.find((c) => c.image) || chars[0];
}

function permBadgeHtml(isPerm) {
  if (!isPerm) return `<span class="perm-badge" style="color:#9db0c7">限时</span>`;
  const ico = ui.state?.uiAssets?.permIcon;
  return ico
    ? `<img src="${esc(ico)}" alt="永久" style="height:16px;object-fit:contain;" />`
    : `<span class="perm-badge">永久</span>`;
}

// 键盘左右翻页（个人仓库）
window.addEventListener("keydown", (e) => {
  if (document.activeElement && ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
  if (ui.tab === "warehouse" || ui.tab === "cosmetics") {
    if (e.key === "ArrowLeft" && ui.whPage > 1) {
      ui.whPage -= 1;
      renderCenterStage();
    } else if (e.key === "ArrowRight") {
      ui.whPage += 1;
      renderCenterStage();
    }
  }
});

/* ==================== 模态框 ==================== */
function showModal(html, bindFn) {
  const root = $("modal-root");
  root.innerHTML = `<div class="modal-box">${html}</div>`;
  root.classList.remove("hidden");
  root.onclick = (e) => { if (e.target === root) closeModal(); };
  if (bindFn) bindFn(root);
}
function closeModal() {
  $("modal-root").classList.add("hidden");
  $("modal-root").innerHTML = "";
}

/* ==================== 左侧 276px 原版人物与 5 背包常驻栏 ==================== */
function renderLeftDock() {
  const dock = $("left-dock");
  const st = ui.state;
  const p = st?.profile;

  if (!p) {
    dock.innerHTML = `
      <div class="player-banner">
        <div class="rank-crest">--</div>
        <div class="player-banner-info">
          <div class="player-name-line">尚未登录官服</div>
          <div class="player-rank-line">请在右侧登录 4399 账号</div>
        </div>
      </div>
      <div class="char-stage">
        <div style="color:#8fa3bc;margin-bottom:80px;text-align:center;padding:0 16px;">
          登录后自动同步官服角色、5套背包与完整仓库装备
        </div>
      </div>
      <div class="dock-bottom-bar">
        <span style="color:#6e849e;font-size:11px;">4399 生死狙击 · 官服协议直连</span>
      </div>
    `;
    return;
  }

  const bag = activeBag();
  const ch = activeDisplayChar();
  const slots4 = (bag.slots || []).slice(0, 4);
  while (slots4.length < 4) slots4.push({ label: "槽位", item: null });
  const teamLabel = Number(p.clientTeam || 1) === 2 ? "风暴联盟" : "雷霆战警";

  dock.innerHTML = `
    <div class="player-banner">
      <div class="rank-crest">${p.lv}</div>
      <div class="player-banner-info">
        <div class="player-name-line">Lv:${p.lv} ${esc(p.playerName)}</div>
        <div class="player-rank-line">${esc(p.rankTitle)}${p.vipLv ? ` · VIP${p.vipLv}` : ""}</div>
      </div>
      <div class="banner-emblem" title="区服">${esc((st.serverName || "官服").slice(0, 4))}</div>
    </div>

    <div class="title-strip">${esc(p.teamName ? `战队：${p.teamName}` : (st.replayMode ? "本机离线回放" : `区服：${st.serverName || "官方大区"}`))}</div>

    <div class="char-stage">
      <div class="char-side-badge" id="dock-switch-faction" title="点击切换展示阵营（雷霆战警 / 风暴联盟）">
        <div class="char-side-icon">${teamLabel.slice(0, 1)}</div>
        <span>${teamLabel}</span>
      </div>
      <div class="char-figure-wrap">
        ${ch?.image
          ? `<img src="${esc(ch.image)}" alt="${esc(ch.name)}" style="max-height:192px;max-width:210px;object-fit:contain;filter:drop-shadow(0 8px 14px rgba(0,0,0,0.75));z-index:1;" />`
          : `<div style="height:150px;display:grid;place-items:center;color:#9db0c7;">${esc(ch?.name || "默认角色")}</div>`}
        <div class="char-pedestal"></div>
      </div>
      <div class="char-name-tag">${esc(ch?.name || "出战角色")}</div>
      <div class="char-btn-stack">
        <button class="ssjj-btn-blue" id="dock-bag-btn">${esc(bag.name)}</button>
        <button class="ssjj-btn-steel" id="dock-char-btn">角色选择</button>
      </div>
    </div>

    <div class="dock-action-row">
      <button class="dock-action-btn" id="dock-go-wh">⚙ 背包配置</button>
      <button class="dock-action-btn" id="dock-go-items">🎒 道具仓库</button>
    </div>

    <div class="dock-bag-tabs">
      <div class="bag-num-group">
        ${(st.bags || []).slice(0, 5).map((b) => `
          <button class="bag-num-btn ${b.index === ui.activeBagIndex ? "active" : ""}" data-dock-bag="${b.index}">
            ${b.index + 1}
          </button>
        `).join("")}
      </div>
      <button class="bag-fold-btn" id="dock-fold">${ui.bagCollapsed ? "展开背包 ▴" : "收起背包 ▾"}</button>
    </div>

    <div class="dock-bag-grid ${ui.bagCollapsed ? "collapsed" : ""}">
      ${slots4.map((s) => {
        const it = s.item;
        return `
          <div class="dock-weapon-cell" data-open-wh="1" title="${esc(it ? it.name : s.label)}">
            <div class="dock-weapon-name">${esc(it ? it.name : `${s.label} · 空`)}</div>
            <div style="display:flex;align-items:center;justify-content:center;height:22px;">
              ${it?.image ? `<img src="${esc(it.image)}" alt="" style="max-width:94%;max-height:22px;object-fit:contain;" />` : ""}
            </div>
            <div class="dock-weapon-foot">
              <span style="color:#8fa3bc;">${esc(s.label)}</span>
              ${it ? `<span class="perm-badge">${it.isPermanent ? "永久" : "限时"}</span>` : ""}
            </div>
          </div>
        `;
      }).join("")}
    </div>

    <div class="dock-bottom-bar">
      <button class="social-btn" id="dock-b-hall">🏠 大厅</button>
      <button class="social-btn" id="dock-b-rooms">⚔ 房间</button>
      <button class="social-btn" id="dock-b-wh">🎒 仓库</button>
      <button class="social-btn" id="dock-b-prof">◎ 档案</button>
    </div>
  `;

  dock.querySelectorAll("[data-dock-bag]").forEach((btn) => {
    btn.onclick = () => selectBag(Number(btn.dataset.dockBag));
  });
  dock.querySelector("#dock-fold").onclick = () => {
    ui.bagCollapsed = !ui.bagCollapsed;
    renderLeftDock();
  };
  dock.querySelector("#dock-switch-faction").onclick = async () => {
    if (!st.connected) return;
    const nextTeam = Number(p.clientTeam || 1) === 1 ? 2 : 1;
    try {
      const res = await api("/api/role/team", { method: "POST", body: JSON.stringify({ team: nextTeam }) });
      applyState(res.state);
      toast(`展示阵营已切换为：${nextTeam === 2 ? "风暴联盟" : "雷霆战警"}`);
    } catch (e) {
      toast(e.message, true);
    }
  };
  dock.querySelector("#dock-bag-btn").onclick = () => navigate("warehouse");
  dock.querySelector("#dock-go-wh").onclick = () => { ui.whMainTab = "weapons"; navigate("warehouse"); };
  dock.querySelector("#dock-go-items").onclick = () => { ui.whMainTab = "items"; ui.whPage = 1; navigate("warehouse"); };
  dock.querySelector("#dock-char-btn").onclick = () => { ui.whMainTab = "characters"; ui.whPage = 1; navigate("cosmetics"); };
  dock.querySelectorAll("[data-open-wh]").forEach((el) => { el.onclick = () => { ui.whMainTab = "weapons"; navigate("warehouse"); }; });
  dock.querySelector("#dock-b-hall").onclick = () => navigate("hall");
  dock.querySelector("#dock-b-rooms").onclick = () => navigate("rooms");
  dock.querySelector("#dock-b-wh").onclick = () => navigate("warehouse");
  dock.querySelector("#dock-b-prof").onclick = () => navigate("profile");
}

/* ==================== 顶栏与货币条 ==================== */
function renderTopAndCurrency() {
  const effectiveTab = isLoggedIn() ? ui.tab : "login";
  document.querySelectorAll(".top-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === effectiveTab);
  });

  const bar = $("currency-bar");
  const st = ui.state;
  const p = st?.profile;
  const inRoom = Boolean(st?.roomState?.inRoom);

  bar.innerHTML = `
    <div class="currency-left">
      ${inRoom
        ? `<button class="btn-return" id="bar-leave-room">↩ 退出房间</button>`
        : (effectiveTab !== "hall" && isLoggedIn()
            ? `<button class="btn-return" id="bar-back-hall">↩ 返回大厅</button>`
            : `<span class="micro-badge">本地微端</span>`)}
      <button class="ssjj-btn-steel" style="border-color:${st?.connected ? "#58d66c" : "#4c82c2"};color:${st?.connected ? "#58d66c" : "#b7dcff"};" id="bar-conn-btn">
        ${st?.connected ? `● ${esc(st.serverName)} 在线` : (st?.replayMode ? "● 离线回放预览" : "○ 未连接官服")}
      </button>
    </div>
    <div class="currency-right">
      <div class="coin-item">
        <span class="coin-icon coin-gp">GP</span>
        <span class="mono" style="color:#58d66c;">${p ? Number(p.gp || 0).toLocaleString() : "--"}</span>
      </div>
      <div class="coin-item">
        <span class="coin-icon coin-gold">G</span>
        <span class="mono" style="color:#f6d354;">${p ? Number(p.gold || 0).toLocaleString() : "--"}</span>
      </div>
      ${isLoggedIn()
        ? `<button class="btn-recharge" id="bar-quick-rooms">⚔ 进入频道对战</button>`
        : ""}
    </div>
  `;

  bar.querySelector("#bar-leave-room")?.addEventListener("click", leaveRoom);
  bar.querySelector("#bar-back-hall")?.addEventListener("click", () => navigate("hall"));
  bar.querySelector("#bar-conn-btn")?.addEventListener("click", () => navigate("login"));
  bar.querySelector("#bar-quick-rooms")?.addEventListener("click", () => navigate("rooms"));
}

/* ==================== 中间主舞台路由 ==================== */
function renderCenterStage() {
  const root = $("stage-content");
  if (!isLoggedIn() || ui.tab === "login") {
    renderLoginView(root);
    return;
  }
  // 若已在房间内且切换到大厅/房间页，直接展示 1:1 房间 8v8 准备界面
  if (ui.state?.roomState?.inRoom && ui.tab === "rooms") {
    renderRoom8v8View(root);
    return;
  }
  if (ui.tab === "hall") {
    renderHallPosters(root);
  } else if (ui.tab === "rooms") {
    renderRoomBrowser(root);
  } else if (ui.tab === "warehouse" || ui.tab === "cosmetics") {
    if (ui.tab === "cosmetics") ui.whMainTab = "characters";
    renderWarehouse1to1(root);
  } else {
    renderProfileView(root);
  }
}

/* ==================== 1. 游戏大厅 5 大模式海报 (1:1 lobby_preview_3) ==================== */
function renderHallPosters(root) {
  const pm = ui.state?.uiAssets?.posterMaps || {};
  const chCount = (ui.state?.channels || []).length;
  const inRoom = Boolean(ui.state?.roomState?.inRoom);
  const bg = (u) => u
    ? `background: linear-gradient(180deg, rgba(10,16,24,0.16) 0%, rgba(10,16,24,0.86) 100%), url('${esc(u)}') center/cover no-repeat;`
    : "";

  root.innerHTML = `
    ${inRoom ? `
      <div class="room-header-box" style="margin-bottom:8px;border-color:#f6d354;">
        <div>
          <strong style="color:#ffe26b;">当前已在房间 #${ui.state.roomState.room.roomDisplayId} · ${esc(ui.state.roomState.room.roomName)}</strong>
          <span style="color:#9db0c7;margin-left:8px;">${esc(ui.state.roomState.room.mapName)} · ${esc(ui.state.roomState.room.raceName)}</span>
        </div>
        <button class="btn-recharge" id="hall-return-room">返回房间准备大厅</button>
      </div>
    ` : ""}
    <div class="hall-poster-grid">
      <div class="hall-col">
        <div class="mode-poster poster-ent" style="${bg(pm.ent)}" data-go-mode="channel">
          <span class="poster-badge">${chCount} 个官方频道在线</span>
          <div class="poster-title">频道房间大厅</div>
          <div class="poster-sub">进入自由/新手/爆破/娱乐频道 · 查看全部 8v8 房间</div>
        </div>

        <div class="mode-poster poster-ladder" style="${bg(pm.ladder)}" data-go-mode="bomb">
          <span class="poster-badge">8v8 · 16人+2观战</span>
          <div class="poster-title">爆破竞技</div>
          <div class="poster-sub">经典爆破 · 沙漠Ⅱ / 火车站 / 核武基地</div>
        </div>

        <div class="mode-poster poster-gold" style="${bg(pm.var)}" data-go-mode="knife">
          <div class="poster-title">特殊刀狙战</div>
          <div class="poster-sub">刀战 · 狙击战 · 刀锋战士 · 大头英雄</div>
        </div>
      </div>

      <div class="hall-col">
        <div class="mode-poster poster-adv" style="${bg(pm.adv)}" data-go-mode="team">
          <span class="poster-badge">8v8 · 经典对抗</span>
          <div class="poster-title">团队竞技</div>
          <div class="poster-sub">经典团战 · 高速团战 · 冰雪堡垒 / 暴力街区</div>
        </div>

        <div class="mode-poster poster-classic" style="${bg(pm.classic)}" data-go-mode="variation">
          <div class="poster-ribbon">官服实时同步</div>
          <div class="poster-title">生化变异模式</div>
          <div class="poster-sub">变异战 · 终极变异 · 变异进化 · 躲猫猫</div>
        </div>
      </div>
    </div>
  `;

  root.querySelector("#hall-return-room")?.addEventListener("click", () => navigate("rooms"));
  root.querySelectorAll("[data-go-mode]").forEach((el) => {
    el.onclick = () => {
      ui.activeModeKey = el.dataset.goMode;
      navigate("rooms");
      loadRooms();
    };
  });
}

/* ==================== 2A. 房间对战列表（频道全部 + 全服跨频道按模式搜房） ==================== */
function renderRoomBrowser(root) {
  const modes = ui.state?.raceTypes || [];
  const channels = ui.state?.channels || [];
  const curCid = ui.selectedChannelId || ui.state?.currentChannelId || (channels[0]?.id || 0);
  const kw = ui.roomSearch.trim().toLowerCase();

  const filtered = ui.rooms.filter((r) => {
    if (!kw) return true;
    return (r.roomName || "").toLowerCase().includes(kw)
      || (r.mapName || "").toLowerCase().includes(kw)
      || (r.raceName || "").toLowerCase().includes(kw)
      || String(r.roomDisplayId).includes(kw);
  });

  root.innerHTML = `
    <div class="room-toolbar">
      <div style="display:flex;gap:6px;align-items:center;">
        <span style="color:#ffe26b;font-weight:700;">频道：</span>
        <select class="ssjj-select" id="rm-channel-sel" style="min-width:158px;">
          ${channels.length
            ? channels.map((c) => `
                <option value="${c.id}" ${c.id === curCid ? "selected" : ""}>
                  ${esc(c.name)} (${c.online}/${c.maxClient})
                </option>
              `).join("")
            : `<option value="0">自动频道</option>`}
        </select>
        <input class="ssjj-input" id="rm-kw" placeholder="搜房号 / 房名 / 地图…" value="${esc(ui.roomSearch)}" style="width:148px;" />
      </div>
      <div style="display:flex;gap:5px;">
        <button class="ssjj-btn-steel" id="rm-refresh">${ui.roomsLoading ? "刷新中…" : "↻ 刷新列表"}</button>
        <button class="ssjj-btn-blue" id="rm-quick-join">⚡ 快速加入</button>
        <button class="btn-recharge" id="rm-open-create">+ 创建房间</button>
      </div>
    </div>

    <div class="wh-sub-cats">
      ${modes.map((m) => `
        <button class="wh-sub-btn ${ui.activeModeKey === m.key ? "active" : ""}" data-mode-key="${esc(m.key)}">
          ${esc(m.name)}
        </button>
      `).join("")}
    </div>

    <div class="ssjj-table-wrap">
      <table class="ssjj-table">
        <thead>
          <tr>
            <th style="width:44px;">房号</th>
            <th>房间名称</th>
            <th style="width:94px;">地图</th>
            <th style="width:92px;">模式 / 规则</th>
            <th style="width:90px;">战斗位 / 观战</th>
            <th style="width:62px;">状态</th>
            <th style="width:52px;">操作</th>
          </tr>
        </thead>
        <tbody>
          ${filtered.length ? filtered.map((r) => {
            const stColor = r.statusKind === "waiting" ? "#58d66c" : (r.statusKind === "playing" ? "#57c8ff" : "#f5a623");
            const obsHtml = r.observerLimit > 0
              ? `<span class="obs-pill" title="支持 ${r.observerLimit} 个观战位">👁${r.observerNumber}/${r.observerLimit}</span>`
              : "";
            return `
              <tr data-dbl-join="${r.roomId}" data-enc="${r.isEncrypt ? 1 : 0}">
                <td class="mono" style="color:#9db0c7;">${String(r.roomDisplayId).padStart(3, "0")}</td>
                <td>
                  ${r.isEncrypt ? `<span title="密码房">🔒 </span>` : ""}
                  <strong class="room-name" title="${esc(r.roomName)}">${esc(r.roomName)}</strong>
                </td>
                <td>
                  <div style="display:flex;align-items:center;gap:5px;">
                    ${r.mapImage ? `<img src="${esc(r.mapImage)}" alt="" style="width:34px;height:19px;object-fit:cover;border:1px solid #384c66;" />` : ""}
                    <span class="room-map-name" title="${esc(r.mapName)}">${esc(r.mapName)}</span>
                  </div>
                </td>
                <td>
                  <div style="color:#ffe596;">${esc(r.raceName)}</div>
                </td>
                <td class="mono">
                  <strong style="color:${r.battleNumber >= r.gameLimitNumber ? "#f87171" : "#e6edf7"};">
                    ${r.battleNumber}/${r.gameLimitNumber}
                  </strong>
                  ${obsHtml}
                </td>
                <td style="color:${stColor};font-weight:700;">${esc(r.statusLabel)}</td>
                <td>
                  <button class="card-mini-btn" data-btn-join="${r.roomId}" data-enc="${r.isEncrypt ? 1 : 0}">加入</button>
                </td>
              </tr>
            `;
          }).join("") : `
            <tr>
              <td colspan="7" style="text-align:center;padding:42px;color:#8fa3bc;">
                ${ui.roomsLoading ? "正在从官服拉取实时房间数据…" : "当前筛选下暂无房间，可切换上方模式、更换频道或点击「创建房间」"}
              </td>
            </tr>
          `}
        </tbody>
      </table>
    </div>

    <div class="wh-pager-bar">
      <span>
        ${ui.activeModeKey === "channel"
          ? `当前频道：<strong style="color:#ffe26b;">${esc(ui.currentChannelName || "已选频道")}</strong>（双击任意行可直接加入）`
          : `全服跨频道搜索：<strong style="color:#57c8ff;">${esc(modes.find((x) => x.key === ui.activeModeKey)?.name || "")}</strong>`}
      </span>
      <span class="mono">共 ${filtered.length} 个官服实时房间</span>
    </div>
  `;

  root.querySelector("#rm-channel-sel").onchange = (e) => {
    ui.selectedChannelId = Number(e.target.value || 0);
    ui.activeModeKey = "channel";
    loadRooms();
  };
  root.querySelector("#rm-kw").oninput = (e) => {
    ui.roomSearch = e.target.value;
    if (!e.isComposing) refreshSearchResults(root, renderRoomBrowser, ".ssjj-table-wrap");
  };
  root.querySelector("#rm-kw").oncompositionend = (e) => {
    ui.roomSearch = e.target.value;
    refreshSearchResults(root, renderRoomBrowser, ".ssjj-table-wrap");
  };
  root.querySelector("#rm-refresh").onclick = () => loadRooms();
  root.querySelector("#rm-quick-join").onclick = () => {
    const open = filtered.find((r) => !r.isEncrypt && r.battleNumber < r.gameLimitNumber && r.isJoin);
    if (!open) return toast("当前列表没有可直接加入的空余无密码房间", true);
    joinRoom(open.roomId, false);
  };
  root.querySelector("#rm-open-create").onclick = openCreateRoomModal;

  root.querySelectorAll("[data-mode-key]").forEach((btn) => {
    btn.onclick = () => {
      ui.activeModeKey = btn.dataset.modeKey;
      loadRooms();
    };
  });
  root.querySelectorAll("[data-btn-join]").forEach((btn) => {
    btn.onclick = (e) => {
      e.stopPropagation();
      joinRoom(Number(btn.dataset.btnJoin), btn.dataset.enc === "1");
    };
  });
  root.querySelectorAll("tr[data-dbl-join]").forEach((tr) => {
    tr.ondblclick = () => joinRoom(Number(tr.dataset.dblJoin), tr.dataset.enc === "1");
  });
}

/* ==================== 2B. 1:1 房间内 8v8 双阵营 + 2观战席视图 ==================== */
function renderRoom8v8View(root) {
  const rs = ui.state?.roomState;
  const r = rs?.room;
  if (!r) return;

  const users = rs.users || [];
  const ctUsers = users.filter((u) => !u.observerFlag && u.team === 1);
  const tUsers = users.filter((u) => !u.observerFlag && u.team === 2);
  const obsUsers = users.filter((u) => u.observerFlag);
  const selfUser = users.find((u) => u.isSelf);

  const perSide = Math.max(4, Math.min(8, Math.ceil((r.gameLimitNumber || 16) / 2)));
  const obsSlotsCount = Math.max(r.observerFlag ? 2 : 0, r.observerLimit || 0, obsUsers.length);

  // 主操作按钮文案严格对齐 RoomMediator.as
  let mainActionLabel = "准备";
  if (selfUser?.isOwner) {
    mainActionLabel = "开始游戏";
  } else if (r.status === 2) {
    mainActionLabel = "中途加入战斗";
  } else if (selfUser?.ready) {
    mainActionLabel = "取消准备";
  }

  const renderSlot = (u, idx, campTeam) => {
    if (!u) {
      return `
        <div class="camp-slot empty" data-switch-camp="${campTeam}" title="点击切换到此阵营">
          <span class="slot-idx">${idx + 1}</span>
          <span>空位 · 点击换边</span>
          <span></span>
        </div>
      `;
    }
    let stateHtml = `<span class="state-tag state-wait">等待中</span>`;
    if (u.inGame) stateHtml = `<span class="state-tag state-ingame">战斗中</span>`;
    else if (u.isOwner) stateHtml = `<span class="owner-tag">房主</span>`;
    else if (u.ready) stateHtml = `<span class="state-tag state-ready">已准备</span>`;

    return `
      <div class="camp-slot ${u.isSelf ? "self" : ""}">
        <span class="slot-idx">${idx + 1}</span>
        <div class="slot-user">
          ${u.vipLv ? `<span class="vip-tag">V${u.vipLv}</span>` : ""}
          <span class="mono" style="color:#9db0c7;font-size:10.5px;">Lv.${u.lv}</span>
          <strong style="color:${u.isSelf ? "#ffe76b" : "#f0f6ff"};">${esc(u.playerName)}</strong>
          ${u.clanName ? `<span style="color:#7fb5ff;font-size:10px;">[${esc(u.clanName)}]</span>` : ""}
        </div>
        ${stateHtml}
      </div>
    `;
  };

  const ctHtml = Array.from({ length: perSide }, (_, i) => renderSlot(ctUsers[i], i, 1)).join("");
  const tHtml = Array.from({ length: perSide }, (_, i) => renderSlot(tUsers[i], i, 2)).join("");

  root.innerHTML = `
    <div class="room-header-box">
      <div style="display:flex;align-items:center;gap:10px;min-width:0;">
        ${r.mapImage
          ? `<img class="room-map-thumb" src="${esc(r.mapImage)}" alt="${esc(r.mapName)}" />`
          : `<div class="room-map-thumb" style="display:grid;place-items:center;color:#8fa3bc;font-size:11px;">${esc(r.mapName)}</div>`}
        <div style="min-width:0;">
          <div style="font-size:13.5px;font-weight:900;color:#ffe26b;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
            [${String(r.roomDisplayId).padStart(3, "0")}房] ${esc(r.roomName)}
          </div>
          <div style="color:#cbd8e8;font-size:11.5px;margin-top:2px;">
            地图：<strong style="color:#57c8ff;">${esc(r.mapName)}</strong> ·
            模式：<strong style="color:#ffe596;">${esc(r.raceName)}</strong> (${esc(r.ruleText)})
          </div>
          <div style="color:#9db0c7;font-size:11px;margin-top:2px;">
            战斗人数：<strong class="mono" style="color:#fff;">${ctUsers.length + tUsers.length}/${r.gameLimitNumber}</strong>
            ${obsSlotsCount > 0 ? ` · 观战席：<strong class="mono" style="color:#7dd3fc;">${obsUsers.length}/${obsSlotsCount}</strong>` : " · 无观战位"}
            · 状态：<strong style="color:${r.status === 0 ? "#58d66c" : "#57c8ff"};">${esc(r.statusLabel)}</strong>
          </div>
        </div>
      </div>

      <div style="display:flex;flex-direction:column;gap:5px;flex-shrink:0;align-items:flex-end;">
        <div style="display:flex;gap:5px;">
          ${obsSlotsCount > 0
            ? `<button class="ssjj-btn-steel" id="rm-to-obs" ${selfUser?.observerFlag ? "disabled" : ""}>👁 进入观战</button>`
            : ""}
          <button class="ssjj-btn-steel" id="rm-leave-btn">退出房间</button>
        </div>
        <button class="btn-recharge" style="height:30px;padding:0 22px;font-size:13.5px;" id="rm-start-btn">
          ${mainActionLabel}
        </button>
      </div>
    </div>

    <div class="room-8v8-grid">
      <section class="camp-panel ct">
        <div class="camp-head">
          <span style="color:#57c8ff;">雷霆战警 (${ctUsers.length}/${perSide})</span>
          <button class="card-mini-btn" id="rm-join-ct" ${(!selfUser?.observerFlag && selfUser?.team === 1) ? "disabled" : ""}>加入雷霆</button>
        </div>
        <div class="camp-slots">${ctHtml}</div>
      </section>

      <section class="camp-panel t">
        <div class="camp-head">
          <span style="color:#f5a623;">风暴联盟 (${tUsers.length}/${perSide})</span>
          <button class="card-mini-btn" id="rm-join-t" ${(!selfUser?.observerFlag && selfUser?.team === 2) ? "disabled" : ""}>加入风暴</button>
        </div>
        <div class="camp-slots">${tHtml}</div>
      </section>
    </div>

    ${obsSlotsCount > 0 ? `
      <div class="observer-bar">
        <strong style="color:#7dd3fc;font-size:11.5px;flex-shrink:0;">👁 观战席 (${obsUsers.length}/${obsSlotsCount})：</strong>
        <div class="observer-slots">
          ${Array.from({ length: Math.min(4, Math.max(2, obsSlotsCount)) }, (_, idx) => {
            const ou = obsUsers[idx];
            return ou
              ? `<div class="obs-slot"><span>${esc(ou.playerName)} (Lv.${ou.lv})</span><span style="color:#7dd3fc;">观战中</span></div>`
              : `<div class="obs-slot empty" data-click-obs="1"><span>观战位 ${idx + 1}（空）</span><span>点击入座</span></div>`;
          }).join("")}
        </div>
      </div>
    ` : ""}
  `;

  root.querySelector("#rm-leave-btn").onclick = leaveRoom;
  root.querySelector("#rm-join-ct").onclick = () => switchCamp(1);
  root.querySelector("#rm-join-t").onclick = () => switchCamp(2);
  root.querySelectorAll("[data-switch-camp]").forEach((el) => {
    el.onclick = () => switchCamp(Number(el.dataset.switchCamp));
  });
  root.querySelector("#rm-to-obs")?.addEventListener("click", switchObserver);
  root.querySelectorAll("[data-click-obs]").forEach((el) => { el.onclick = switchObserver; });
  root.querySelector("#rm-start-btn").onclick = startOrReadyBattle;
}

/* ==================== 3. 1:1 个人仓库 (2x4 红金武器卡 + 5背包槽位) ==================== */
function renderWarehouse1to1(root) {
  const st = ui.state;
  const bag = activeBag();
  const bagSlots = bag.slots || [];
  const kw = ui.whSearch.trim().toLowerCase();

  let list = [];
  if (ui.whMainTab === "characters") {
    list = (st.characters || []).filter((c) => !kw || (c.name || "").toLowerCase().includes(kw) || String(c.id).includes(kw));
  } else if (ui.whMainTab === "items") {
    list = (st.warehouse || []).filter((it) => it.category === "items" && (!kw || (it.name || "").toLowerCase().includes(kw) || String(it.tid).includes(kw)));
  } else {
    list = (st.warehouse || []).filter((it) => {
      if (it.category !== "weapons") return false;
      if (ui.whSubCat !== "全部" && !(it.slotLabel || "").includes(ui.whSubCat.replace("武器", ""))) return false;
      if (ui.whRarity === "收藏武器" && !it.favorite) return false;
      if (ui.whRarity !== "全部" && ui.whRarity !== "收藏武器" && it.quality !== ui.whRarity) return false;
      if (kw && !(it.name || "").toLowerCase().includes(kw) && !String(it.tid).includes(kw)) return false;
      return true;
    });
  }

  const totalPages = Math.max(1, Math.ceil(list.length / WH_PAGE_SIZE));
  if (ui.whPage > totalPages) ui.whPage = totalPages;
  if (ui.whPage < 1) ui.whPage = 1;
  const pageSlice = list.slice((ui.whPage - 1) * WH_PAGE_SIZE, ui.whPage * WH_PAGE_SIZE);

  const cardsHtml = pageSlice.map((it) => {
    if (ui.whMainTab === "characters") {
      const p = st.profile || {};
      const selected = Number(it.id) === Number(p.selectedAvatarCTId)
        || Number(it.id) === Number(p.selectedAvatarTId);
      return `
        <div class="ssjj-weapon-card rarity-hero">
          <div class="card-top-row">
            <span class="card-title-name">${esc(it.name)}</span>
            <span class="perm-badge">${esc(it.faction || "角色")}</span>
          </div>
          <div class="card-mid-art">
            ${it.image ? `<img src="${esc(it.image)}" alt="${esc(it.name)}" loading="lazy" style="max-height:66px;max-width:88%;object-fit:contain;" />` : `<span style="color:#8fa3bc;">#${it.id}</span>`}
          </div>
          <div class="card-bottom-row">
            <span class="mono" style="font-size:10px;color:#9db0c7;">ID:${it.id}</span>
            <button class="card-mini-btn ${selected ? "equipped" : ""}" data-avatar-id="${it.id}"
              ${selected || !st.connected ? "disabled" : ""}>${selected ? "当前角色" : "使用"}</button>
          </div>
        </div>
      `;
    }

    const eq = Array.isArray(it.equippedBags) && it.equippedBags.includes(ui.activeBagIndex);
    const bgStyle = it.bgUrl ? `background: url('${esc(it.bgUrl)}') center/cover no-repeat;` : "";
    return `
      <div class="ssjj-weapon-card rarity-${esc(it.rarity || "standard")} ${eq ? "is-equipped" : ""}" style="${bgStyle}">
        <div class="card-top-row">
          <span class="card-title-name" title="${esc(it.name)}">${esc(it.name)}</span>
          ${permBadgeHtml(it.isPermanent)}
        </div>
        <div class="card-mid-art">
          ${it.image
            ? `<img src="${esc(it.image)}" alt="${esc(it.name)}" loading="lazy" style="max-width:90%;max-height:58px;object-fit:contain;filter:drop-shadow(0 3px 6px rgba(0,0,0,0.78));" />`
            : `<span style="color:#9db0c7;font-size:11px;">#${it.tid}</span>`}
        </div>
        <div class="card-bottom-row">
          <span style="font-size:10.5px;color:#ffe596;text-shadow:0 1px 2px #000;">
            ${esc(it.quality || "其它品质")} · ${esc(it.slotLabel)}
          </span>
          ${ui.whMainTab === "weapons" ? `
            <button class="card-mini-btn ${eq ? "equipped" : ""}" data-equip-sid="${esc(it.storageId)}" ${eq ? "disabled" : ""}>
              ${eq ? "已装备" : "装备"}
            </button>
          ` : `<span class="mono" style="font-size:10.5px;color:#58d66c;">x${it.count || 1}</span>`}
        </div>
      </div>
    `;
  }).join("");

  root.innerHTML = `
    <div class="wh-shell">
      <section class="wh-left-bag">
        <div class="wh-tactical-bar">竞技背包 · ${esc(bag.name)}</div>
        <div class="bag-num-group" style="justify-content:space-between;margin-bottom:4px;">
          ${(st.bags || []).slice(0, 5).map((b) => `
            <button class="bag-num-btn ${b.index === ui.activeBagIndex ? "active" : ""}" style="flex:1;" data-wh-bag="${b.index}">
              ${b.index + 1}
            </button>
          `).join("")}
        </div>
        <div class="wh-bag-slots">
          ${bagSlots.map((s) => {
            const w = s.item;
            return `
              <div class="wh-slot-card">
                <div class="wh-slot-head">
                  <span style="color:#f6d354;font-weight:700;">${esc(w?.quality || "")}</span>
                  <span>${esc(s.label)}</span>
                </div>
                <div style="display:flex;align-items:center;justify-content:center;height:38px;">
                  ${w?.image
                    ? `<img src="${esc(w.image)}" alt="" style="max-width:92%;max-height:36px;object-fit:contain;" />`
                    : `<span style="color:#52647d;font-size:11px;">空槽位</span>`}
                </div>
                <div class="wh-slot-foot">
                  <span class="wh-slot-name" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:116px;">
                    ${esc(w ? w.name : "未装备")}
                  </span>
                  ${w ? `<button class="btn-unequip" data-unequip-sid="${esc(w.storageId)}">卸下</button>` : ""}
                </div>
              </div>
            `;
          }).join("")}
        </div>
      </section>

      <section class="wh-right-main">
        <div class="wh-top-cats">
          <button class="wh-cat-btn ${ui.whMainTab === "weapons" ? "active" : ""}" data-wh-tab="weapons">武器</button>
          <button class="wh-cat-btn ${ui.whMainTab === "characters" ? "active" : ""}" data-wh-tab="characters">角色</button>
          <button class="wh-cat-btn ${ui.whMainTab === "items" ? "active" : ""}" data-wh-tab="items">道具</button>
          <button class="wh-cat-btn" id="wh-reset" title="重置筛选">↺</button>
        </div>

        <div class="wh-sub-cats">
          ${ui.whMainTab === "weapons"
            ? ["全部", "主武器", "副武器", "近战武器", "投掷武器", "战术武器"].map((c) => `
                <button class="wh-sub-btn ${ui.whSubCat === c ? "active" : ""}" data-wh-sub="${c}">${c}</button>
              `).join("")
            : ui.whMainTab === "characters"
              ? `<span style="color:#9db0c7;font-size:11px;">角色背包</span>
                 ${Array.from({length: st.profile?.avatarBagCount || 0}, (_, i) => `
                   <button class="wh-sub-btn ${i === st.profile?.selectedAvatarBagIndex ? "active" : ""}"
                     data-avatar-bag="${i}" ${!st.connected ? "disabled" : ""}>${i + 1}</button>
                 `).join("")}`
              : `<span style="color:#9db0c7;font-size:11px;">官服实时仓库 · 支持键盘 ← / → 快速翻页</span>`}
          <input class="ssjj-input" id="wh-search" placeholder="搜索名称 / ID…" value="${esc(ui.whSearch)}" style="margin-left:auto;width:128px;" />
        </div>

        <div class="wh-card-grid">
          ${cardsHtml || `<div style="grid-column:1/-1;display:grid;place-items:center;color:#8fa3bc;">没有匹配的仓库物品</div>`}
        </div>

        <div class="wh-pager-bar">
          <div style="display:flex;align-items:center;gap:6px;">
            <button class="card-mini-btn" id="wh-prev" ${ui.whPage <= 1 ? "disabled" : ""}>&lt;&lt;&lt;</button>
            <span class="mono">${ui.whPage} / ${totalPages}</span>
            <button class="card-mini-btn" id="wh-next" ${ui.whPage >= totalPages ? "disabled" : ""}>&gt;&gt;&gt;</button>
          </div>
          <div style="display:flex;align-items:center;gap:6px;">
            ${ui.whMainTab === "weapons" ? `
              <select class="ssjj-select" id="wh-rarity">
                ${["全部", "传说品质", "黄金（NEW）", "黄金品质", "英雄品质", "卓越品质", "其它品质", "收藏武器"].map((q) => `
                  <option value="${q}" ${ui.whRarity === q ? "selected" : ""}>${q === "全部" ? "全部品质" : q}</option>
                `).join("")}
              </select>
            ` : ""}
            <span class="mono">共 ${list.length} 件</span>
          </div>
        </div>
      </section>
    </div>
  `;

  root.querySelectorAll("[data-wh-bag]").forEach((b) => { b.onclick = () => selectBag(Number(b.dataset.whBag)); });
  root.querySelectorAll("[data-wh-tab]").forEach((b) => {
    b.onclick = () => {
      ui.whMainTab = b.dataset.whTab;
      ui.tab = ui.whMainTab === "characters" ? "cosmetics" : "warehouse";
      ui.whPage = 1;
      renderAll();
    };
  });
  root.querySelectorAll("[data-wh-sub]").forEach((b) => {
    b.onclick = () => { ui.whSubCat = b.dataset.whSub; ui.whPage = 1; renderCenterStage(); };
  });
  root.querySelector("#wh-reset").onclick = () => {
    ui.whSubCat = "全部"; ui.whRarity = "全部"; ui.whSearch = ""; ui.whPage = 1;
    renderCenterStage();
  };
  root.querySelector("#wh-search").oninput = (e) => {
    ui.whSearch = e.target.value; ui.whPage = 1;
    if (!e.isComposing) refreshSearchResults(root, renderWarehouse1to1, ".wh-card-grid");
  };
  root.querySelector("#wh-search").oncompositionend = (e) => {
    ui.whSearch = e.target.value; ui.whPage = 1;
    refreshSearchResults(root, renderWarehouse1to1, ".wh-card-grid");
  };
  root.querySelector("#wh-rarity")?.addEventListener("change", (e) => {
    ui.whRarity = e.target.value; ui.whPage = 1; renderCenterStage();
  });
  root.querySelector("#wh-prev").onclick = () => { if (ui.whPage > 1) { ui.whPage--; renderCenterStage(); } };
  root.querySelector("#wh-next").onclick = () => { if (ui.whPage < totalPages) { ui.whPage++; renderCenterStage(); } };
  root.querySelectorAll("[data-equip-sid]").forEach((b) => { b.onclick = () => equipItem(b.dataset.equipSid); });
  root.querySelectorAll("[data-unequip-sid]").forEach((b) => { b.onclick = () => unequipItem(b.dataset.unequipSid); });
  root.querySelectorAll("[data-avatar-bag]").forEach((b) => {
    b.onclick = () => selectAvatarBag(Number(b.dataset.avatarBag));
  });
  root.querySelectorAll("[data-avatar-id]").forEach((b) => {
    b.onclick = () => equipAvatar(Number(b.dataset.avatarId));
  });
}

/* ==================== 4. 个人档案页 ==================== */
function renderProfileView(root) {
  const st = ui.state;
  const p = st?.profile || {};
  const stats = st?.stats || {};
  root.innerHTML = `
    <div class="room-header-box">
      <div>
        <div style="font-size:15px;font-weight:900;color:#ffe26b;">${esc(p.playerName)} · ${esc(p.rankTitle)}</div>
        <div style="color:#9db0c7;font-size:11.5px;margin-top:3px;">
          账号：${esc(p.username)} · 角色ID：<span class="mono">${p.characterId}</span> · 区服：${esc(st.serverName)}
        </div>
      </div>
      <button class="ssjj-btn-blue" id="prof-go-wh">管理个人仓库</button>
    </div>

    <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:4px;">
      ${[
        ["军衔等级", `Lv.${p.lv} (${p.rankTitle})`],
        ["VIP 等级", `VIP ${p.vipLv}`],
        ["总经验值", Number(p.exp || 0).toLocaleString()],
        ["GP 货币", Number(p.gp || 0).toLocaleString()],
        ["金币余额", Number(p.gold || 0).toLocaleString()],
        ["所属战队", p.teamName || "未加入战队"],
        ["官服武器数", `${stats.weaponCount || 0} 把`],
        ["已拥有角色", `${stats.characterCount || 0} 名`],
        ["仓库总藏品", `${stats.warehouseCount || 0} 件`],
      ].map(([k, v]) => `
        <div style="background:#131c29;border:1px solid #2d3e54;padding:12px;">
          <div style="color:#8fa3bc;font-size:11px;">${esc(k)}</div>
          <div style="color:#f8fafc;font-size:15px;font-weight:800;margin-top:4px;">${esc(v)}</div>
        </div>
      `).join("")}
    </div>

    <div style="margin-top:auto;background:#121a26;border:1px solid #2a3a4e;padding:10px;display:flex;justify-content:space-between;align-items:center;">
      <span style="color:#9db0c7;">本机官方 Unity 战斗端：<strong style="color:${st.battleExeFound ? "#58d66c" : "#f5a623"};">${esc(st.battleExePath || "未检测到")}</strong></span>
      <span class="mono" style="color:#57c8ff;">Stage-1 + BootConfigData 直连就绪</span>
    </div>
  `;
  root.querySelector("#prof-go-wh").onclick = () => navigate("warehouse");
}

/* ==================== 5. 官服账号登录 / 切换页 ==================== */
function renderLoginView(root) {
  const st = ui.state || {};
  const servers = st.servers || [];
  root.innerHTML = `
    <div style="flex:1;display:grid;place-items:center;">
      <div style="width:450px;background:#141e2d;border:1.5px solid #4c6687;padding:18px 20px;box-shadow:0 16px 44px rgba(0,0,0,0.7);">
        <div style="font-size:15px;font-weight:900;color:#ffe26b;margin-bottom:4px;">
          4399 生死狙击 · 官服协议直连登录
        </div>
        <div style="color:#9db0c7;font-size:11.5px;margin-bottom:14px;line-height:1.5;">
          实时读取官服个人仓库、5套背包、25个频道与全部8v8房间；开始战斗自动拉起本机对应大区官方 Unity 战斗端进入对局。
        </div>

        <div class="form-row">
          <span>4399 账号</span>
          <input class="ssjj-input" id="lg-user" value="${esc(st.savedUsername || "")}" placeholder="输入 4399 账号" />
        </div>
        <div class="form-row">
          <span>登录密码</span>
          <input class="ssjj-input" id="lg-pass" type="password" placeholder="输入登录密码" />
        </div>
        <div class="form-row">
          <span>选择大区</span>
          <select class="ssjj-select" id="lg-sid">
            ${servers.map((s) => `
              <option value="${s.sid}" ${s.name === st.savedServer ? "selected" : ""}>${esc(s.name)} (sid=${s.sid})</option>
            `).join("")}
          </select>
        </div>

        <div style="display:flex;gap:8px;margin-top:14px;">
          <button class="btn-recharge" style="flex:1;height:30px;" id="lg-submit">登录官服大厅</button>
          <button class="ssjj-btn-blue" style="flex:1;height:30px;" id="lg-saved">用工具箱已存账号直连</button>
        </div>
        ${st.connected ? `
          <div style="margin-top:10px;display:flex;justify-content:space-between;align-items:center;">
            <span style="color:#58d66c;">当前已在线：${esc(st.serverName)} (${esc(st.profile?.playerName || "")})</span>
            <button class="ssjj-btn-steel" id="lg-logout">断开当前连接</button>
          </div>
        ` : ""}
        <div id="lg-msg" style="margin-top:10px;min-height:18px;font-size:11.5px;color:${st.lastError ? "#f87171" : "#57c8ff"};">
          ${esc(st.lastError || st.statusMessage || "")}
        </div>
      </div>
    </div>
  `;

  root.querySelector("#lg-submit").onclick = async () => {
    const username = root.querySelector("#lg-user").value.trim();
    const password = root.querySelector("#lg-pass").value;
    const sid = Number(root.querySelector("#lg-sid").value || 5);
    const serverName = root.querySelector("#lg-sid").selectedOptions[0]?.textContent?.split(" (")[0] || "";
    const msg = root.querySelector("#lg-msg");
    msg.style.color = "#57c8ff";
    msg.textContent = `正在握手 4399 官服 (${serverName})…`;
    try {
      const res = await api("/api/login", {
        method: "POST",
        body: JSON.stringify({ username, password, sid, serverName }),
      });
      ui.tab = "hall";
      applyState(res.state);
      toast(`已连接 ${serverName}`);
    } catch (e) {
      msg.style.color = "#f87171";
      msg.textContent = e.message;
    }
  };

  root.querySelector("#lg-saved").onclick = async () => {
    const msg = root.querySelector("#lg-msg");
    msg.style.color = "#57c8ff";
    msg.textContent = "正在读取工具箱 DPAPI 账号并直连官服…";
    try {
      const res = await api("/api/login", { method: "POST", body: JSON.stringify({ useSaved: true }) });
      ui.tab = "hall";
      applyState(res.state);
      toast("一键直连官服成功");
    } catch (e) {
      msg.style.color = "#f87171";
      msg.textContent = e.message;
    }
  };

  root.querySelector("#lg-logout")?.addEventListener("click", async () => {
    stopRoomPolling();
    const res = await api("/api/logout", { method: "POST" });
    ui.rooms = [];
    applyState(res.state);
  });
}

/* ==================== 创建房间弹窗 ==================== */
function openCreateRoomModal() {
  if (!ui.state?.connected) return toast("请先登录官服", true);
  const maps = ui.state.popularMaps || [];
  showModal(`
    <div class="modal-title">
      <span>创建官服对战房间</span>
      <button class="card-mini-btn" id="md-close">✕</button>
    </div>
    <div class="form-row">
      <span>房间名称</span>
      <input class="ssjj-input" id="cr-name" value="生死狙击，来战个痛快！" />
    </div>
    <div class="form-row">
      <span>游戏模式</span>
      <select class="ssjj-select" id="cr-mode">
        <option value="3:0">经典团战 (8v8 · 16人)</option>
        <option value="2:0">爆破战 (8v8 · 16人)</option>
        <option value="4:41">刀战 (8v8 · 16人)</option>
        <option value="4:42">狙击战 (8v8 · 16人)</option>
        <option value="5:0">个人战 (16人)</option>
        <option value="6:0">变异战 (16人)</option>
        <option value="14:0">终极变异 (16人)</option>
        <option value="19:0">大头英雄 (8v8 · 16人)</option>
      </select>
    </div>
    <div class="form-row">
      <span>选择地图</span>
      <select class="ssjj-select" id="cr-map">
        ${maps.map((m) => `<option value="${m.id}">${esc(m.name)} (ID:${m.id})</option>`).join("")}
      </select>
    </div>
    <div class="form-row">
      <span>战斗人数</span>
      <select class="ssjj-select" id="cr-limit">
        <option value="16" selected>16 人 (8 v 8 标准)</option>
        <option value="12">12 人 (6 v 6)</option>
        <option value="10">10 人 (5 v 5)</option>
        <option value="8">8 人 (4 v 4)</option>
      </select>
    </div>
    <div class="form-row">
      <span>观战席位</span>
      <label style="display:flex;align-items:center;gap:6px;cursor:pointer;">
        <input type="checkbox" id="cr-obs" checked />
        <span>开启 2 个观战位（总席位 16+2）</span>
      </label>
    </div>
    <div class="form-row">
      <span>房间密码</span>
      <input class="ssjj-input" id="cr-pwd" placeholder="留空为公开房间" />
    </div>
    <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:12px;">
      <button class="ssjj-btn-steel" id="cr-cancel">取消</button>
      <button class="btn-recharge" id="cr-go">立即创建</button>
    </div>
  `, (modal) => {
    modal.querySelector("#md-close").onclick = closeModal;
    modal.querySelector("#cr-cancel").onclick = closeModal;
    modal.querySelector("#cr-go").onclick = async () => {
      const [rt, srt] = modal.querySelector("#cr-mode").value.split(":").map(Number);
      const body = {
        roomName: modal.querySelector("#cr-name").value.trim(),
        raceType: rt,
        subRaceType: srt,
        sceneId: Number(modal.querySelector("#cr-map").value || 12),
        gameLimit: Number(modal.querySelector("#cr-limit").value || 16),
        observerFlag: modal.querySelector("#cr-obs").checked,
        password: modal.querySelector("#cr-pwd").value,
        ruleType: rt === 2 ? 2 : 1,
        ruleValue: rt === 2 ? 9 : 150,
        channelId: ui.selectedChannelId || 0,
      };
      try {
        const res = await api("/api/room/create", { method: "POST", body: JSON.stringify(body) });
        closeModal();
        ui.state.roomState = res.roomState;
        ui.tab = "rooms";
        renderAll();
        startRoomPolling();
        toast("房间创建成功");
      } catch (e) {
        toast(e.message, true);
      }
    };
  });
}

/* ==================== 官服交互动作 ==================== */
async function selectBag(idx) {
  ui.activeBagIndex = idx;
  if (!ui.state?.connected) {
    renderAll();
    return;
  }
  try {
    const res = await api("/api/bag/select", { method: "POST", body: JSON.stringify({ bagIndex: idx }) });
    applyState(res.state);
    toast(`已切换至 配置 ${idx + 1}`);
  } catch (e) {
    toast(e.message, true);
  }
}

async function equipItem(storageId) {
  if (!ui.state?.connected) return toast("离线预览模式不可修改装备", true);
  try {
    const res = await api("/api/bag/equip", {
      method: "POST",
      body: JSON.stringify({ bagIndex: ui.activeBagIndex, storageId }),
    });
    applyState(res.state);
    toast(`已装备至 配置 ${ui.activeBagIndex + 1}`);
  } catch (e) {
    toast(e.message, true);
  }
}

async function unequipItem(storageId) {
  if (!ui.state?.connected) return toast("离线预览模式不可修改装备", true);
  try {
    const res = await api("/api/bag/unequip", {
      method: "POST",
      body: JSON.stringify({ bagIndex: ui.activeBagIndex, storageId }),
    });
    applyState(res.state);
    toast("已卸下装备");
  } catch (e) {
    toast(e.message, true);
  }
}

async function selectAvatarBag(bagIndex) {
  if (!ui.state?.connected) return;
  try {
    const res = await api("/api/avatar/bag", {
      method: "POST", body: JSON.stringify({bagIndex}),
    });
    applyState(res.state);
    toast(`已切换角色背包 ${bagIndex + 1}`);
  } catch (e) {
    toast(e.message, true);
  }
}

async function equipAvatar(avatarId) {
  if (!ui.state?.connected) return;
  try {
    const res = await api("/api/avatar/equip", {
      method: "POST",
      body: JSON.stringify({
        bagIndex: Number(ui.state.profile?.selectedAvatarBagIndex || 0), avatarId,
      }),
    });
    applyState(res.state);
    toast("角色已装备到当前角色背包");
  } catch (e) {
    toast(e.message, true);
  }
}

async function loadRooms() {
  if (!ui.state?.connected) return;
  const modes = ui.state.raceTypes || [];
  const m = modes.find((x) => x.key === ui.activeModeKey) || modes[0] || { raceType: 0, subRaceType: 0 };
  ui.roomsLoading = true;
  if (ui.tab === "rooms" && !ui.state.roomState?.inRoom) renderCenterStage();
  try {
    const qs = new URLSearchParams({
      raceType: String(m.raceType || 0),
      subRaceType: String(m.subRaceType || 0),
      channelId: String(ui.selectedChannelId || 0),
    });
    const res = await api(`/api/rooms?${qs.toString()}`);
    ui.rooms = res.rooms || [];
    if (res.channelId) ui.selectedChannelId = res.channelId;
    if (res.channelName) ui.currentChannelName = res.channelName;
    setHud(`官服在线 · ${ui.currentChannelName || ui.state.serverName} · 房间 ${ui.rooms.length}`);
  } catch (e) {
    toast(`获取房间失败：${e.message}`, true);
  } finally {
    ui.roomsLoading = false;
    if (ui.tab === "rooms" && !ui.state.roomState?.inRoom) renderCenterStage();
  }
}

async function joinRoom(roomId, isEncrypted) {
  let password = "";
  if (isEncrypted) {
    password = window.prompt("该房间设有密码，请输入：", "") ?? "";
  }
  try {
    const res = await api("/api/room/join", {
      method: "POST",
      body: JSON.stringify({ roomId, password }),
    });
    ui.state.roomState = res.roomState;
    ui.tab = "rooms";
    renderAll();
    startRoomPolling();
    toast("已进入房间");
  } catch (e) {
    toast(`加入房间失败：${e.message}`, true);
  }
}

async function leaveRoom() {
  stopRoomPolling();
  try {
    const res = await api("/api/room/leave", { method: "POST" });
    ui.state.roomState = res.roomState;
    renderAll();
    loadRooms();
  } catch (e) {
    toast(e.message, true);
  }
}

async function switchCamp(team) {
  try {
    const res = await api("/api/room/team", { method: "POST", body: JSON.stringify({ team }) });
    ui.state.roomState = res.roomState;
    renderCenterStage();
  } catch (e) {
    toast(e.message, true);
  }
}

async function switchObserver() {
  try {
    const res = await api("/api/room/observer", { method: "POST", body: "{}" });
    ui.state.roomState = res.roomState;
    renderCenterStage();
  } catch (e) {
    toast(e.message, true);
  }
}

async function startOrReadyBattle() {
  const btn = $("rm-start-btn");
  if (btn) btn.disabled = true;
  try {
    const res = await api("/api/room/start", { method: "POST", body: "{}" });
    ui.state.roomState = res.roomState;
    renderCenterStage();
    if (res.battle && res.battle.ok) {
      toast(`已拉起官方战斗端 (PID=${res.battle.pid})，正在进图…`);
    } else if (res.result?.message) {
      toast(res.result.message);
    }
  } catch (e) {
    toast(e.message, true);
  } finally {
    const b2 = $("rm-start-btn");
    if (b2) b2.disabled = false;
  }
}

function startRoomPolling() {
  stopRoomPolling();
  ui.roomPollTimer = setInterval(async () => {
    try {
      const rs = await api("/api/room/state");
      ui.state.roomState = rs;
      if (!rs.inRoom) {
        stopRoomPolling();
        renderAll();
      } else if (ui.tab === "rooms") {
        renderCenterStage();
      }
      if (rs.lastBattleLaunch?.ok && rs.lastBattleLaunch.time !== ui._lastNotifiedBattleTime) {
        ui._lastNotifiedBattleTime = rs.lastBattleLaunch.time;
        toast(`房主已开局，已自动启动官方战斗端 (PID=${rs.lastBattleLaunch.pid})`);
      } else if (rs.lastBattleLaunch && !rs.lastBattleLaunch.ok &&
                 rs.lastBattleLaunch.time !== ui._lastNotifiedBattleTime) {
        ui._lastNotifiedBattleTime = rs.lastBattleLaunch.time;
        toast(rs.lastBattleLaunch.error || "启动战斗端失败", true);
      }
    } catch (_) {}
  }, 1100);
}

function stopRoomPolling() {
  if (ui.roomPollTimer) {
    clearInterval(ui.roomPollTimer);
    ui.roomPollTimer = null;
  }
}

function navigate(tab) {
  ui.tab = tab;
  renderAll();
  if (tab === "rooms" && ui.state?.connected && !ui.state?.roomState?.inRoom && !ui.rooms.length) {
    loadRooms();
  }
}

function applyState(st) {
  ui.state = st;
  if (st.profile) {
    ui.activeBagIndex = Number(st.profile.selectedBagIndex || 0);
  }
  if (st.currentChannelId && !ui.selectedChannelId) {
    ui.selectedChannelId = st.currentChannelId;
  }
  renderAll();
  const s = st.stats || {};
  setHud(
    st.connected
      ? `官服直连: ${st.serverName} · 武器 ${s.weaponCount || 0} · 角色 ${s.characterCount || 0} · 仓库 ${s.warehouseCount || 0}`
      : (st.statusMessage || "未连接")
  );
}

function renderAll() {
  fitViewport();
  renderTopAndCurrency();
  renderLeftDock();
  renderCenterStage();
}

// 绑定顶栏与右栏
document.querySelectorAll(".top-tab").forEach((b) => {
  b.onclick = () => navigate(b.dataset.tab);
});
$("rail-quick-battle").onclick = () => navigate("rooms");
$("rail-create-room").onclick = () => { navigate("rooms"); openCreateRoomModal(); };
$("rail-warehouse").onclick = () => { ui.whMainTab = "weapons"; navigate("warehouse"); };
$("rail-chars").onclick = () => { ui.whMainTab = "characters"; navigate("cosmetics"); };
$("rail-account").onclick = () => navigate("login");

// 启动引导（若工具箱自动登录进行中则每秒轮询直至连接完成）
async function boot() {
  fitViewport();
  const urlTab = new URLSearchParams(window.location.search).get("tab");
  if (urlTab) ui.tab = urlTab;
  try {
    const st = await api("/api/state");
    applyState(st);
    if (st.connected) {
      if (st.roomState?.inRoom) startRoomPolling();
      loadRooms();
    } else if (st.statusMessage && st.statusMessage.includes("正在登录")) {
      setTimeout(boot, 900);
    }
  } catch (e) {
    setHud(`初始化失败: ${e.message}`);
  }
}

boot();
