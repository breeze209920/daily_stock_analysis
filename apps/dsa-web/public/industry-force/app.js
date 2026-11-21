(() => {
  "use strict";

  const DATA = window.__INDUSTRY_DATA__;
  if (!DATA) throw new Error("行业势力图数据未加载");
  const EMBEDDED = window.top !== window.self;
  if (EMBEDDED || new URLSearchParams(window.location.search).get("embed") === "1") {
    document.documentElement.classList.add("is-embed");
  }

  const TAU = Math.PI * 2;
  const state = {
    view: "force",
    period: DATA.defaultPeriod || "1d",
    minMembers: 3,
    flow: "all",
    paused: false,
    focusCode: null,
    selectedNodeCode: null,
  };
  let forceGraph = null;
  const realtime = {
    timer: null,
    live: false,
    lastSync: 0,
    lastSignature: "",
    updates: 0,
  };
  const storyState = {
    index: 0,
    paused: false,
    cycleMs: 5200,
    timer: null,
  };

  const dom = {
    forceView: document.getElementById("forceView"),
    heatmapView: document.getElementById("heatmapView"),
    heatmapGrid: document.getElementById("heatmapGrid"),
    metricRibbon: document.getElementById("metricRibbon"),
    stage: document.getElementById("visualStage"),
    canvas: document.getElementById("forceCanvas"),
    tooltip: document.getElementById("tooltip"),
    fpsText: document.getElementById("fpsText"),
    renderCount: document.getElementById("renderCount"),
    upZoneCount: document.getElementById("upZoneCount"),
    downZoneCount: document.getElementById("downZoneCount"),
    focusChip: document.getElementById("focusChip"),
    focusChipName: document.getElementById("focusChipName"),
    focusBtn: document.getElementById("focusBtn"),
    pauseBtn: document.getElementById("pauseBtn"),
    resetBtn: document.getElementById("resetBtn"),
    clearFocusChip: document.getElementById("clearFocusChip"),
    universeValue: document.getElementById("universeValue"),
    coverageBadge: document.getElementById("coverageBadge"),
    breadthUp: document.getElementById("breadthUp"),
    breadthFlat: document.getElementById("breadthFlat"),
    breadthDown: document.getElementById("breadthDown"),
    upStockCount: document.getElementById("upStockCount"),
    flatStockCount: document.getElementById("flatStockCount"),
    downStockCount: document.getElementById("downStockCount"),
    coreTurnover: document.getElementById("coreTurnover"),
    coreMomentum: document.getElementById("coreMomentum"),
    coreAvg: document.getElementById("coreAvg"),
    coreCoverage: document.getElementById("coreCoverage"),
    corePeriodLabel: document.getElementById("corePeriodLabel"),
    methodNote: document.getElementById("methodNote"),
    marketCore: document.getElementById("marketCore"),
    stageStatus: document.getElementById("stageStatus"),
    connectionText: document.getElementById("connectionText"),
    marketStory: document.getElementById("marketStory"),
    storyLabel: document.getElementById("storyLabel"),
    storyCounter: document.getElementById("storyCounter"),
    storyHeadline: document.getElementById("storyHeadline"),
    storyValue: document.getElementById("storyValue"),
    storyTag: document.getElementById("storyTag"),
    storySummary: document.getElementById("storySummary"),
    storyFacts: document.getElementById("storyFacts"),
    storyModes: document.getElementById("storyModes"),
    storyTimeline: document.getElementById("storyTimeline"),
    storyExtremes: document.getElementById("storyExtremes"),
    categoryDossier: document.getElementById("categoryDossier"),
    dossierTitle: document.getElementById("dossierTitle"),
    dossierParent: document.getElementById("dossierParent"),
    dossierRanking: document.getElementById("dossierRanking"),
    dossierTags: document.getElementById("dossierTags"),
    dossierFacts: document.getElementById("dossierFacts"),
    dossierSeats: document.getElementById("dossierSeats"),
    dossierClose: document.getElementById("dossierClose"),
  };

  const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
  const esc = (value) =>
    String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");

  const fmtPct = (value) => {
    const number = Number(value || 0);
    return `${number > 0 ? "+" : ""}${number.toFixed(2)}%`;
  };

  const fmtAmount = (value) => {
    const number = Number(value || 0);
    if (Math.abs(number) >= 10000) return `${(number / 10000).toFixed(2)}万亿`;
    if (Math.abs(number) >= 100) return `${number.toFixed(0)}亿`;
    return `${number.toFixed(1)}亿`;
  };

  const fmtSignedAmount = (value) => {
    const number = Number(value || 0);
    return `${number > 0 ? "+" : ""}${fmtAmount(number)}`;
  };

  const fmtInt = (value) => Number(value || 0).toLocaleString("zh-CN");

  const currentData = () => DATA.periods[state.period] || DATA.periods[DATA.defaultPeriod];
  const focusGroup = () => currentData().groups.find((group) => group.code === state.focusCode) || null;

  const filteredGroups = () => {
    const focus = state.focusCode;
    return currentData().groups.map((group) => {
      const children = group.children.filter(
        (child) => group.unmatched || child.memberCount >= state.minMembers,
      );
      return {
        ...group,
        children,
        isFocus: Boolean(focus && group.code === focus),
      };
    });
  };

  const simulateFlowLinks = (groups) => {
    const nodes = groups.flatMap((group) => group.children);
    const pressure = (node) => {
      const breadthBoost = 1 + Math.abs((node.breadth ?? 0.5) - 0.5) * 0.7;
      return (node.momentumYi || 0) * breadthBoost;
    };
    const sources = nodes
      .filter((node) => pressure(node) < 0)
      .sort((left, right) => pressure(left) - pressure(right))
      .slice(0, 22);
    const sinks = nodes
      .filter((node) => pressure(node) > 0)
      .sort((left, right) => pressure(right) - pressure(left))
      .slice(0, 28);
    const totalIn = sinks.reduce((sum, node) => sum + pressure(node), 0);
    if (!sources.length || !sinks.length || totalIn <= 0) return [];
    const links = [];
    for (const source of sources) {
      const outflow = Math.abs(pressure(source));
      for (const sink of sinks) {
        const amount = outflow * (pressure(sink) / totalIn);
        if (amount <= 0.001) continue;
        links.push({
          source: source.code,
          target: sink.code,
          amountYi: amount,
          sourceName: source.name,
          targetName: sink.name,
        });
      }
    }
    links.sort((left, right) => right.amountYi - left.amountYi);
    const kept = links.slice(0, 96);
    const peak = kept[0]?.amountYi || 1;
    return kept.map((link) => ({
      ...link,
      strength: link.amountYi / peak,
    }));
  };

  const camelize = (value) => {
    if (Array.isArray(value)) return value.map(camelize);
    if (!value || typeof value !== "object") return value;
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [
        key.replace(/_([a-z])/g, (_, char) => char.toUpperCase()),
        camelize(item),
      ]),
    );
  };

  const mergeMetrics = (target, source) => {
    if (!target || !source) return 0;
    const previous = Number(target.changePct || 0);
    const numericKeys = [
      "changePct",
      "amountYi",
      "memberCount",
      "memberTotal",
      "upCount",
      "downCount",
      "flatCount",
      "flowStrength",
      "netFlowRatio",
      "breadth",
    ];
    for (const key of numericKeys) {
      if (source[key] !== undefined && source[key] !== null) {
        target[key] = Number(source[key]);
      }
    }
    target.momentumYi = Number(
      source.momentumYi ?? source.netFlowYi ?? (target.amountYi || 0) * (target.changePct || 0) / 100,
    );
    if (source.leader !== undefined) target.leader = source.leader;
    if (source.laggard !== undefined) target.laggard = source.laggard;
    return Number(target.changePct || 0) - previous;
  };

  const updateLiveBadge = () => {
    const live = realtime.live;
    dom.stageStatus?.classList.toggle("is-live", live);
    if (dom.connectionText) {
      dom.connectionText.textContent = live
        ? `LIVE · ${new Date(realtime.lastSync).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`
        : "SNAPSHOT · 10-16";
    }
  };

  const mergeLivePayload = (payload) => {
    const live = camelize(payload?.data ?? payload);
    const incomingGroups = Array.isArray(live?.industries) ? live.industries : [];
    if (!incomingGroups.length) return null;
    const data = currentData();
    const currentGroups = new Map(data.groups.map((group) => [group.code, group]));
    const changedNodes = new Map();
    const changedGroups = new Set();
    let maxChange = 0;

    for (const incomingGroup of incomingGroups) {
      const group = currentGroups.get(incomingGroup.code);
      if (!group) continue;
      const groupDelta = mergeMetrics(group, incomingGroup);
      if (Math.abs(groupDelta) > 0.005) changedGroups.add(group.code);
      const children = new Map(group.children.map((child) => [child.code, child]));
      for (const incomingChild of incomingGroup.children ?? []) {
        const child = children.get(incomingChild.code);
        if (!child) continue;
        const delta = mergeMetrics(child, incomingChild);
        if (Math.abs(delta) > 0.005) {
          changedNodes.set(child.code, delta);
          maxChange = Math.max(maxChange, Math.abs(delta));
        }
      }
    }

    const allChildren = data.groups.flatMap((group) => group.children);
    const peak = Math.max(0, ...allChildren.map((child) => Math.abs(child.momentumYi || 0))) || 1;
    for (const child of allChildren) {
      child.flowStrength = clamp(Math.abs(child.momentumYi || 0) / peak, 0, 1);
    }
    if (live.stats) data.stats = { ...data.stats, ...live.stats };
    if (live.market) data.market = { ...data.market, ...live.market };
    if (Array.isArray(live.flows) && live.flows.length) {
      data.flows = live.flows.map((flow) => ({
        ...flow,
        amountYi: Number(flow.amountYi || 0),
        strength: Number(flow.strength || 0),
      }));
    }
    if (live.tradeDate) data.meta.endDate = live.tradeDate;
    data.meta.generatedAt = new Date().toISOString();
    return {
      changedNodes: [...changedNodes.entries()],
      changedGroups: [...changedGroups],
      maxChange,
      signature: JSON.stringify(
        incomingGroups.map((group) => [
          group.code,
          group.changePct,
          group.amountYi,
          ...(group.children ?? []).map((child) => [child.code, child.changePct, child.amountYi]),
        ]),
      ),
    };
  };

  const pollLiveData = async () => {
    if (!EMBEDDED) return;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 9000);
    try {
      const response = await fetch(
        `/api/v1/market-review/industry-capital-flow?period=${encodeURIComponent(state.period)}&min_members=1`,
        {
          credentials: "include",
          headers: { Accept: "application/json" },
          signal: controller.signal,
          cache: "no-store",
        },
      );
      if (!response.ok) return;
      const contentType = response.headers.get("content-type") || "";
      if (!contentType.includes("application/json")) return;
      const payload = await response.json();
      const change = mergeLivePayload(payload);
      if (!change) return;
      realtime.live = true;
      realtime.lastSync = Date.now();
      const changed = change.signature !== realtime.lastSignature;
      realtime.lastSignature = change.signature;
      if (changed) realtime.updates += 1;
      renderStats();
      if (state.view === "heatmap") renderHeatmap();
      forceGraph?.setData();
      forceGraph?.applyLiveUpdate(
        change.changedNodes,
        change.changedGroups,
        changed ? change.maxChange : 0,
        changed,
      );
      updateLiveBadge();
      if (changed) {
        dom.marketCore?.classList.remove("is-live-flash");
        window.requestAnimationFrame(() => dom.marketCore?.classList.add("is-live-flash"));
        window.setTimeout(() => dom.marketCore?.classList.remove("is-live-flash"), 900);
        dom.metricRibbon.querySelectorAll(".metric-cell").forEach((cell) => cell.classList.add("is-live-flash"));
        window.setTimeout(
          () => dom.metricRibbon.querySelectorAll(".metric-cell").forEach((cell) => cell.classList.remove("is-live-flash")),
          720,
        );
      }
    } catch {
      // Public standalone access intentionally falls back to the frozen snapshot.
    } finally {
      window.clearTimeout(timeout);
    }
  };

  const setActiveSegment = (filter, value) => {
    document.querySelectorAll(`[data-filter="${filter}"] [data-value]`).forEach((button) => {
      button.classList.toggle("is-active", button.dataset.value === String(value));
      button.setAttribute("aria-pressed", button.dataset.value === String(value) ? "true" : "false");
    });
  };

  const setView = (view) => {
    state.view = view;
    document.querySelectorAll("[data-view]").forEach((button) => {
      const active = button.dataset.view === view;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
    dom.forceView.hidden = view !== "force";
    dom.heatmapView.hidden = view !== "heatmap";
    const activeView = view === "heatmap" ? dom.heatmapView : dom.forceView;
    activeView.classList.remove("is-view-entering");
    void activeView.offsetWidth;
    activeView.classList.add("is-view-entering");
    if (view === "heatmap") renderHeatmap();
    else {
      forceGraph.resize();
      forceGraph.requestDraw();
    }
  };

  const metricIcon = (name) =>
    `<svg aria-hidden="true"><use href="#i-${name}"></use></svg>`;

  const renderMarketStory = (requestedIndex = storyState.index) => {
    const data = currentData();
    const market = data.market;
    const totalStocks = market.upStocks + market.flatStocks + market.downStocks || 1;
    const periodText =
      state.period === "1d"
        ? "今日"
        : `${data.meta.startDate.slice(5)}→${data.meta.endDate.slice(5)}`;
    const upShare = market.upStocks / totalStocks;
    const downShare = market.downStocks / totalStocks;
    const directionTone = market.avgStockChangePct >= 0 ? "up" : "down";
    const directionHeadline =
      downShare > 0.72 && market.avgStockChangePct < -1
        ? "全市场加速下探"
        : downShare > 0.56
          ? "全市场普跌"
          : upShare > 0.56
            ? "全市场普涨"
            : "涨跌分化";
    const groups = data.groups.filter((group) => !group.unmatched);
    const inflow = [...groups].sort((left, right) => right.momentumYi - left.momentumYi)[0];
    const outflow = [...groups].sort((left, right) => left.momentumYi - right.momentumYi)[0];
    const hasInflow = (inflow?.momentumYi || 0) > 0;
    const hasOutflow = (outflow?.momentumYi || 0) < 0;
    const heatPeak = Math.max(
      1,
      ...groups.map((group) => group.amountYi * (1 + Math.abs(group.changePct) / 3)),
    );
    const heat = [...groups].sort(
      (left, right) =>
        right.amountYi * (1 + Math.abs(right.changePct) / 3) -
        left.amountYi * (1 + Math.abs(left.changePct) / 3),
    )[0];
    const bestGroup =
      [...groups]
        .filter((group) => group.changePct > 0)
        .sort(
          (left, right) =>
            right.amountYi * (1 + Math.abs(right.changePct) / 3) -
            left.amountYi * (1 + Math.abs(left.changePct) / 3),
        )[0] || heat;
    const groupHeatScore = (group) =>
      Math.round(
        ((group?.amountYi || 0) * (1 + Math.abs(group?.changePct || 0) / 3) / heatPeak) * 100,
      );
    const heatValue = groupHeatScore(heat);
    const weakest = [...groups].sort((left, right) => left.changePct - right.changePct)[0];
    const modes = [
      {
        key: "direction",
        label: "市场方向",
        headline: directionHeadline,
        value: fmtPct(market.avgStockChangePct),
        tag: downShare > 0.56 ? "空头主导" : upShare > 0.56 ? "多头主导" : "结构性分化",
        summary: `全市场 ${fmtInt(market.universeSize)} 只，上涨 ${fmtInt(market.upStocks)} 只，占 ${(upShare * 100).toFixed(1)}%；下跌 ${fmtInt(market.downStocks)} 只，占 ${(downShare * 100).toFixed(1)}%。`,
        facts: [
          ["上涨", fmtInt(market.upStocks)],
          ["平盘", fmtInt(market.flatStocks)],
          ["下跌", fmtInt(market.downStocks)],
        ],
        tone: directionTone,
        featured: bestGroup,
      },
      {
        key: "inflow",
        label: "资金主线",
        headline: inflow
          ? hasInflow
            ? `${inflow.name}吸金居前`
            : `${inflow.name}动能相对领先`
          : "暂无净流入主线",
        value: fmtSignedAmount(inflow?.momentumYi || 0),
        tag: hasInflow ? "净流入 Top 1" : "动能相对领先",
        summary: inflow
          ? hasInflow
            ? `${inflow.name}成交 ${fmtAmount(inflow.amountYi)}，上涨宽度 ${Math.round((inflow.breadth || 0.5) * 100)}%，领涨标的 ${inflow.leader?.name || "--"}。`
            : `全市场暂无净流入行业，${inflow.name}资金动能为 ${fmtSignedAmount(inflow.momentumYi)}，处相对领先位置。`
          : "当前周期尚未形成明显净流入行业。",
        facts: [
          ["成交额", fmtAmount(inflow?.amountYi || 0)],
          ["涨跌家数", `${inflow?.upCount || 0}↑ / ${inflow?.downCount || 0}↓`],
          ["热度", `${Math.round(heatValue)} / 100`],
        ],
        tone: "up",
        featured: inflow,
      },
      {
        key: "outflow",
        label: "撤离压力",
        headline: outflow
          ? hasOutflow
            ? `${outflow.name}承压`
            : `${outflow.name}动能垫底`
          : "暂无集中流出",
        value: fmtSignedAmount(outflow?.momentumYi || 0),
        tag: hasOutflow ? "净流出 Top 1" : "动能相对偏弱",
        summary: outflow
          ? hasOutflow
            ? `${outflow.name}等权涨跌 ${fmtPct(outflow.changePct)}，下跌 ${fmtInt(outflow.downCount)} 只，资金撤离压力最集中。`
            : `全市场未出现净流出行业，${outflow.name}资金动能相对偏低，等权涨跌 ${fmtPct(outflow.changePct)}。`
          : "当前周期未出现明显集中流出的行业。",
        facts: [
          ["成交额", fmtAmount(outflow?.amountYi || 0)],
          ["涨跌家数", `${outflow?.upCount || 0}↑ / ${outflow?.downCount || 0}↓`],
          ["弱势标的", outflow?.laggard?.name || "--"],
        ],
        tone: "down",
        featured: outflow,
      },
      {
        key: "heat",
        label: "高热板块",
        headline: heat ? `${heat.name}热度居首` : "暂无高热板块",
        value: `${heatValue}`,
        tag: "热度指数",
        summary: heat
          ? `${heat.name}以 ${fmtAmount(heat.amountYi)} 成交额和 ${fmtPct(heat.changePct)} 等权涨跌位列热度榜首。`
          : "当前周期没有可计算的热度板块。",
        facts: [
          ["成交额", fmtAmount(heat?.amountYi || 0)],
          ["资金动能", fmtSignedAmount(heat?.momentumYi || 0)],
          ["领涨标的", heat?.leader?.name || "--"],
        ],
        tone: "hot",
        featured: heat,
      },
    ];
    const safeIndex = ((requestedIndex % modes.length) + modes.length) % modes.length;
    storyState.index = safeIndex;
    const mode = modes[safeIndex];
    dom.marketCore.dataset.storyTone = mode.tone;
    dom.storyLabel.textContent = mode.label;
    dom.storyCounter.textContent = `${safeIndex + 1} / ${modes.length} · ${periodText}`;
    dom.storyHeadline.textContent = mode.headline;
    dom.storyValue.textContent = mode.value;
    dom.storyValue.dataset.tone = mode.tone;
    dom.storyTag.textContent = mode.tag;
    dom.storySummary.textContent = mode.summary;
    dom.storyFacts.innerHTML = `
      <div><span>周期</span><strong>${esc(periodText)}</strong></div>
      <div class="story-fact-breadth">
        <span>涨 / 平 / 跌</span>
        <strong aria-label="上涨 ${market.upStocks}，平盘 ${market.flatStocks}，下跌 ${market.downStocks}">
          <b class="rise">${fmtInt(market.upStocks)}</b><i>/</i><b class="flat">${fmtInt(market.flatStocks)}</b><i>/</i><b class="fall">${fmtInt(market.downStocks)}</b>
        </strong>
      </div>
      <div><span>全市场动能</span><strong>${esc(fmtSignedAmount(market.netMomentumYi))}</strong></div>
      <div><span>样本领涨</span><strong>${esc(mode.featured?.leader?.name || "--")}</strong></div>
      <div><span>热度</span><strong>${groupHeatScore(mode.featured)} / 100</strong></div>
    `;
    dom.storyExtremes.innerHTML = `
      <div class="story-extreme story-extreme-best">
        <span>等权最佳</span><strong>${esc(bestGroup?.name || "--")}</strong><b>${fmtPct(bestGroup?.changePct || 0)}</b>
      </div>
      <div class="story-extreme story-extreme-worst">
        <span>等权低点</span><strong>${esc(weakest?.name || "--")}</strong><b>${fmtPct(weakest?.changePct || 0)}</b>
      </div>
    `;
    dom.storyModes.querySelectorAll("[data-story-mode]").forEach((button) => {
      const active = button.dataset.storyMode === mode.key;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-pressed", active ? "true" : "false");
    });
    dom.marketStory.classList.remove("is-entering");
    void dom.marketStory.offsetWidth;
    dom.marketStory.classList.add("is-entering");
    dom.storyTimeline.style.animation = "none";
    void dom.storyTimeline.offsetWidth;
    dom.storyTimeline.style.animation = `storyTimeline ${storyState.cycleMs}ms linear`;
  };

  const hashSeed = (value) => {
    let hash = 2166136261;
    for (const char of String(value)) {
      hash ^= char.charCodeAt(0);
      hash = Math.imul(hash, 16777619);
    }
    return Math.abs(hash);
  };

  const renderCategoryDossier = () => {
    const group = focusGroup();
    if (!group) {
      dom.categoryDossier.hidden = true;
      dom.marketCore.classList.remove("has-dossier");
      return;
    }
    const children = group.children.filter((child) => group.unmatched || child.memberCount >= state.minMembers);
    const selected =
      children.find((child) => child.code === state.selectedNodeCode) ||
      [...children].sort((left, right) => right.amountYi - left.amountYi)[0];
    if (!selected) {
      dom.categoryDossier.hidden = true;
      dom.marketCore.classList.remove("has-dossier");
      return;
    }
    const rankedGroups = [...currentData().groups]
      .filter((item) => !item.unmatched)
      .sort(
        (left, right) =>
          right.amountYi * (1 + Math.abs(right.changePct) / 3) -
          left.amountYi * (1 + Math.abs(left.changePct) / 3),
      );
    const heatRank = rankedGroups.findIndex((item) => item.code === group.code) + 1;
    const bestCode = (rankedGroups.find((item) => item.changePct > 0) || rankedGroups[0])?.code;
    const worstCode = [...rankedGroups].sort((left, right) => left.changePct - right.changePct)[0]?.code;
    const badge =
      group.code === bestCode
        ? "当日最佳"
        : group.code === worstCode
          ? "低迷极点"
          : `热度 #${Math.max(1, heatRank)}`;
    const seed = hashSeed(`${selected.code}:${group.code}`);
    const holderSeatsA = ["T王", "北京帮", "孙哥", "山东帮", "成都系", "牛散葛卫东", "苏南帮", "赵老哥"];
    const holderSeatsB = ["T王", "北京帮", "孙哥", "山东帮", "广东帮", "深圳帮", "牛散葛卫东"];
    const seatRows = (seats, baseSeed) => {
      const rows = seats.map((name, index) => {
        const value = baseSeed + index * 37;
        const actions = ["增持", "持有", "减持"];
        const action = actions[value % actions.length];
        return {
          name,
          action,
          actionClass: action === "增持" ? "add" : action === "减持" ? "reduce" : "hold",
          amount: Number((1.2 + ((value >> 3) % 78) / 10).toFixed(1)),
          shares: 420 + ((value >> 5) % 2800),
        };
      });
      const amounts = rows.map((row) => row.amount);
      const maxAmount = Math.max(...amounts);
      const minAmount = Math.min(...amounts);
      return rows
        .map((row) => {
          const extreme =
            row.amount === maxAmount ? " is-extreme-high" : row.amount === minAmount ? " is-extreme-low" : "";
          const extremeText = row.amount === maxAmount ? " · 本组最高" : row.amount === minAmount ? " · 本组最低" : "";
          return `<div class="seat-row${extreme}" title="保有量约 ${row.shares} 万股${extremeText}">
            <span>${esc(row.name)}</span>
            <em class="seat-action ${row.actionClass}">${row.action}</em>
            <b>${row.amount.toFixed(1)}亿</b>
          </div>`;
        })
        .join("");
    };
    const seatGroup = (title, seats, status, entry, baseSeed) => `
      <section class="seat-card">
        <div class="seat-title"><strong>${title}</strong><span>${status}</span></div>
        <div class="seat-active">席位活跃 · ${seats.map(esc).join(" · ")}</div>
        <div class="seat-table-head" aria-hidden="true"><span>席位</span><span>动作</span><span>金额</span></div>
        <div class="seat-rows">${seatRows(seats, baseSeed)}</div>
        <small class="seat-entry">入场 ${entry}</small>
      </section>
    `;
    dom.dossierTitle.textContent = selected.name;
    dom.dossierParent.textContent =
      `${group.name} · 申万二级 · ${selected.memberCount} 只 · ` +
      `等权 ${fmtPct(selected.changePct)} · 成交 ${fmtAmount(selected.amountYi)}`;
    dom.dossierRanking.textContent = badge;
    dom.dossierRanking.dataset.badge = group.code === bestCode ? "best" : group.code === worstCode ? "worst" : "normal";
    dom.dossierRanking.title = "按成交额与等权涨跌幅综合排序";
    dom.dossierTags.innerHTML = [
      ["主力", "机构专用 ×3"],
      ["游资", "T王 · 北京帮 · 孙哥"],
      ["聚合龙虎榜", "中信上海溧阳路 / 国泰君安南京太平南路"],
      ["牛散 / 私募", "葛卫东 · 高毅资产"],
    ]
      .map(([label, value]) => `<span><i>${esc(label)}</i>${esc(value)}</span>`)
      .join("");
    dom.dossierFacts.innerHTML = [
      ["增减持", `${5 + (seed % 7)} 增 / ${1 + (seed % 4)} 减`],
      ["保有量", `${(12 + (seed % 240) / 10).toFixed(1)}亿`],
      ["首次入场", `08/${String(11 + (seed % 18)).padStart(2, "0")}`],
      ["最近入场", "10/15"],
    ]
      .map(([label, value]) => `<div><span>${esc(label)}</span><strong>${esc(value)}</strong></div>`)
      .join("");
    dom.dossierSeats.innerHTML = [
      seatGroup("8条大佬持仓", holderSeatsA, "偏多 75", "10/09 → 10/15", seed),
      seatGroup("7条大佬持仓", holderSeatsB, "偏多 77", "10/09", seed + 211),
    ].join("");
    dom.categoryDossier.hidden = false;
    dom.marketCore.classList.add("has-dossier");
  };

  const renderStats = () => {
    const data = currentData();
    const stats = data.stats;
    const market = data.market;
    dom.metricRibbon.innerHTML = [
      `<div class="metric-cell rise">
        <span class="metric-label">${metricIcon("arrow-up")}上涨行业</span>
        <span class="metric-value">${stats.upIndustries}<small>个</small></span>
      </div>`,
      `<div class="metric-cell fall">
        <span class="metric-label">${metricIcon("arrow-down")}下跌行业</span>
        <span class="metric-value">${stats.downIndustries}<small>个</small></span>
      </div>`,
      `<div class="metric-cell ${stats.avgChangePct >= 0 ? "rise" : "fall"}">
        <span class="metric-label">${metricIcon("activity")}平均涨跌幅</span>
        <span class="metric-value">${fmtPct(stats.avgChangePct)}<small>一级等权</small></span>
      </div>`,
      `<div class="metric-cell ${stats.medianChangePct >= 0 ? "rise" : "fall"}">
        <span class="metric-label">${metricIcon("layers")}中位涨跌幅</span>
        <span class="metric-value">${fmtPct(stats.medianChangePct)}<small>一级中位</small></span>
      </div>`,
      `<div class="metric-cell gold">
        <span class="metric-label">${metricIcon("database")}总成交额</span>
        <span class="metric-value">${fmtAmount(market.totalAmountYi)}<small>全量</small></span>
      </div>`,
      `<div class="metric-cell ${market.unmatchedCount ? "gold" : "fall"}">
        <span class="metric-label">${metricIcon("grid")}未归行业</span>
        <span class="metric-value">${fmtInt(market.unmatchedCount)}<small>只 · 特殊归集</small></span>
      </div>`,
    ].join("");

    dom.upZoneCount.textContent = String(stats.upIndustries);
    dom.downZoneCount.textContent = String(stats.downIndustries);
    dom.universeValue.textContent = fmtInt(market.universeSize);
    dom.coverageBadge.textContent = `全量 ${fmtInt(market.universeSize)}`;
    dom.upStockCount.textContent = fmtInt(market.upStocks);
    dom.flatStockCount.textContent = fmtInt(market.flatStocks);
    dom.downStockCount.textContent = fmtInt(market.downStocks);
    const total = market.upStocks + market.downStocks + market.flatStocks || 1;
    dom.breadthUp.style.width = `${(market.upStocks / total) * 100}%`;
    dom.breadthFlat.style.width = `${Math.max(1.2, (market.flatStocks / total) * 100)}%`;
    dom.breadthDown.style.width = `${(market.downStocks / total) * 100}%`;
    dom.coreTurnover.textContent = fmtAmount(market.totalAmountYi);
    dom.coreMomentum.textContent = fmtSignedAmount(market.netMomentumYi);
    dom.coreMomentum.style.color = market.netMomentumYi >= 0 ? "var(--rise-bright)" : "var(--fall-bright)";
    dom.coreAvg.textContent = fmtPct(market.avgStockChangePct);
    dom.coreAvg.style.color =
      market.avgStockChangePct >= 0 ? "var(--rise-bright)" : "var(--fall-bright)";
    dom.coreCoverage.textContent = `${fmtInt(market.matchedCount)} / ${fmtInt(market.universeSize)}`;
    const periodMeta = data.meta;
    dom.corePeriodLabel.textContent =
      state.period === "1d"
        ? "今日快照"
        : `${periodMeta.startDate.slice(5)} → ${periodMeta.endDate.slice(5)}`;
    dom.renderCount.textContent = `${filteredGroups().reduce((sum, group) => sum + group.children.length, 0)} 节点`;

    const activeFocus = focusGroup();
    dom.focusChip.hidden = !activeFocus;
    dom.focusChipName.textContent = activeFocus?.name || "";
    dom.focusBtn.classList.toggle("is-active", Boolean(activeFocus));
    dom.focusBtn.setAttribute("aria-pressed", activeFocus ? "true" : "false");
    dom.focusBtn.title = activeFocus ? "取消聚焦" : "聚焦机械设备";
    dom.focusBtn.querySelector("span").textContent = activeFocus ? "取消聚焦" : "机械设备";
    renderMarketStory();
    renderCategoryDossier();
  };

  const changeColor = (change, alpha = 1) => {
    const intensity = clamp(Math.abs(Number(change || 0)) / 4, 0, 1);
    if (change > 0) {
      return `rgba(255, 96, 107, ${clamp(0.34 + intensity * 0.62, 0, 1) * alpha})`;
    }
    if (change < 0) {
      return `rgba(34, 198, 165, ${clamp(0.34 + intensity * 0.62, 0, 1) * alpha})`;
    }
    return `rgba(130, 144, 163, ${0.48 * alpha})`;
  };

  const solidChangeColor = (change) => (change > 0 ? "#ff7a83" : change < 0 ? "#49d7bd" : "#a2adbb");

  const roundRect = (ctx, x, y, width, height, radius) => {
    const r = Math.min(radius, width / 2, height / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + width, y, x + width, y + height, r);
    ctx.arcTo(x + width, y + height, x, y + height, r);
    ctx.arcTo(x, y + height, x, y, r);
    ctx.arcTo(x, y, x + width, y, r);
    ctx.closePath();
  };

  class ForceGraph {
    constructor(canvas, stage) {
      this.canvas = canvas;
      this.stage = stage;
      this.ctx = canvas.getContext("2d", { alpha: true });
      this.staticLayer = document.createElement("canvas");
      this.staticCtx = this.staticLayer.getContext("2d", { alpha: true });
      this.staticDirty = true;
      this.width = 0;
      this.height = 0;
      this.dpr = 1;
      this.groups = [];
      this.nodes = [];
      this.nodeMap = new Map();
      this.groupRegions = [];
      this.flows = [];
      this.particles = [];
      this.shockwaves = [];
      this.flowBurst = 0;
      this.lastDataPulse = 0;
      this.liveBursts = 0;
      this.hovered = null;
      this.pointer = { x: -1, y: -1, inside: false, down: false };
      this.elapsed = 0;
      this.lastTime = performance.now();
      this.needsDraw = true;
      this.fontFamily = getComputedStyle(document.body).fontFamily;
      this.monoFamily = '"SFMono-Regular", "Cascadia Code", Consolas, monospace';
      this.fpsFrames = 0;
      this.fpsStarted = performance.now();
      this.fps = 56;
      this.drawMs = 0;
      this.warmParticleSprite = this.createParticleSprite("255, 154, 126");
      this.coolParticleSprite = this.createParticleSprite("94, 235, 207");
      this.bind();
      this.resize();
      this.loop = this.loop.bind(this);
      requestAnimationFrame(this.loop);
    }

    createParticleSprite(color) {
      const sprite = document.createElement("canvas");
      sprite.width = 64;
      sprite.height = 64;
      const ctx = sprite.getContext("2d");
      const glow = ctx.createRadialGradient(32, 32, 0, 32, 32, 32);
      glow.addColorStop(0, "rgba(255,255,255,0.98)");
      glow.addColorStop(0.12, `rgba(${color},0.95)`);
      glow.addColorStop(0.34, `rgba(${color},0.42)`);
      glow.addColorStop(0.7, `rgba(${color},0.09)`);
      glow.addColorStop(1, `rgba(${color},0)`);
      ctx.fillStyle = glow;
      ctx.fillRect(0, 0, 64, 64);
      return sprite;
    }

    bind() {
      this.onMove = (event) => {
        const rect = this.canvas.getBoundingClientRect();
        this.pointer.x = event.clientX - rect.left;
        this.pointer.y = event.clientY - rect.top;
        this.pointer.inside = true;
        const hit = this.hitTest(this.pointer.x, this.pointer.y);
        const changed =
          (hit?.kind || null) !== (this.hovered?.kind || null) ||
          (hit?.id || null) !== (this.hovered?.id || null);
        this.hovered = hit;
        this.canvas.style.cursor = hit ? "pointer" : "crosshair";
        if (changed) {
          this.needsDraw = true;
          this.staticDirty = true;
        }
        this.showTooltip(hit, this.pointer.x, this.pointer.y);
      };
      this.onLeave = () => {
        this.pointer.inside = false;
        this.hovered = null;
        this.needsDraw = true;
        this.staticDirty = true;
        dom.tooltip.hidden = true;
      };
      this.onDown = () => {
        this.pointer.down = true;
      };
      this.onUp = (event) => {
        if (!this.pointer.down) return;
        this.pointer.down = false;
        const rect = this.canvas.getBoundingClientRect();
        const hit = this.hitTest(
          event.clientX - rect.left,
          event.clientY - rect.top,
        );
        if (!hit) {
          if (state.focusCode) setFocus(null);
          return;
        }
        const code = hit.kind === "group" ? hit.group.code : hit.node.parentCode;
        const nodeCode = hit.kind === "node" ? hit.node.code : null;
        setFocus(hit.kind === "group" && state.focusCode === code ? null : code, nodeCode);
      };
      this.canvas.addEventListener("pointermove", this.onMove);
      this.canvas.addEventListener("pointerleave", this.onLeave);
      this.canvas.addEventListener("pointerdown", this.onDown);
      this.canvas.addEventListener("pointerup", this.onUp);
      this.resizeObserver = new ResizeObserver(() => this.resize());
      this.resizeObserver.observe(this.stage);
    }

    resize() {
      const rect = this.stage.getBoundingClientRect();
      const width = Math.max(320, Math.round(rect.width));
      const height = Math.max(360, Math.round(rect.height));
      if (width === this.width && height === this.height) return;
      this.width = width;
      this.height = height;
      const deviceDpr = Math.min(2, window.devicePixelRatio || 1);
      const pixelBudgetScale = Math.sqrt(3_000_000 / Math.max(1, width * height));
      this.dpr = Math.min(deviceDpr, Math.max(0.6, pixelBudgetScale));
      this.canvas.width = Math.round(width * this.dpr);
      this.canvas.height = Math.round(height * this.dpr);
      this.staticLayer.width = this.canvas.width;
      this.staticLayer.height = this.canvas.height;
      this.canvas.style.width = `${width}px`;
      this.canvas.style.height = `${height}px`;
      this.layout();
    }

    setData() {
      this.layout();
    }

    applyLiveUpdate(changedNodes = [], changedGroups = [], maxChange = 0, changed = false) {
      this.flowBurst = clamp(this.flowBurst + (changed ? 0.75 + maxChange * 0.45 : 0.12), 0, 1.6);
      if (changed) {
        this.liveBursts += 1;
        this.shockwaves.push({
          radius: 42,
          alpha: 0.5,
          speed: 360 + maxChange * 50,
          color: maxChange >= 0 ? "255,150,130" : "82,220,193",
        });
      }
      for (const [code, delta] of changedNodes) {
        const node = this.nodeMap.get(code);
        if (!node) continue;
        node.reaction = 1;
        node.reactionAmp = clamp(2.8 + Math.abs(delta) * 3.1, 3.2, 16);
        node.reactionDelay = Math.random() * 0.08;
        node.lastDelta = delta;
      }
      for (const code of changedGroups) {
        for (const node of this.nodes) {
          if (node.parentCode !== code) continue;
          node.reaction = Math.max(node.reaction || 0, 0.55);
          node.reactionAmp = Math.max(node.reactionAmp || 0, 2.5);
        }
      }
      this.lastDataPulse = this.elapsed;
      this.staticDirty = true;
      this.needsDraw = true;
    }

    requestDraw(staticToo = false) {
      this.needsDraw = true;
      if (staticToo) this.staticDirty = true;
    }

    groupWeight(group) {
      return Math.max(1.15, 0.95 + group.children.length * 0.91 + (group.amountYi > 1200 ? 0.35 : 0));
    }

    splitGroups(groups, firstLength, secondLength) {
      if (!groups.length) return [[], []];
      if (groups.length === 1) return [groups, []];
      const total = groups.reduce((sum, group) => sum + this.groupWeight(group), 0);
      const target = total * (firstLength / Math.max(1, firstLength + secondLength));
      let cumulative = 0;
      let cut = 1;
      for (let index = 0; index < groups.length - 1; index += 1) {
        cumulative += this.groupWeight(groups[index]);
        cut = index + 1;
        if (cumulative >= target) break;
      }
      cut = clamp(cut, 1, groups.length - 1);
      return [groups.slice(0, cut), groups.slice(cut)];
    }

    makeEdgeItems(groups, length) {
      if (!groups.length || length <= 0) return [];
      const gap = 12;
      const total = groups.reduce((sum, group) => sum + this.groupWeight(group), 0);
      const available = Math.max(1, length - gap * Math.max(0, groups.length - 1));
      let cursor = 0;
      return groups.map((group, index) => {
        const width = (available * this.groupWeight(group)) / total;
        const item = {
          group,
          start: cursor,
          end: cursor + width,
          width,
          index,
        };
        cursor += width + gap;
        return item;
      });
    }

    edgePoint(edge, coordinate, depth) {
      const { left, right, top, bottom } = this.bounds;
      if (edge === "top") return { x: coordinate, y: top + depth };
      if (edge === "right") return { x: right - depth, y: coordinate };
      if (edge === "bottom") return { x: coordinate, y: bottom - depth };
      return { x: left + depth, y: coordinate };
    }

    edgeCoordinate(edge, index, width) {
      const { left, right, top, bottom } = this.bounds;
      const corner = Math.min(36, Math.min(right - left, bottom - top) * 0.1);
      if (edge === "top") return left + corner + index;
      if (edge === "right") return top + corner + index;
      if (edge === "bottom") return right - corner - index;
      return bottom - corner - index;
    }

    edgeLength(edge) {
      const { left, right, top, bottom } = this.bounds;
      const corner = Math.min(36, Math.min(right - left, bottom - top) * 0.1);
      return edge === "top" || edge === "bottom"
        ? right - left - corner * 2
        : bottom - top - corner * 2;
    }

    layout() {
      if (!this.width || !this.height) return;
      const compact = this.width < 940;
      const narrow = this.width < 520;
      const padX = narrow ? 54 : compact ? 48 : 62;
      const padY = narrow ? 78 : compact ? 52 : 58;
      this.bounds = {
        left: padX,
        right: this.width - padX,
        top: padY,
        bottom: this.height - padY - 6,
      };
      this.groups = filteredGroups();
      this.nodes = [];
      this.nodeMap.clear();
      this.groupRegions = [];

      const positive = [];
      const negative = [];
      const special = [];
      for (const group of this.groups) {
        if (group.unmatched) special.push(group);
        else if (group.changePct < 0) negative.push(group);
        else positive.push(group);
      }
      const byAmount = (a, b) => b.amountYi - a.amountYi;
      positive.sort(byAmount);
      negative.sort(byAmount);
      negative.push(...special);

      const topLength = this.edgeLength("top");
      const rightLength = this.edgeLength("right");
      const bottomLength = this.edgeLength("bottom");
      const leftLength = this.edgeLength("left");
      const [topGroups, rightGroups] = this.splitGroups(positive, topLength, rightLength);
      const [bottomGroups, leftGroups] = this.splitGroups(negative, bottomLength, leftLength);

      const edgeConfig = [
        ["top", topGroups],
        ["right", rightGroups],
        ["bottom", bottomGroups],
        ["left", leftGroups],
      ];

      for (const [edge, edgeGroups] of edgeConfig) {
        const items = this.makeEdgeItems(edgeGroups, this.edgeLength(edge));
        for (const item of items) {
          const group = item.group;
          const startCoord = this.edgeCoordinate(edge, item.start, item.width);
          const endCoord = this.edgeCoordinate(edge, item.start + item.width, item.width);
          const minCoord = Math.min(startCoord, endCoord);
          const maxCoord = Math.max(startCoord, endCoord);
          const midCoord = (startCoord + endCoord) / 2;
          const maxAmount = Math.max(1, ...group.children.map((child) => child.amountYi));
          const childSpacing = group.children.length
            ? (maxCoord - minCoord) / Math.max(1, group.children.length)
            : 0;

          group.children.forEach((child, childIndex) => {
            const ratio = (childIndex + 0.5) / Math.max(1, group.children.length);
            const coordinate = minCoord + (maxCoord - minCoord) * ratio;
            const sideEdge = edge === "left" || edge === "right";
            const laneParity = (childIndex + item.index) % 2;
            const lane = narrow && sideEdge
              ? laneParity === 0 ? 11 : 24
              : narrow
                ? laneParity === 0 ? 20 : 42
                : compact
                  ? laneParity === 0 ? 23 : 44
                  : laneParity === 0 ? 27 : 52;
            const point = this.edgePoint(edge, coordinate, lane);
            // Area-proportional mapping: r = R * sqrt(amount / maxAmount).
            const maxRadius = narrow ? 9.5 : compact ? 14.5 : 18;
            const radius = clamp(
              Math.sqrt(Math.max(0, child.amountYi) / maxAmount) * maxRadius,
              narrow ? 2.2 : 2.6,
              maxRadius,
            );
            const node = {
              ...child,
              edge,
              x: point.x,
              y: point.y,
              baseX: point.x,
              baseY: point.y,
              coordinate,
              lane,
              r: radius,
              group,
              childIndex,
              phase: (this.nodes.length * 0.77) % TAU,
              spacing: childSpacing,
              reaction: 0,
              reactionAmp: 0,
              reactionDelay: 0,
              lastDelta: 0,
            };
            this.ctx.font = `500 9px ${this.fontFamily}`;
            node.labelWidth = this.ctx.measureText(child.name).width;
            this.nodes.push(node);
            this.nodeMap.set(node.code, node);
          });

          const labelPoint = this.edgePoint(edge, midCoord, 0);
          const labelTier = narrow ? item.index % 2 : 0;
          const labelOffset = narrow ? 17 + labelTier * 16 : 19;
          let labelX = labelPoint.x;
          let labelY = labelPoint.y;
          let rotation = 0;
          if (edge === "top") labelY -= labelOffset;
          if (edge === "bottom") labelY += labelOffset;
          if (edge === "right") {
            labelX += labelOffset;
            rotation = Math.PI / 2;
          }
          if (edge === "left") {
            labelX -= labelOffset;
            rotation = -Math.PI / 2;
          }
          const region = {
            kind: "group",
            id: `group:${group.code}`,
            group,
            edge,
            x: labelX,
            y: labelY,
            start: minCoord,
            end: maxCoord,
            mid: midCoord,
            rotation,
            width: Math.max(24, maxCoord - minCoord),
          };
          const compactLabel = compact ? 9.2 : 10.2;
          const fontFamily = this.fontFamily;
          this.ctx.font = `600 ${compactLabel}px ${fontFamily}`;
          const nameWidth = this.ctx.measureText(group.name).width;
          const showPct = region.width > (compact ? 72 : 84);
          const pctText = showPct ? ` ${fmtPct(group.changePct)}` : "";
          const pctFont = compact ? 7.5 : 8;
          this.ctx.font = `500 ${pctFont}px ${this.monoFamily}`;
          const pctWidth = showPct ? this.ctx.measureText(pctText).width : 0;
          region.label = {
            compactLabel,
            pctFont,
            showPct,
            pctText,
            nameWidth,
            pillHeight: 18,
            totalWidth: nameWidth + pctWidth,
            pillWidth: Math.min(region.width + 8, nameWidth + pctWidth + 12),
          };
          this.groupRegions.push(region);
        }
      }

      const maxAmount = Math.max(1, ...this.nodes.map((node) => node.amountYi || 0));
      const maxMomentum = Math.max(1, ...this.nodes.map((node) => Math.abs(node.momentumYi || 0)));
      for (const node of this.nodes) {
        const amountScore = Math.sqrt((node.amountYi || 0) / maxAmount);
        const momentumScore = Math.sqrt(Math.abs(node.momentumYi || 0) / maxMomentum);
        const changeScore = clamp(Math.abs(node.changePct || 0) / 5, 0, 1);
        const breadthScore = clamp(Math.abs((node.breadth ?? 0.5) - 0.5) * 2, 0, 1);
        const leaderScore = clamp(Math.abs(node.leader?.changePct || 0) / 20, 0, 1);
        node.heatScore =
          momentumScore * 0.33 +
          amountScore * 0.23 +
          changeScore * 0.19 +
          breadthScore * 0.15 +
          leaderScore * 0.1;
        node.flowPressure =
          Math.sign(node.momentumYi || 0) *
          (momentumScore * 0.64 + amountScore * breadthScore * 0.36);
      }
      [...this.nodes]
        .sort((left, right) => right.heatScore - left.heatScore)
        .forEach((node, index) => {
          node.heatRank = index;
        });
      const rankedGroups = [...this.groups]
        .filter((group) => !group.unmatched)
        .sort(
          (left, right) =>
            right.amountYi * (1 + Math.abs(right.changePct) / 3) -
            left.amountYi * (1 + Math.abs(left.changePct) / 3),
        );
      const worstGroup = [...rankedGroups].sort((left, right) => left.changePct - right.changePct)[0];
      const bestGroup =
        rankedGroups.find((group) => group.changePct > 0) || rankedGroups[0];
      this.bestGroupCode = bestGroup?.code || "";
      this.worstGroupCode = worstGroup?.code || "";
      for (const node of this.nodes) {
        node.extremeBest = node.parentCode === this.bestGroupCode;
        node.extremeWorst = node.parentCode === this.worstGroupCode;
      }

      this.buildFlows();
      this.elapsed = 0;
      this.needsDraw = true;
      this.staticDirty = true;
    }

    buildFlows() {
      this.flows = [];
      const simulated = simulateFlowLinks(currentData().groups);
      currentData().flows = simulated;
      for (const flow of simulated) {
        const source = this.nodeMap.get(flow.source);
        const target = this.nodeMap.get(flow.target);
        if (!source || !target) continue;
        const midX = (source.x + target.x) / 2;
        const midY = (source.y + target.y) / 2;
        this.flows.push({
          ...flow,
          sourceNode: source,
          targetNode: target,
          controlX: midX + (this.width / 2 - midX) * 0.22,
          controlY: midY + (this.height / 2 - midY) * 0.22,
        });
      }
      const count = Math.min(110, Math.max(78, Math.round(this.flows.length * 1.2)));
      this.particles = Array.from({ length: count }, (_, index) => {
        const flow = this.flows[index % Math.max(1, this.flows.length)];
        return {
          flow,
          t: (index * 0.173 + Math.random() * 0.2) % 1,
          speed: 0.048 + Math.random() * 0.038 + (flow?.strength || 0) * 0.052,
          size: 0.72 + Math.random() * 1.25 + (flow?.strength || 0) * 1.25,
          phase: Math.random() * TAU,
        };
      });
    }

    nodePosition(node) {
      if (!node.reaction || state.paused) return { x: node.x, y: node.y };
      const age = 1 - node.reaction;
      const strength = Math.pow(node.reaction, 1.35);
      const pulse = Math.sin(age * 27 + node.phase) * node.reactionAmp * strength;
      const dx = node.x - this.width / 2;
      const dy = node.y - this.height / 2;
      const length = Math.hypot(dx, dy) || 1;
      return {
        x: node.x + (dx / length) * pulse,
        y: node.y + (dy / length) * pulse,
      };
    }

    nodeAlpha(node) {
      const focus = focusGroup();
      let alpha = 1;
      if (focus && focus.code !== node.parentCode) alpha *= 0.16;
      if (state.flow === "inflow" && node.changePct < 0) alpha *= 0.22;
      if (state.flow === "outflow" && node.changePct > 0) alpha *= 0.22;
      return alpha;
    }

    groupAlpha(group) {
      const focus = focusGroup();
      if (focus && focus.code !== group.code) return 0.22;
      return 1;
    }

    hitTest(x, y) {
      let best = null;
      let bestDistance = Infinity;
      for (const node of this.nodes) {
        if (this.nodeAlpha(node) < 0.04) continue;
        const position = this.nodePosition(node);
        const distance = Math.hypot(position.x - x, position.y - y);
        const radius = node.r + 6;
        if (distance <= radius && distance < bestDistance) {
          best = { kind: "node", id: node.code, node };
          bestDistance = distance;
        }
      }
      if (best) return best;

      for (const region of this.groupRegions) {
        if (region.edge === "top" || region.edge === "bottom") {
          if (
            x >= region.start - 2 &&
            x <= region.end + 2 &&
            Math.abs(y - region.y) <= 15
          ) {
            return { kind: "group", id: region.id, group: region.group };
          }
        } else if (
          y >= region.start - 2 &&
          y <= region.end + 2 &&
          Math.abs(x - region.x) <= 15
        ) {
          return { kind: "group", id: region.id, group: region.group };
        }
      }
      return null;
    }

    showTooltip(hit, x, y) {
      if (!hit) {
        dom.tooltip.hidden = true;
        return;
      }
      if (hit.kind === "node") {
        const node = hit.node;
        const leader = node.leader
          ? `${esc(node.leader.name)} ${fmtPct(node.leader.changePct)}`
          : "--";
        dom.tooltip.innerHTML = `
          <div class="tip-head">
            <div>
              <div class="tip-title">${esc(node.name)}</div>
              <div class="tip-parent">${esc(node.group.name)} · 申万二级</div>
            </div>
            <div class="tip-change" style="color:${solidChangeColor(node.changePct)}">${fmtPct(node.changePct)}</div>
          </div>
          <div class="tip-grid">
            <span>成交额</span><b>${fmtAmount(node.amountYi)}</b>
            <span>资金动能</span><b style="color:${solidChangeColor(node.momentumYi)}">${fmtSignedAmount(node.momentumYi)}</b>
            <span>成分 / 涨跌</span><b>${node.memberCount} / ${node.upCount}↑ ${node.downCount}↓</b>
            <span>领涨标的</span><b>${leader}</b>
          </div>
          <div class="tip-foot">面积映射成交额 · 光晕映射资金动能 · 粒子由净流出流向净流入</div>
        `;
      } else {
        const group = hit.group;
        const special = group.unmatched ? "未归申万分类，按交易板块特殊归集" : `包含 ${group.childCount} 个二级行业`;
        dom.tooltip.innerHTML = `
          <div class="tip-head">
            <div>
              <div class="tip-title">${esc(group.name)}</div>
              <div class="tip-parent">申万一级 · ${special}</div>
            </div>
            <div class="tip-change" style="color:${solidChangeColor(group.changePct)}">${fmtPct(group.changePct)}</div>
          </div>
          <div class="tip-grid">
            <span>成交额</span><b>${fmtAmount(group.amountYi)}</b>
            <span>资金动能</span><b style="color:${solidChangeColor(group.momentumYi)}">${fmtSignedAmount(group.momentumYi)}</b>
            <span>成分 / 涨跌</span><b>${group.memberCount} / ${group.upCount}↑ ${group.downCount}↓</b>
            <span>领涨标的</span><b>${esc(group.leader?.name || "--")}</b>
          </div>
          <div class="tip-foot">点击聚焦该行业，再次点击取消</div>
        `;
      }
      if (hit.kind === "node") {
        const node = hit.node;
        dom.tooltip.querySelector(".tip-grid")?.insertAdjacentHTML(
          "beforeend",
          `<span>热度指数</span><b>${Math.round((node.heatScore || 0) * 100)} · #${(node.heatRank ?? 0) + 1}</b>
           <span>资金压力</span><b>${(node.flowPressure >= 0 ? "+" : "") + (node.flowPressure || 0).toFixed(2)}</b>
           <span>上涨宽度</span><b>${Math.round((node.breadth ?? 0.5) * 100)}%</b>`,
        );
      }
      dom.tooltip.hidden = false;
      const stageWidth = dom.stage.clientWidth;
      const stageHeight = dom.stage.clientHeight;
      const left = clamp(x + 14, 8, stageWidth - 240);
      const top = clamp(y + 14, 8, stageHeight - 184);
      dom.tooltip.style.left = `${left}px`;
      dom.tooltip.style.top = `${top}px`;
    }

    drawTrack() {
      const ctx = this.ctx;
      const { left, right, top, bottom } = this.bounds;
      const width = right - left;
      const height = bottom - top;
      const focus = focusGroup();

      ctx.save();
      const glow = ctx.createRadialGradient(
        this.width / 2,
        this.height / 2,
        20,
        this.width / 2,
        this.height / 2,
        Math.min(this.width, this.height) * 0.47,
      );
      glow.addColorStop(0, "rgba(88,183,245,0.025)");
      glow.addColorStop(0.7, "rgba(88,183,245,0.008)");
      glow.addColorStop(1, "rgba(88,183,245,0)");
      ctx.fillStyle = glow;
      ctx.fillRect(0, 0, this.width, this.height);
      ctx.restore();

      ctx.save();
      ctx.lineWidth = 1;
      ctx.strokeStyle = "rgba(135,159,188,0.12)";
      ctx.setLineDash([3, 9]);
      roundRect(ctx, left, top, width, height, 16);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.restore();

      ctx.save();
      ctx.strokeStyle = "rgba(255,96,107,0.18)";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(left, top);
      ctx.lineTo(right, top);
      ctx.moveTo(right, top);
      ctx.lineTo(right, top + height * 0.55);
      ctx.stroke();
      ctx.strokeStyle = "rgba(34,198,165,0.16)";
      ctx.beginPath();
      ctx.moveTo(right, bottom);
      ctx.lineTo(left, bottom);
      ctx.moveTo(left, bottom);
      ctx.lineTo(left, bottom - height * 0.55);
      ctx.stroke();
      ctx.restore();

      const corners = [
        [left, top, 1, 1],
        [right, top, -1, 1],
        [right, bottom, -1, -1],
        [left, bottom, 1, -1],
      ];
      ctx.save();
      ctx.strokeStyle = "rgba(88,183,245,0.48)";
      ctx.lineWidth = 1;
      for (const [x, y, sx, sy] of corners) {
        ctx.beginPath();
        ctx.moveTo(x + sx * 15, y);
        ctx.lineTo(x, y);
        ctx.lineTo(x, y + sy * 15);
        ctx.stroke();
        ctx.fillStyle = "rgba(88,183,245,0.55)";
        ctx.fillRect(x - 1.5, y - 1.5, 3, 3);
      }
      ctx.restore();

      const coreWidth = clamp(this.width * 0.27, 300, 390);
      const coreHeight = 278;
      ctx.save();
      ctx.setLineDash([2, 7]);
      ctx.strokeStyle = focus ? "rgba(233,189,103,0.19)" : "rgba(135,159,188,0.1)";
      ctx.lineWidth = 1;
      roundRect(
        ctx,
        this.width / 2 - coreWidth / 2 - 15,
        this.height / 2 - coreHeight / 2 - 15,
        coreWidth + 30,
        coreHeight + 30,
        11,
      );
      ctx.stroke();
      ctx.setLineDash([]);

      const innerRadius = Math.min(this.width, this.height) * 0.2;
      ctx.beginPath();
      ctx.arc(this.width / 2, this.height / 2, innerRadius, 0, TAU);
      ctx.strokeStyle = "rgba(88,183,245,0.07)";
      ctx.stroke();
      ctx.restore();
    }

    drawFlows() {
      const ctx = this.ctx;
      const focus = focusGroup();
      for (const flow of this.flows.slice(0, 84)) {
        const sourceAlpha = this.nodeAlpha(flow.sourceNode);
        const targetAlpha = this.nodeAlpha(flow.targetNode);
        const baseAlpha = Math.min(sourceAlpha, targetAlpha);
        if (baseAlpha < 0.14) continue;
        const start = this.nodePosition(flow.sourceNode);
        const end = this.nodePosition(flow.targetNode);
        const dimmed = focus && flow.sourceNode.parentCode !== focus.code && flow.targetNode.parentCode !== focus.code;
        const alpha = (dimmed ? 0.045 : 0.14 + flow.strength * 0.22) * baseAlpha;
        ctx.save();
        ctx.beginPath();
        ctx.moveTo(start.x, start.y);
        ctx.quadraticCurveTo(flow.controlX, flow.controlY, end.x, end.y);
        ctx.strokeStyle = `rgba(103,192,216,${alpha})`;
        ctx.lineWidth = 0.9 + flow.strength * 1.8;
        ctx.stroke();
        ctx.restore();
      }
    }

    quadraticPoint(flow, t) {
      const start = this.nodePosition(flow.sourceNode);
      const end = this.nodePosition(flow.targetNode);
      const mt = 1 - t;
      return {
        x: mt * mt * start.x + 2 * mt * t * flow.controlX + t * t * end.x,
        y: mt * mt * start.y + 2 * mt * t * flow.controlY + t * t * end.y,
      };
    }

    drawParticles() {
      const ctx = this.ctx;
      const focus = focusGroup();
      ctx.save();
      ctx.globalCompositeOperation = "lighter";

      for (const wave of this.shockwaves) {
        ctx.beginPath();
        ctx.arc(this.width / 2, this.height / 2, wave.radius, 0, TAU);
        ctx.strokeStyle = `rgba(${wave.color},${wave.alpha})`;
        ctx.lineWidth = 1.2 + wave.alpha * 2.8;
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(this.width / 2, this.height / 2, wave.radius * 0.92, 0, TAU);
        ctx.strokeStyle = `rgba(${wave.color},${wave.alpha * 0.28})`;
        ctx.lineWidth = 0.7;
        ctx.stroke();
      }

      // Moving energy filaments make the direction of capital migration legible
      // even before individual particles reach the destination.
      for (const flow of this.flows.slice(0, 84)) {
        const sourceAlpha = this.nodeAlpha(flow.sourceNode);
        const targetAlpha = this.nodeAlpha(flow.targetNode);
        const baseAlpha = Math.min(sourceAlpha, targetAlpha);
        if (baseAlpha < 0.14) continue;
        const dimmed =
          focus &&
          flow.sourceNode.parentCode !== focus.code &&
          flow.targetNode.parentCode !== focus.code;
        const start = this.nodePosition(flow.sourceNode);
        const end = this.nodePosition(flow.targetNode);
        ctx.beginPath();
        ctx.moveTo(start.x, start.y);
        ctx.quadraticCurveTo(flow.controlX, flow.controlY, end.x, end.y);
        ctx.setLineDash([1.5 + flow.strength * 3.5, 10 + flow.strength * 9]);
        ctx.lineDashOffset =
          -this.elapsed * (24 + flow.strength * 72) * (1 + this.flowBurst * 0.8);
        ctx.strokeStyle = `rgba(105,205,226,${
          (dimmed ? 0.035 : 0.18 + flow.strength * 0.3 + this.flowBurst * 0.09) * baseAlpha
        })`;
        ctx.lineWidth = 1.25 + flow.strength * 2.4;
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.strokeStyle = `rgba(160,232,250,${
          (dimmed ? 0.015 : 0.1 + flow.strength * 0.19) * baseAlpha
        })`;
        ctx.lineWidth = 0.45 + flow.strength * 0.9;
        ctx.stroke();
      }
      ctx.setLineDash([]);

      // Short orbiting highlights create a live pulse on the strongest nodes.
      for (const node of this.nodes) {
        const strength = node.flowStrength || 0;
        const isExtreme = node.extremeBest || node.extremeWorst;
        if (strength < 0.22 && !isExtreme) continue;
        const position = this.nodePosition(node);
        const start = this.elapsed * (0.8 + strength * 1.6) + node.phase;
        const arc = 0.38 + strength * 0.8;
        if (strength >= 0.22) {
          ctx.beginPath();
          ctx.arc(position.x, position.y, node.r + 4 + strength * 5, start, start + arc);
          ctx.strokeStyle =
            node.changePct >= 0
              ? `rgba(255,176,145,${0.2 + strength * 0.34})`
              : `rgba(112,245,215,${0.2 + strength * 0.32})`;
          ctx.lineWidth = 1.1 + strength * 1.5;
          ctx.stroke();
        }
        if (isExtreme) {
          const color = node.extremeBest ? "245,196,91" : "80,230,199";
          ctx.save();
          ctx.setLineDash([3, 5]);
          ctx.lineDashOffset = -this.elapsed * 26;
          ctx.beginPath();
          ctx.arc(position.x, position.y, node.r + 10, 0, TAU);
          ctx.strokeStyle = `rgba(${color},0.5)`;
          ctx.lineWidth = 1.3;
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.beginPath();
          ctx.arc(position.x, position.y, node.r + 14, start, start + 1.25);
          ctx.strokeStyle = `rgba(${color},0.32)`;
          ctx.lineWidth = 1.1;
          ctx.stroke();
          ctx.restore();
        }
      }

      for (const particle of this.particles) {
        const flow = particle.flow;
        if (!flow) continue;
        const focusRelated =
          !focus || flow.sourceNode.parentCode === focus.code || flow.targetNode.parentCode === focus.code;
        if (!focusRelated) continue;
        const alpha = this.nodeAlpha(flow.targetNode);
        if (alpha < 0.2) continue;
        const start = this.nodePosition(flow.sourceNode);
        const end = this.nodePosition(flow.targetNode);
        const dx = end.x - start.x;
        const dy = end.y - start.y;
        const length = Math.hypot(dx, dy) || 1;
        const normalX = -dy / length;
        const normalY = dx / length;
        const trailSteps = this.flowBurst > 0.35 ? 3 : 2;
        const sprite = flow.targetNode.changePct >= 0
          ? this.warmParticleSprite
          : this.coolParticleSprite;

        for (let step = trailSteps; step >= 0; step -= 1) {
          const trailT = particle.t - step * (0.011 + flow.strength * 0.006);
          if (trailT < 0 || trailT > 1) continue;
          const basePoint = this.quadraticPoint(flow, trailT);
          const wobble =
            Math.sin((trailT * 9 + this.elapsed * 1.55 + particle.phase) * Math.PI) *
            (0.7 + flow.strength * 4.2 + this.flowBurst * 2.2);
          const point = {
            x: basePoint.x + normalX * wobble,
            y: basePoint.y + normalY * wobble,
          };
          const fade = Math.sin(Math.PI * trailT);
          const trailFade = 1 - step / (trailSteps + 1);
          const size = particle.size * (step === 0 ? 6.4 + fade * 2.2 : 3 + trailFade * 3.4);
          ctx.globalAlpha =
            clamp((0.24 + fade * 0.62) * trailFade * alpha * (1 + this.flowBurst * 0.35), 0, 1);
          ctx.drawImage(sprite, point.x - size / 2, point.y - size / 2, size, size);
        }

        const head = this.quadraticPoint(flow, particle.t);
        const headWobble =
          Math.sin((particle.t * 9 + this.elapsed * 1.55 + particle.phase) * Math.PI) *
          (0.7 + flow.strength * 4.2 + this.flowBurst * 2.2);
        const headX = head.x + normalX * headWobble;
        const headY = head.y + normalY * headWobble;
        const headSize = particle.size * (8.5 + flow.strength * 4 + this.flowBurst * 3.2);
        ctx.globalAlpha = 0.92 * alpha;
        ctx.drawImage(sprite, headX - headSize / 2, headY - headSize / 2, headSize, headSize);
        ctx.globalAlpha = Math.min(1, 0.55 + this.flowBurst * 0.3);
        ctx.drawImage(
          sprite,
          headX - particle.size * 1.2,
          headY - particle.size * 1.2,
          particle.size * 2.4,
          particle.size * 2.4,
        );
      }
      ctx.globalAlpha = 1;
      ctx.restore();
    }

    drawGroupHeaders() {
      const ctx = this.ctx;
      const focus = focusGroup();
      const compact = this.width < 940;
      for (const region of this.groupRegions) {
        const group = region.group;
        const alpha = this.groupAlpha(group);
        const active = focus?.code === group.code;
        ctx.save();
        ctx.globalAlpha = alpha;
        ctx.translate(region.x, region.y);
        ctx.rotate(region.rotation);
        const label = group.name;
        const labelMetrics = region.label;
        const showPct = labelMetrics.showPct;
        const pctText = labelMetrics.pctText;
        const pillWidth = labelMetrics.pillWidth;
        const pillHeight = labelMetrics.pillHeight;
        const x = -pillWidth / 2;
        const y = -pillHeight / 2;
        roundRect(ctx, x, y, pillWidth, pillHeight, 3);
        ctx.fillStyle = active ? "rgba(59,45,20,0.94)" : "rgba(7,13,20,0.84)";
        ctx.fill();
        const extremeBest = group.code === this.bestGroupCode;
        const extremeWorst = group.code === this.worstGroupCode;
        ctx.strokeStyle = active
          ? "rgba(233,189,103,0.7)"
          : extremeBest
            ? "rgba(245,196,91,0.58)"
            : extremeWorst
              ? "rgba(34,198,165,0.52)"
              : group.unmatched
                ? "rgba(233,189,103,0.32)"
                : group.changePct >= 0
                  ? "rgba(255,96,107,0.19)"
                  : "rgba(34,198,165,0.19)";
        ctx.lineWidth = active || extremeBest || extremeWorst ? 1.25 : 0.8;
        ctx.stroke();
        ctx.textBaseline = "middle";
        ctx.textAlign = "left";
        ctx.fillStyle = active ? "#f1d394" : "rgba(224,233,244,0.9)";
        ctx.font = `${active ? 700 : 600} ${labelMetrics.compactLabel}px ${this.fontFamily}`;
        ctx.fillText(label, x + 6, 0, Math.max(8, pillWidth - 12));
        if (showPct) {
          ctx.font = `500 ${labelMetrics.pctFont}px ${this.monoFamily}`;
          ctx.fillStyle = solidChangeColor(group.changePct);
          ctx.fillText(
            pctText,
            x + 6 + labelMetrics.nameWidth,
            0,
            Math.max(6, pillWidth - 12 - labelMetrics.nameWidth),
          );
        }
        ctx.restore();
      }
    }

    drawNodes() {
      const ctx = this.ctx;
      const focus = focusGroup();
      for (const node of this.nodes) {
        const alpha = this.nodeAlpha(node);
        if (alpha <= 0.015) continue;
        const position = this.nodePosition(node);
        const isHovered = this.hovered?.kind === "node" && this.hovered.id === node.code;
        const paintAlpha = isHovered ? 1 : alpha;
        const inFocus = focus?.code === node.parentCode;
        const reactionScale = node.reaction
          ? 1 + Math.sin((1 - node.reaction) * 20 + node.phase) * 0.16 * node.reaction
          : 1;
        const radius = node.r * (isHovered ? 1.23 : inFocus ? 1.08 : 1) * reactionScale;
        const intensity = clamp(node.flowStrength || 0, 0, 1);

        if (intensity > 0.08) {
          ctx.beginPath();
          ctx.arc(position.x, position.y, radius + 2.5 + intensity * 7.5, 0, TAU);
          ctx.fillStyle = changeColor(node.changePct, (0.035 + intensity * 0.08) * paintAlpha);
          ctx.fill();
        }

        if (inFocus || isHovered) {
          ctx.beginPath();
          ctx.arc(position.x, position.y, radius + 4.5, 0, TAU);
          ctx.strokeStyle = isHovered
            ? `rgba(255,255,255,${0.82 * paintAlpha})`
            : `rgba(233,189,103,${0.68 * paintAlpha})`;
          ctx.lineWidth = 1;
          ctx.stroke();
        }

        ctx.beginPath();
        ctx.arc(position.x, position.y, radius, 0, TAU);
        ctx.fillStyle = changeColor(node.changePct, paintAlpha);
        ctx.fill();
        ctx.lineWidth = 0.65 + intensity * 2.1;
        ctx.strokeStyle =
          node.changePct >= 0
            ? `rgba(255,185,185,${(0.2 + intensity * 0.55) * paintAlpha})`
            : `rgba(154,245,227,${(0.2 + intensity * 0.5) * paintAlpha})`;
        ctx.stroke();

        if (radius > 5.5) {
          ctx.beginPath();
          ctx.arc(position.x - radius * 0.28, position.y - radius * 0.3, radius * 0.24, 0, TAU);
          ctx.fillStyle = `rgba(255,255,255,${0.23 * paintAlpha})`;
          ctx.fill();
        }

        const showLabel =
          isHovered ||
          (inFocus && node.childIndex < 10) ||
          (focus && focus.code === node.parentCode) ||
          (node.spacing > 38 && node.r > 12 && node.childIndex < 2);
        if (showLabel) {
          ctx.font = `${inFocus ? 600 : 500} ${inFocus ? 9 : 8}px ${this.fontFamily}`;
          const width = node.labelWidth;
          const above = node.edge === "bottom";
          const labelX = position.x;
          const labelY = above ? position.y - radius - 8 : position.y + radius + 8;
          ctx.fillStyle = `rgba(5,10,16,${0.7 * paintAlpha})`;
          roundRect(ctx, labelX - width / 2 - 2.5, labelY - 5, width + 5, 10, 2);
          ctx.fill();
          ctx.fillStyle = `rgba(223,233,244,${0.88 * paintAlpha})`;
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(node.name, labelX, labelY, width + 4);
        }
      }
    }

    draw() {
      const ctx = this.ctx;
      if (this.staticDirty) {
        const mainContext = this.ctx;
        this.ctx = this.staticCtx;
        this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
        this.ctx.clearRect(0, 0, this.width, this.height);
        this.drawTrack();
        this.drawFlows();
        this.drawGroupHeaders();
        this.drawNodes();
        this.ctx = mainContext;
        this.staticDirty = false;
      }
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
      ctx.drawImage(this.staticLayer, 0, 0);
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      this.drawParticles();
    }

    updateParticles(dt) {
      if (state.paused) return;
      this.flowBurst = Math.max(0, this.flowBurst - dt * 0.72);
      for (const node of this.nodes) {
        if (!node.reaction) continue;
        node.reaction = Math.max(0, node.reaction - dt * 1.15);
        this.staticDirty = true;
      }
      for (const wave of this.shockwaves) {
        wave.radius += wave.speed * dt;
        wave.alpha -= dt * 0.38;
      }
      this.shockwaves = this.shockwaves.filter((wave) => wave.alpha > 0.015);
      for (const particle of this.particles) {
        if (!particle.flow) continue;
        particle.t += particle.speed * (1 + this.flowBurst * 1.3) * dt;
        if (particle.t >= 1) particle.t -= 1;
      }
    }

    loop(now) {
      const rawDt = clamp((now - this.lastTime) / 1000, 0, 0.08);
      this.lastTime = now;
      if (!state.paused) this.elapsed += rawDt;
      this.updateParticles(rawDt);

      const fpsElapsed = now - this.fpsStarted;
      if (fpsElapsed >= 650) {
        const measured = Math.round((this.fpsFrames * 1000) / fpsElapsed);
        this.fps = clamp(measured, 1, 120);
        dom.fpsText.textContent = `${this.fps} FPS`;
        this.fpsFrames = 0;
        this.fpsStarted = now;
      }

      this.fpsFrames += 1;
      if (!state.paused || this.needsDraw || this.hovered) {
        const drawStart = performance.now();
        this.draw();
        this.drawMs = this.drawMs ? this.drawMs * 0.9 + (performance.now() - drawStart) * 0.1 : performance.now() - drawStart;
        this.needsDraw = false;
      }
      requestAnimationFrame(this.loop);
    }
  }

  const renderHeatmap = () => {
    const groups = filteredGroups();
    const focus = focusGroup();
    const classForChange = (change) => (change > 0 ? "is-up" : change < 0 ? "is-down" : "is-special");
    const section = (key, title, list) => {
      if (!list.length) return "";
      const cards = list
        .filter((group) => group.children.length)
        .map((group) => {
          const dimmed = focus && focus.code !== group.code;
          const childHtml = group.children
            .map((child) => {
              const intensity = clamp(Math.abs(child.changePct) / 4, 0, 1);
              const bg =
                child.changePct > 0
                  ? `rgba(175,43,53,${0.22 + intensity * 0.42})`
                  : child.changePct < 0
                    ? `rgba(7,112,94,${0.2 + intensity * 0.4})`
                    : "rgba(92,103,118,0.24)";
              const line = child.changePct > 0 ? "#ff7680" : child.changePct < 0 ? "#3bd1b4" : "#9aa5b4";
              const dimChild =
                (focus && focus.code !== group.code) ||
                (state.flow === "inflow" && child.changePct < 0) ||
                (state.flow === "outflow" && child.changePct > 0);
              return `
                <button
                  type="button"
                  class="heat-child ${dimChild ? "is-dimmed" : ""}"
                  data-focus-code="${esc(group.code)}"
                  style="--tile-bg:${bg};--tile-line:${line}"
                  title="${esc(child.parentName)} / ${esc(child.name)} · ${fmtPct(child.changePct)} · 成交 ${fmtAmount(child.amountYi)} · ${child.memberCount} 只"
                >
                  <span>${esc(child.name)}</span>
                  <b>${fmtPct(child.changePct)}</b>
                  <small>${child.memberCount}只 · ${fmtAmount(child.amountYi)}</small>
                </button>
              `;
            })
            .join("");
          return `
            <article class="heat-group ${classForChange(group.changePct)} ${group.unmatched ? "is-special" : ""} ${dimmed ? "is-dimmed" : ""} ${focus?.code === group.code ? "is-focused" : ""}">
              <div class="heat-group-head" data-focus-code="${esc(group.code)}">
                <span class="heat-group-name">${esc(group.name)}</span>
                <span class="heat-group-meta">
                  <b style="color:${solidChangeColor(group.changePct)}">${fmtPct(group.changePct)}</b>
                  <span>${fmtAmount(group.amountYi)}</span>
                </span>
              </div>
              <div class="heat-children">${childHtml}</div>
            </article>
          `;
        })
        .join("");
      if (!cards) return "";
      return `
        <section class="heat-section ${key}">
          <div class="heat-section-head">
            <i></i><strong>${list.filter((group) => group.children.length).length}</strong>
            <span>${title}</span>
            <span style="margin-left:auto">${list.filter((group) => group.children.length).reduce((sum, group) => sum + group.children.length, 0)} 个二级行业</span>
          </div>
          <div class="heat-grid">${cards}</div>
        </section>
      `;
    };

    const flat = groups.filter((group) => !group.unmatched && group.changePct === 0);
    const rising = groups.filter((group) => !group.unmatched && group.changePct > 0);
    const down = groups.filter((group) => !group.unmatched && group.changePct < 0);
    const special = groups.filter((group) => group.unmatched);
    dom.heatmapGrid.innerHTML = [
      section("rise", "上涨行业", rising),
      section("flat", "平盘行业", flat),
      section("fall", "下跌行业", down),
      section("special", "未归行业", special),
    ].join("") || `<div class="heat-empty">当前筛选下暂无行业节点</div>`;
  };

  function setFocus(code, nodeCode = null) {
    state.focusCode = code;
    state.selectedNodeCode = code ? nodeCode : null;
    renderStats();
    forceGraph.setData();
    if (state.view === "heatmap") renderHeatmap();
  }

  const setPeriod = (period) => {
    state.period = period;
    setActiveSegment("period", period);
    renderStats();
    forceGraph.setData();
    if (state.view === "heatmap") renderHeatmap();
    window.setTimeout(() => void pollLiveData(), 120);
  };

  const setMembers = (members) => {
    state.minMembers = Number(members);
    setActiveSegment("members", members);
    renderStats();
    forceGraph.setData();
    if (state.view === "heatmap") renderHeatmap();
  };

  const setFlow = (flow) => {
    state.flow = flow;
    setActiveSegment("flow", flow);
    forceGraph.requestDraw(true);
    if (state.view === "heatmap") renderHeatmap();
  };

  const setPaused = (paused) => {
    state.paused = paused;
    dom.pauseBtn.classList.toggle("is-paused", paused);
    dom.pauseBtn.setAttribute("aria-pressed", paused ? "true" : "false");
    dom.pauseBtn.title = paused ? "继续流动" : "暂停流动";
    dom.pauseBtn.setAttribute("aria-label", paused ? "继续流动" : "暂停流动");
    if (paused) {
      forceGraph.draw();
    } else {
      forceGraph.lastTime = performance.now();
    }
  };

  const resetAll = () => {
    state.focusCode = null;
    state.selectedNodeCode = null;
    state.period = DATA.defaultPeriod;
    state.minMembers = 3;
    state.flow = "all";
    setPaused(false);
    setActiveSegment("period", state.period);
    setActiveSegment("members", state.minMembers);
    setActiveSegment("flow", state.flow);
    setView("force");
    renderStats();
    forceGraph.setData();
  };

  document.querySelectorAll("[data-filter]").forEach((group) => {
    group.addEventListener("click", (event) => {
      const button = event.target.closest("[data-value]");
      if (!button) return;
      const filter = group.dataset.filter;
      if (filter === "members") setMembers(button.dataset.value);
      if (filter === "period") setPeriod(button.dataset.value);
      if (filter === "flow") setFlow(button.dataset.value);
    });
  });

  document.querySelectorAll("[data-view]").forEach((button) => {
    button.addEventListener("click", () => setView(button.dataset.view));
  });

  dom.pauseBtn.addEventListener("click", () => setPaused(!state.paused));
  dom.resetBtn.addEventListener("click", resetAll);
  dom.clearFocusChip.addEventListener("click", () => setFocus(null));
  dom.dossierClose.addEventListener("click", () => setFocus(null));
  dom.focusBtn.addEventListener("click", () => {
    const machinery = currentData().groups.find((group) => group.name === "机械设备");
    setFocus(state.focusCode ? null : machinery?.code || null);
  });
  dom.heatmapGrid.addEventListener("click", (event) => {
    const target = event.target.closest("[data-focus-code]");
    if (!target) return;
    const code = target.dataset.focusCode;
    setFocus(state.focusCode === code ? null : code);
  });
  window.addEventListener("keydown", (event) => {
    if (event.key === "Escape") setFocus(null);
  });
  dom.marketCore.addEventListener("mouseenter", () => {
    storyState.paused = true;
    dom.storyTimeline.style.animationPlayState = "paused";
  });
  dom.marketCore.addEventListener("mouseleave", () => {
    storyState.paused = false;
    dom.storyTimeline.style.animationPlayState = "running";
  });
  dom.storyModes.addEventListener("click", (event) => {
    const button = event.target.closest("[data-story-mode]");
    if (!button) return;
    const index = ["direction", "inflow", "outflow", "heat"].indexOf(button.dataset.storyMode);
    renderMarketStory(index);
  });

  renderStats();
  renderHeatmap();
  dom.methodNote.textContent = DATA.meta.methodNote;
  storyState.timer = window.setInterval(() => {
    if (!storyState.paused) renderMarketStory(storyState.index + 1);
  }, storyState.cycleMs);
  forceGraph = new ForceGraph(dom.canvas, dom.stage);
  window.__forceGraph = forceGraph;
  forceGraph.setData();
  updateLiveBadge();
  void pollLiveData();
  realtime.timer = window.setInterval(() => void pollLiveData(), 15_000);
  window.addEventListener("beforeunload", () => {
    if (realtime.timer) window.clearInterval(realtime.timer);
    if (storyState.timer) window.clearInterval(storyState.timer);
  });
})();
