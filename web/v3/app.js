"use strict";

const $ = (id) => document.getElementById(id);
const anchorCodes = ["WTI", "BRENT", "GOLD", "VIX", "DXY", "SPX", "IXIC", "DJI", "HSI", "HSCE", "SSE", "CSI300", "SZSE", "BTC"];
const tabNames = ["news", "symbols", "home", "market", "sectors", "macro", "alerts", "sources"];
const levelName = {P0: "P0 强预警", P1: "P1 即时", P2: "P2 常规"};
const windows = {"1m": "1 分钟", "5m": "5 分钟", "15m": "15 分钟", day: "当日 / 24 小时"};
const directions = {both: "双向", up: "上涨", down: "下跌"};
const state = {
  instruments: {}, quotes: {}, macro: {}, options: {}, settings: {watch: [], rules: []},
  sources: {}, channels: {}, news: [], calendar: [], alerts: [],
};
const dateTime = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  second: "2-digit", hour12: false,
});
const shortDate = new Intl.DateTimeFormat("zh-CN", {timeZone: "Asia/Shanghai", year: "numeric", month: "long", day: "numeric"});
const fullDateTime = new Intl.DateTimeFormat("zh-CN", {timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false});
const compact = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 2, minimumFractionDigits: 2});
const bootTime = Date.now() / 1000;
let serverTime = bootTime;
let epoch = "";
let revision = 0;
let lastFrame = 0;
let activeTab = "news";
let page = 1;
let requestPending = false;
let detailVersion = 0;
let toastTimer = 0;
let quoteStatus = "";
let nextRelease = "";
let newsPage = 1;
let newsRequest = 0;
let newsSearchTimer;
let newsFetchTime = 0;
let newsBusy = false;
let newsAgain = false;
let detailTimer;
let macroFetchTime = 0;
let macroFetching = false;
let calendarPage = 1;
let boardKind = "concept";
let boardRequest = 0;
let sectorPage = 1;
let sectorFetchTime = 0;
let sectorBusy = false;
let sectorAgain = false;
let pendingDetail;
let boardDetail;
let notificationsSeen = readSeen();
const visualSeen = new Set();
let visualNotice = null;
const visualQueue = [];
let visualTimer;
const freshNews = new Map();

function el(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined && text !== null) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function button(text, run, className) {
  const result = el("button", text, className);
  result.type = "button";
  result.addEventListener("click", run);
  return result;
}

function badge(text, type) {
  return el("span", text, "badge" + (type ? " " + type : ""));
}

function starsBadge(count) {
  const stars = Math.max(1, Math.min(5, Number(count) || 1));
  const result = badge("★".repeat(stars) + " " + stars + "星", "stars stars-" + stars);
  result.setAttribute("aria-label", stars + " 星重要程度");
  return result;
}

function titleCell(name, code, run) {
  const cell = el("div");
  cell.append(run ? button(name, run, "link") : el("span", name), el("span", code, "sub"));
  return cell;
}

function table(headers, rows) {
  const result = el("table");
  const head = result.createTHead().insertRow();
  for (const title of headers) {
    const th = el("th", title);
    th.scope = "col";
    head.append(th);
  }
  const body = result.createTBody();
  for (const row of rows) {
    const tr = body.insertRow();
    for (const value of row) {
      const td = tr.insertCell();
      if (value instanceof Node) td.append(value);
      else td.textContent = value === null || value === undefined ? "—" : value;
    }
  }
  return result;
}

function empty(text) {
  return el("p", text, "empty");
}

function number(value, digits) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  if (digits !== undefined) return value.toLocaleString("zh-CN", {maximumFractionDigits: digits});
  if (value && Math.abs(value) < .1) return value.toLocaleString("zh-CN", {maximumFractionDigits: 12});
  return compact.format(value);
}

function percent(value) {
  return typeof value === "number" && Number.isFinite(value) ? (value > 0 ? "+" : "") + value.toFixed(2) + "%" : "—";
}

function change(value) {
  const type = value > 0 ? "up" : value < 0 ? "down" : "muted";
  return el("span", percent(value), "numeric " + type);
}

function time(value, full = false) {
  return value ? (full ? fullDateTime : dateTime).format(value * 1000) : "—";
}

function labelTime(row) {
  if (row.type === "calendar") {
    return row.precision === "date" ? shortDate.format(row.scheduled * 1000) + " · 时间待定" : time(row.scheduled, true);
  }
  if (row.observedOnly) return "采集 " + time(row.observedAt, true);
  return row.published ? time(row.published, true) : "发布时间待核实";
}

function remaining(seconds) {
  if (seconds >= 86400) return Math.floor(seconds / 86400) + "天 " + Math.floor(seconds % 86400 / 3600) + "小时";
  if (seconds >= 3600) return Math.floor(seconds / 3600) + "小时 " + Math.floor(seconds % 3600 / 60) + "分钟";
  return seconds >= 60 ? Math.floor(seconds / 60) + "分 " + seconds % 60 + "秒" : seconds + "秒";
}

function availability(row) {
  if (!row) return ["待数据", ""];
  if (row.quality === "demo") return ["演示", ""];
  if (row.quality === "daily") return ["日频", ""];
  if (row.sessionEnd && serverTime > row.sessionEnd + 90) return ["已过交易时段", ""];
  const age = serverTime - row.time;
  if (row.quality === "live") return age <= 22 ? ["实时源", "ok"] : ["实时源停更", "warn"];
  return age > 35 * 60 ? ["参考 · 旧报价", "warn"] : ["参考行情", ""];
}

function qualityBadge(row) {
  return badge(...availability(row));
}

function toast(message) {
  clearTimeout(toastTimer);
  $("toast").textContent = message;
  $("toast").hidden = false;
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 3200);
}

async function api(path, body, timeout = 6500) {
  const options = body === undefined ? {cache: "no-store"} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  };
  const response = await fetch(path, {...options, signal: AbortSignal.timeout(timeout)});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "本地接口异常");
  return data;
}

async function send(path, body, message) {
  try {
    await api(path, body);
    if (message) toast(message);
    return true;
  } catch (error) {
    toast(error.message);
    return false;
  }
}

function show(tab) {
  if (!tabNames.includes(tab)) return;
  activeTab = tab;
  const headings = {
    news: ["实时新闻", "按原始发布时间倒序，点击新闻查看依据与市场反应。"],
    symbols: ["自选", "按市场浏览标的，切换周期、指标、绘图与历史回放。"],
    sectors: ["板块排行", "先选择市场和分类来源；行情覆盖不足的样本不参与排行。"],
    macro: ["金融数据", "关注近期发布，核对公布值、预期与前值；日历时间均为北京时间。"],
    market: ["行情", "查看自选与重点资产的最新可用报价和短时异动。"],
    home: ["监控总览", "重点行情、最新新闻与近期发布。"],
    alerts: ["告警与规则", "查看提醒记录，设置行情阈值与通知方式。"],
    sources: ["数据源", "查看采集状态、覆盖与实际更新时间。"],
  };
  $("workspace-title").textContent = headings[tab][0];
  $("workspace-description").textContent = headings[tab][1];
  for (const name of tabNames) $("page-" + name).hidden = name !== tab && !(tab === "market" && name === "sectors");
  for (const item of document.querySelectorAll(".tabs [data-tab]")) {
    if (item.dataset.tab === tab) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  renderTab();
  if (tab === "symbols") window.marketTerminal?.open();
}

function updateSelect(target, choices, initial = []) {
  const value = target.value;
  const entries = [...initial, ...choices];
  const signature = JSON.stringify(entries);
  if (target.dataset.signature === signature) return;
  target.dataset.signature = signature;
  target.replaceChildren(...entries.map(([id, name]) => new Option(name, id)));
  if (entries.some(([id]) => id === value)) target.value = value;
}

function populateSelectors() {
  const items = Object.values(state.instruments);
  const markets = new Set([...items.map((item) => item.market), ...Object.values(state.options).flat().map((item) => item.market)]);
  const kinds = new Set([...items.map((item) => item.kind), "期权"]);
  const identity = (text) => [text, text];
  updateSelect($("market-filter"), [...markets].map(identity), [["", "全部市场"]]);
  updateSelect($("kind-filter"), [...kinds].map(identity), [["", "全部类型"]]);
  updateSelect($("rule-code"), items.map((item) => [item.id, item.name + " · " + item.id]));
  updateSelect($("expectation-code"), Object.values(state.macro).map((item) => [item.id, item.name]));
}

function createAnchors() {
  for (const code of anchorCodes) {
    const card = button("", () => openDetail("quote", code), "anchor");
    card.dataset.code = code;
    card.append(el("span", code, "anchor-label"), el("strong", "—"), el("span", "待数据", "anchor-time"));
    $("anchors").append(card);
  }
}

function renderAnchors() {
  for (const card of $("anchors").children) {
    const code = card.dataset.code;
    const item = state.instruments[code];
    const row = state.quotes[code];
    const [label, type] = availability(row);
    card.children[0].textContent = item?.name || code;
    card.children[1].textContent = row ? number(row.price) : "—";
    card.children[2].replaceChildren(change(row?.day), badge(label, type), el("span", row?.date || time(row?.time)));
    card.children[2].className = "anchor-time anchor-data";
  }
}

function quoteTable(items, compactView = false) {
  const watch = new Set(state.settings.watchGroups?.[0]?.codes || state.settings.watch);
  const headers = compactView
    ? ["标的", "最新", "日涨跌", "5 分钟", "来源与时间"]
    : ["标的", "市场 / 类型", "最新", "日涨跌", "1 分钟", "5 分钟", "15 分钟", "近 5 日", "来源与时间", "自选"];
  return table(headers, items.map((item) => {
    const row = state.quotes[item.id];
    const label = titleCell(item.name, item.id, () => openDetail("quote", item.id));
    const source = el("div");
    source.append(qualityBadge(row), el("span", row ? [row.source, row.date || time(row.time), row.contract].filter(Boolean).join(" · ") : "等候可用源", "sub"));
    const latest = row ? number(row.price) + " " + item.currency : "—";
    if (compactView) return [label, latest, change(row?.day), change(row?.moves?.["5m"]), source];
    const selected = watch.has(item.id);
    const pin = button(selected ? "★" : "☆", () => send("/api/settings", {action: "watch", code: item.id}), "icon-button");
    pin.setAttribute("aria-label", (selected ? "移除自选 " : "加入自选 ") + item.name);
    return [label, item.market + " / " + item.kind, latest, change(row?.day), change(row?.moves?.["1m"]),
      change(row?.moves?.["5m"]), change(row?.moves?.["15m"]), change(row?.fiveDay), source, pin];
  }));
}

function newsRows(rows, kind, summary = false) {
  return rows.map((row) => {
    const item = el("article", null, "row");
    if (freshNews.get(row.id) > Date.now()) item.classList.add("new-event");
    const content = el("div", null, "row-content");
    const rail = el("div", null, "event-rail");
    rail.append(el("time", labelTime(row), "event-time"), row.stars ? starsBadge(row.stars) : badge(levelName[row.level], row.level.toLowerCase()));
    item.dataset.eventId = row.id;
    const title = button(row.title, () => openDetail(kind, row.id), "link row-title");
    content.append(title, el("p", [row.source, row.topic, row.translationStatus === "机器翻译" ? "机译" : row.translationStatus === "标题已校对" ? "标题已校对" : ""].filter(Boolean).join(" · "), "sub event-meta"));
    if (summary) content.append(el("p", row.summary || "", "summary"));
    if (kind === "news") {
      content.append(el("p", "预测 · " + (row.conclusion || "等待分析"), "conclusion" + (row.stars < 3 ? " low-impact" : "")),
        el("p", "实际 · " + (row.actualText || "等待发布时点行情"), "sub actual-live"));
      content.querySelector(".actual-live").hidden = !row.reactions?.length;
    }
    item.append(rail, content);
    return item;
  });
}

function updateNewsRows(target, rows, summary) {
  const order = rows.map((row) => row.id).join("|");
  if (target.dataset.order !== order || target.children.length !== rows.length || !target.firstElementChild?.matches("article.row")) {
    target.dataset.order = order;
    target.replaceChildren(...newsRows(rows, "news", summary));
    return;
  }
  rows.forEach((row, index) => {
    const card = target.children[index];
    card.classList.toggle("new-event", freshNews.get(row.id) > Date.now());
    card.querySelector(".stars").replaceWith(starsBadge(row.stars));
    card.querySelector(".event-time").textContent = labelTime(row);
    card.querySelector(".row-title").textContent = row.title;
    card.querySelector(".event-meta").textContent = [row.source, row.topic, row.translationStatus === "机器翻译" ? "机译" : row.translationStatus === "标题已校对" ? "标题已校对" : ""].filter(Boolean).join(" · ");
    card.querySelector(".conclusion").textContent = "预测 · " + (row.conclusion || "等待分析");
    card.querySelector(".conclusion").classList.toggle("low-impact", row.stars < 3);
    card.querySelector(".actual-live").textContent = "实际 · " + (row.actualText || "等待发布时点行情");
    card.querySelector(".actual-live").hidden = !row.reactions?.length;
    if (summary) card.querySelector(".summary").textContent = row.summary || "";
  });
}

function renderNewsContext() {
  $("news-watch").replaceChildren(...anchorCodes.map((code) => {
    const item = state.instruments[code], row = state.quotes[code];
    const card = el("div", null, "context-quote");
    card.append(button(item?.name || code, () => openDetail("quote", code), "link"),
      el("strong", row ? number(row.price) : "—"),
      el("span", row ? time(row.time) : "待行情", "sub"), change(row?.day));
    return card;
  }));
  const events = upcoming(3);
  $("news-upcoming").replaceChildren(...(events.length ? events.map((row) => {
    const card = el("div", null, "context-release");
    card.append(button(row.title, () => openDetail("calendar", row.id), "link"),
      el("p", time(row.scheduled) + " · " + remaining(Math.max(0, Math.floor(row.scheduled - serverTime))), "sub"));
    return card;
  }) : [empty("暂无已收录的近期发布")]));
  const pending = state.alerts.filter((row) => !row.acked && serverTime - row.published < 1800).length;
  $("news-reminders").replaceChildren(el("p", pending ? pending + " 条近期提醒待确认" : "暂无近期提醒待确认", "context-note"),
    el("p", "新闻从 3 星开始提醒，点击提示可直接定位。", "context-note"));
}

function upcoming(limit) {
  return state.calendar.filter((item) => item.scheduled >= serverTime || (
    item.precision === "date" && serverTime - item.scheduled < 86400
  )).slice(0, limit);
}

function renderHome() {
  const news = (state.headlines || state.news.filter((item) => item.stars >= 4)).slice(0, 5);
  const rows = news.length ? news : state.news.slice(0, 5);
  const calendar = upcoming(5);
  const items = state.settings.watch.map((id) => state.instruments[id]).filter(Boolean);
  if (rows.length) updateNewsRows($("home-news"), rows, false);
  else $("home-news").replaceChildren(empty("等待官方资讯源，状态可在「数据源」查看。"));
  $("home-calendar").replaceChildren(...(calendar.length ? newsRows(calendar, "calendar") : [empty("当前没有已收录的近期发布。")]));
  $("watch-rows").replaceChildren(items.length ? quoteTable(items, true) : empty("在全球行情中添加自选。"));
}

function renderMarket() {
  $("important-quotes").replaceChildren(quoteTable(anchorCodes.map(id => state.instruments[id]).filter(Boolean), true));
  const market = $("market-filter").value;
  const kind = $("kind-filter").value;
  const query = $("quote-search").value.trim().toLowerCase();
  const onlyWatch = $("only-watch").checked;
  const filter = (item) => (!market || item.market === market) &&
    (item.id + " " + item.name).toLowerCase().includes(query);
  if (kind === "期权") {
    const options = Object.values(state.options).flat().filter((item) => filter(item) && (!onlyWatch || state.settings.watch.includes(item.id)));
    $("market-count").textContent = options.length + " 个期权合约";
    $("market-pages").replaceChildren();
    $("market-rows").replaceChildren(options.length ? table(
      ["合约", "市场", "买价", "卖价", "中间价", "隐波", "成交量", "持仓量", "快照时间"],
      options.map((row) => [
        titleCell(row.name, row.id, () => openOption(row)), row.market, number(row.bid), number(row.ask),
        number(row.price) + " " + row.currency, row.iv == null ? "—" : number(row.iv) + "%",
        number(row.volume), number(row.interest), row.source + " · " + time(row.time),
      ]),
    ) : empty("没有匹配的期权快照。授权期权接入后也会在此显示。"));
    return;
  }
  const items = Object.values(state.instruments).filter((item) => filter(item) &&
    (!kind || item.kind === kind) && (!onlyWatch || state.settings.watch.includes(item.id)));
  const sort = $("quote-sort").value;
  if (sort !== "original") {
    const value = (item) => {
      const row = state.quotes[item.id];
      if (sort === "loss") return row?.day == null ? -Infinity : -row.day;
      if (sort === "day") return row?.day ?? -Infinity;
      const move = row?.moves?.[sort.slice(1) + "m"];
      return move == null ? -Infinity : Math.abs(move);
    };
    items.sort((a, b) => value(b) - value(a));
  }
  const pageCount = Math.max(1, Math.ceil(items.length / 22));
  page = Math.min(page, pageCount);
  const visible = items.slice((page - 1) * 22, page * 22);
  $("market-count").textContent = items.filter((item) => state.quotes[item.id]).length + " / " + items.length + " 有报价";
  $("market-rows").replaceChildren(visible.length ? quoteTable(visible) : empty("没有匹配的标的。"));
  const prev = button("上一页", () => { page -= 1; renderMarket(); });
  const next = button("下一页", () => { page += 1; renderMarket(); });
  prev.disabled = page === 1;
  next.disabled = page === pageCount;
  $("market-pages").replaceChildren(...(pageCount > 1 ? [prev, el("span", page + " / " + pageCount, "muted"), next] : []));
}

function sectorQuery() {
  return new URLSearchParams({market: $("sector-market").value, window: $("sector-window").value, kind: boardKind,
    page: sectorPage, size: 40, q: $("sector-query").value.trim(), source: $("sector-source").value,
    level: $("sector-level").value, coverage: $("sector-coverage").value}).toString();
}

async function renderSectors() {
  if (sectorBusy) {sectorAgain = true; return;}
  sectorBusy = true;
  sectorAgain = false;
  const request = ++boardRequest;
  const query = sectorQuery();
  try {
    sectorFetchTime = Date.now();
    const result = await api("/api/boards?" + query);
    if (request !== boardRequest || !["sectors", "market"].includes(activeTab) || query !== sectorQuery()) return;
    const pages = Math.max(1, Math.ceil(result.total / 40));
    if (sectorPage > pages) {sectorPage = pages; sectorAgain = true; return;}
    updateSelect($("sector-source"), (result.sourceOptions || []).map((row) => [row.id, row.name]), [["", "优先来源"], ["all", "全部来源"]]);
    updateSelect($("sector-level"), (result.levels || []).map((level) => [String(level), level + " 级行业"]), [["", "全部层级"]]);
    $("sector-level").disabled = boardKind !== "industry";
    $("sector-status").textContent = result.status.map((row) => [
      row.market, row.schedule, row.lastCheck ? "最近核对 " + time(row.lastCheck) : "等待首次核对",
      row.updated + "/" + row.sources + " 项来源", row.errors ? row.errors + " 项待重试" : "",
      row.memberPending ? row.memberPending + " 个板块成分待补全" : "",
      row.catalogMissing ? "来源目录仍缺 " + row.catalogMissing + " 项" : "",
      row.calendar === false ? "该年休市表待更新" : "",
    ].filter(Boolean).join(" · ")).join("　｜　");
    $("sector-rows").replaceChildren(result.rows.length ? table(
      ["板块 / 分类来源", "板块涨跌", "成分样本", "有效报价", "成分状态", "上涨 / 下跌"],
      result.rows.map((row) => [
        titleCell(row.name, [row.market, row.source, row.level ? row.level + " 级" : "", row.asOf].filter(Boolean).join(" · "), () => openSector(row)),
        el("div", null, "board-return"), change(row.average), titleCell(row.quoted + " / " + row.count + (row.membershipComplete ? "" : "+"), row.quoteTime ? "截至 " + time(row.quoteTime) : "待可比行情"),
        row.membershipComplete ? row.membershipCurrent ? "已取齐" : "待当日核对" : "待补全",
        row.quoted ? row.up + " / " + row.down : "—",
      ]).map((cells, index) => {
        const row = result.rows[index];
        cells[1].append(change(row.change), el("span", row.benchmark ? "指数 " + row.benchmark.date : row.rankingBasis || "待行情", "sub"));
        return cells;
      }),
    ) : empty("当前市场暂无此类公开板块。"));
    $("sector-count").textContent = result.total + " 个板块";
    const previous = button("上一页", () => {sectorPage -= 1; renderSectors();});
    const next = button("下一页", () => {sectorPage += 1; renderSectors();});
    previous.disabled = sectorPage <= 1; next.disabled = sectorPage >= pages;
    $("sector-pages").replaceChildren(previous, el("span", sectorPage + " / " + pages, "sub"), next);
  } catch {
    if (request === boardRequest) $("sector-rows").replaceChildren(empty("读取板块失败，连接恢复后会刷新。"));
  } finally {
    sectorBusy = false;
    if (sectorAgain && ["sectors", "market"].includes(activeTab)) {sectorAgain = false; renderSectors();}
  }
}

async function renderMacro() {
  if (macroFetching) return;
  macroFetching = true;
  macroFetchTime = Date.now();
  const scope = $("calendar-scope").value;
  try {
    const [monitor, calendar] = await Promise.all([
      api("/api/releases?scope=upcoming&size=30"),
      api("/api/releases?" + new URLSearchParams({scope, page: calendarPage, size: 30, q: $("calendar-query").value.trim()})),
    ]);
    if (activeTab !== "macro") return;
    const rows = monitor.rows.flatMap((event) => event.metrics.map((metric) => ({...metric, event})));
    $("macro-rows").replaceChildren(rows.length ? table(["指标", "公布值", "预期", "前值", "公布时间 / 状态"], rows.map((row) => [
      titleCell(row.name, row.conclusion || "等待公布后分析", () => openDetail("metric", row.id)),
      metricValue(row.value, row.unit), metricValue(row.expected, row.unit), metricValue(row.previous, row.unit),
      el("div", (row.published ? "公布 " : "计划 ") + time(row.published || row.event.scheduled, true) + " · " + row.event.status +
        (row.event.countdown ? " · 剩余 " + remaining(row.event.countdown) : "")),
    ])) : empty("近期没有已收录的待发布指标。"));
    const latest = Object.values(state.macro).filter((row) => typeof row.value === "number");
    $("macro-latest").replaceChildren(latest.length ? table(["指标", "公布值 / 观察值", "预期", "前值", "公布时间 / 来源"], latest.map((row) => [
      titleCell(row.name, "", () => openDetail("metric", row.id)),
      metricValue(row.value, row.unit), metricValue(row.expected, row.unit), metricValue(row.previous, row.unit),
      titleCell(row.published ? time(row.published, true) : "公布时刻待核实", row.source || ""),
    ])) : empty("等待金融数据来源"));
    const cards = calendar.rows.map((event) => {
      const card = newsRows([event], "calendar")[0];
      const content = card.querySelector(".row-content");
      content.append(el("p", event.status, "sub"));
      for (const row of event.metrics) content.append(el("p", row.name + " · 公布值 " + metricValue(row.value, row.unit) +
        " · 预期 " + metricValue(row.expected, row.unit) + " · 前值 " + metricValue(row.previous, row.unit), "sub"));
      return card;
    });
    $("calendar-rows").replaceChildren(...(cards.length ? cards : [empty("此范围暂无已收录事件。")]));
    const pages = Math.max(1, Math.ceil(calendar.total / 30));
    const prev = button("上一页", () => {calendarPage -= 1; renderMacro();});
    const next = button("下一页", () => {calendarPage += 1; renderMacro();});
    prev.disabled = calendarPage <= 1;
    next.disabled = calendarPage >= pages;
    $("calendar-pages").replaceChildren(prev, el("span", calendarPage + " / " + pages + " · " + calendar.total + " 条", "sub"), next);
  } catch (error) {
    if (!$("macro-rows").children.length) $("macro-rows").replaceChildren(empty(error.message));
  } finally {
    macroFetching = false;
  }
}

async function renderNews() {
  if (newsBusy) {newsAgain = true; return;}
  newsBusy = true;
  const request = ++newsRequest;
  newsFetchTime = Date.now();
  const params = new URLSearchParams({
    stars: $("news-level").value || "0", topic: $("news-topic").value, kind: $("news-kind").value,
    q: $("news-search").value.trim(), page: newsPage, size: 35,
  });
  try {
    const data = await api("/api/news?" + params);
    if (request !== newsRequest || activeTab !== "news") return;
    const pages = Math.max(1, Math.ceil(data.total / 35));
    if (newsPage > pages) {
      newsPage = pages;
      return renderNews();
    }
    updateSelect($("news-topic"), data.topics.map((topic) => [topic, topic]), [["", "全部主题"]]);
    $("news-count").textContent = data.total + " 条";
    $("news-grading").replaceChildren(...Object.entries(data.grading || {}).map(([stars, rule]) =>
      el("p", stars + " 星 · " + rule + " · 当前 " + (data.grades?.[stars] || 0) + " 条", "sub")));
    const translation = data.translation;
    $("news-zh-status").textContent = translation?.available === false ? "本机翻译暂不可用"
      : translation?.pending ? "中文译文待处理 " + translation.pending : "外文新闻本机翻译";
    if (data.rows.length) updateNewsRows($("news-rows"), data.rows, true);
    else $("news-rows").replaceChildren(empty("当前没有匹配的新闻。可切换星级、来源或主题。"));
    const previous = button("上一页", () => { newsPage -= 1; renderNews(); });
    const next = button("下一页", () => { newsPage += 1; renderNews(); });
    previous.disabled = newsPage === 1;
    next.disabled = newsPage === pages;
    $("news-pages").replaceChildren(...(pages > 1 ? [previous, el("span", newsPage + " / " + pages, "muted"), next] : []));
  } catch (error) {
    if (request === newsRequest && !$("news-rows").children.length) $("news-rows").replaceChildren(empty("读取新闻失败，连接恢复后自动更新。"));
  } finally {
    newsBusy = false;
    if (newsAgain && activeTab === "news") {newsAgain = false; renderNews();}
  }
}

function alertTarget(row) {
  if (row.target && ["quote", "news", "calendar"].includes(row.type)) return () => openDetail(row.type, row.target);
  return () => {
    showDialog(row.title);
    $("detail-body").replaceChildren(el("p", row.summary), el("p", time(row.published), "sub"));
  };
}

function ack(row) {
  return send("/api/ack", {id: row.id}, "已确认");
}

function renderAlertStrip() {
  const urgent = state.alerts.filter((row) => row.level === "P0" && !row.acked && serverTime - row.published <= 1800);
  const container = $("alert-strip");
  container.hidden = !urgent.length;
  if (!urgent.length) {
    container.replaceChildren();
    container.dataset.key = "";
    return;
  }
  const alert = urgent[0];
  const key = [alert.id, urgent.length, alert.title].join("|");
  if (key === container.dataset.key) return;
  container.dataset.key = key;
  container.replaceChildren(badge(urgent.length + " 条 P0", "p0"), el("span", alert.title, "alert-title"),
    button("查看", alertTarget(alert)), button("确认", () => ack(alert), "primary"));
}

function renderAlertRows() {
  const rows = state.alerts.slice(0, 35);
  $("alert-rows").replaceChildren(...(rows.length ? rows.map((row) => {
    const article = el("article", null, "row");
    const content = el("div", null, "row-content");
    const dispatch = Object.entries(row.delivery).map(([name, status]) => name + " " + status.status).join(" · ");
    content.append(button(row.title, alertTarget(row), "link row-title"),
      el("p", [time(row.published), row.acked ? "确认 " + time(row.acked) : "待确认", dispatch].filter(Boolean).join(" · "), "sub"),
      el("p", row.summary, "summary"));
    article.append(badge(row.level, row.level.toLowerCase()), content);
    if (!row.acked) article.append(button("确认", () => ack(row)));
    return article;
  }) : [empty("暂无预警记录，可用右上方按钮测试。")]));
}

function editRule(rule = {}) {
  const form = $("rule-form");
  form.reset();
  for (const key of ["id", "code", "window", "direction", "threshold", "unit", "level", "cooldown"]) {
    if (rule[key] !== undefined) form.elements.namedItem(key).value = rule[key];
  }
  form.elements.namedItem("enabled").checked = rule.enabled ?? true;
  form.elements.namedItem("reference").checked = rule.reference ?? false;
  $("rule-submit").textContent = rule.id ? "保存规则" : "新增规则";
}

function renderRules() {
  const rules = state.settings.rules;
  $("rule-rows").replaceChildren(rules.length ? table(
    ["标的", "窗口", "方向 / 阈值", "等级", "冷却", "状态", "操作"],
    rules.map((rule) => {
      const actions = el("div");
      const toggle = button(rule.enabled ? "停用" : "启用", () => send("/api/settings", {...rule, action: "rule", enabled: !rule.enabled}));
      actions.append(button("编辑", () => editRule(rule)), " ", toggle, " ",
        button("删除", async () => {
          if (await send("/api/settings", {action: "rule_delete", id: rule.id}, "已删除规则") &&
            $("rule-form").elements.namedItem("id").value === rule.id) editRule();
        }));
      return [state.instruments[rule.code]?.name || rule.code, windows[rule.window],
        directions[rule.direction] + " " + rule.threshold + rule.unit, rule.level,
        rule.cooldown + " 分钟", rule.enabled ? (rule.reference ? "启用 · 含参考 P1" : "启用") : "停用", actions];
    }),
  ) : empty("暂无规则。"));
  $("channels").replaceChildren(...Object.entries(state.channels).map(([name, status]) => badge(name + " · " + status)));
}

function renderSources() {
  const rows = Object.values(state.sources);
  $("coverage").textContent = Object.keys(state.quotes).length + " / " + Object.keys(state.instruments).length + " 有报价";
  const labels = {ok: ["正常", "ok"], partial: ["部分覆盖", "warn"], loading: ["连接中", ""], off: ["离线", ""], error: ["异常", "warn"]};
  $("source-rows").replaceChildren(rows.length ? table(["数据源", "状态", "本轮数据", "采集间隔", "上次成功", "说明"],
    rows.map((row) => [row.name, badge(...(labels[row.state] || ["未知", ""])), row.count, row.interval ? row.interval + " 秒" : "—",
      time(row.lastSuccess), row.message]),
  ) : empty("正在启动数据源。"));
}

function renderTab(changed) {
  const needs = (...keys) => !changed || keys.some((key) => changed.includes(key));
  if (activeTab === "home" && needs("news", "headlines", "calendar", "quotes", "settings", "instruments")) renderHome();
  if (activeTab === "market" && needs("quotes", "options", "settings", "instruments")) renderMarket();
  if (["sectors", "market"].includes(activeTab) && needs("quotes", "boardUpdate")) renderSectors();
  if (activeTab === "macro" && needs("macro", "calendar")) renderMacro();
  if (activeTab === "news") {
    if (needs("news")) renderNews();
    if (needs("quotes", "instruments", "calendar", "alerts")) renderNewsContext();
  }
  if (activeTab === "alerts") {
    if (needs("alerts")) renderAlertRows();
    if (needs("settings", "instruments", "channels")) renderRules();
  }
  if (activeTab === "sources" && needs("sources", "quotes", "instruments")) renderSources();
}

function showDialog(title) {
  clearTimeout(detailTimer);
  pendingDetail = null;
  boardDetail = null;
  $("detail-title").textContent = title;
  if (!$("detail").open) $("detail").showModal();
  $("live-notice").classList.add("dialog-notice");
  $("detail").querySelector(".dialog-head").append($("live-notice"));
}

function fact(label, value) {
  const item = el("div", null, "fact");
  item.append(el("span", label, "sub"), el("strong", value));
  return item;
}

function metricValue(value, unit) {
  return value == null ? "—" : number(value, 4) + " " + (unit || "");
}

function chart(points, xLabel) {
  if (points.length < 2) return null;
  const ns = "http://www.w3.org/2000/svg";
  const y = points.map((p) => p[1]);
  const min = Math.min(...y);
  const max = Math.max(...y);
  const span = max - min || 1;
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 650 130");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("class", "chart");
  svg.setAttribute("aria-label", "走势 " + number(min) + " 至 " + number(max));
  svg.setAttribute("role", "img");
  const line = document.createElementNS(ns, "polyline");
  line.setAttribute("points", points.map((p, i) => (8 + i * 634 / (points.length - 1)) + "," + (120 - (p[1] - min) * 108 / span)).join(" "));
  svg.append(line);
  const holder = el("div");
  holder.append(svg, el("p", xLabel(points[0][0]) + " → " + xLabel(points.at(-1)[0]) + " · 范围 " + number(min) + " 至 " + number(max), "sub"));
  return holder;
}

function section(title, ...content) {
  const result = el("section");
  result.append(el("h3", title), ...content);
  return result;
}

function metricDetails(metric) {
  const facts = el("div", null, "facts");
  const surprise = metric.surprise ?? (metric.value != null && metric.expected != null ? metric.value - metric.expected : null);
  facts.append(fact("公布值", metricValue(metric.value, metric.unit)), fact("预期", metricValue(metric.expected, metric.unit)),
    fact("前值", metricValue(metric.previous, metric.unit)), fact("实际减预期", metricValue(surprise, metric.unit)),
    fact("公布时间", time(metric.published, true)), fact("预期来源", metric.expectedSource || "尚未取得同口径预期"));
  const series = chart(metric.series || [], (label) => label);
  return series ? [facts, section("近期观察值", series)] : [facts];
}

function originLink(row) {
  if (!row.link || !row.link.startsWith("https://")) return null;
  const link = el("a", "查看原始来源 ↗");
  link.href = row.link;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

function analyze(row) {
  const body = $("detail-body");
  body.replaceChildren();
  const labels = el("div", null, "facts");
  if (row.stars) labels.append(starsBadge(row.stars));
  else if (row.level) labels.append(badge(levelName[row.level], row.level.toLowerCase()));
  for (const text of [row.market, row.topic, row.type === "metric" ? time(row.metric?.published, true) : labelTime(row), row.source]) {
    if (text && text !== "—") labels.append(badge(text));
  }
  body.append(labels);
  if (row.stars && row.analysis?.bias) {
    const analysis = row.analysis;
    const assessment = {direction: "方向判断", risk: "波动风险", limited: "直接冲击较小"}[analysis.assessment];
    body.append(section("预测方向", el("p", row.prediction?.conclusion || analysis.bias, "conclusion"),
      el("p", [assessment, "预期影响 " + analysis.strength, analysis.horizon, "判断信心 " + analysis.confidence].filter(Boolean).join(" · "), "sub")));
    if (row.prediction?.created) body.append(el("p", (row.prediction.timing || "预测") + " · 生成 " + time(row.prediction.created), "sub"));
    if (row.prediction?.basis) body.append(section("预测依据", el("p", row.prediction.basis)));
    if (row.prediction?.revisionReason) body.append(el("p", row.prediction.revisionReason, "sub"));
    if (row.predictionHistory?.length) {
      const previous = el("details", null, "prediction-history");
      previous.append(el("summary", "查看校订前判断"));
      for (const item of row.predictionHistory) previous.append(el("p", time(item.created, true) + " · " + item.conclusion, "sub"));
      body.append(previous);
    }
  }
  if (row.reason) body.append(section(row.stars ? "星级与判断依据" : "评级理由", el("p", row.reason), el("p", row.gradeRule || "", "sub")));
  if (row.evidence?.length) {
    const evidence = row.evidence.map((fact) => {
      const item = el("div", null, "evidence");
      item.append(el("p", [fact.source, time(fact.time)].filter((x) => x && x !== "—").join(" · "), "sub"),
        el("p", fact.text));
      const link = originLink(fact);
      if (link) item.append(link);
      return item;
    });
    body.append(section("可核对来源", ...evidence));
  }
  if (row.summary) body.append(section("事件内容", el("p", row.summary), el("p", "摘要为来源原文的中文呈现，机译内容保留必要专名与标的代码。", "sub")));
  if (row.metric) body.append(...metricDetails(row.metric));
  if (row.analysis) {
    const analysis = row.analysis;
    const names = analysis.assetNames || [];
    if (analysis.bias && !row.stars) body.append(section("影响判断", el("p", analysis.bias)));
    body.append(section("市场传导", el("p", analysis.path), el("p", analysis.watch)),
      section("关注与验证", ...(names.length ? [el("p", "关注资产 " + names.join("、"))] : []),
        ...(!row.stars ? [el("p", analysis.horizon + " · " + analysis.confidence)] : []), el("p", analysis.caveat)));
  }
  if (row.reactions?.length && row.type !== "calendar") {
    const grid = table(["资产 / 预测", "发布至今", "预测生成后", "预测对照", "5 分钟", "30 分钟", "最新报价时间"], row.reactions.map((item) => [
      item.name + " " + item.prediction, change(item.now), change(item.predictionNow), item.outcome, change(item.m5), change(item.m30), time(item.quoteTime),
    ]));
    const scroll = el("div", null, "scroll-table");
    scroll.append(grid);
    body.append(section("实际市场反应 · 每秒核对", scroll, el("p", "按发布时点附近基准价计算。此处记录同时发生的市场变动，因果归属需结合其他消息。", "sub")));
  }
  const link = originLink(row);
  if (link && !row.evidence?.length) body.append(link);
}

function showQuote(row) {
  const quote = row.quote;
  const body = $("detail-body");
  body.replaceChildren();
  const facts = el("div", null, "facts");
  facts.append(fact("最新", quote ? number(quote.price) + " " + row.currency : "—"),
    fact("日涨跌", percent(quote?.day)), fact("1 分钟", percent(quote?.moves?.["1m"])),
    fact("5 分钟", percent(quote?.moves?.["5m"])), fact("15 分钟", percent(quote?.moves?.["15m"])));
  body.append(qualityBadge(quote), facts);
  if (quote) body.append(el("p", [quote.source, quote.date || time(quote.time), quote.baseline, quote.contract].filter(Boolean).join(" · "), "sub"));
  const trend = chart(row.points, time);
  if (trend) body.append(section("本地短时走势", trend));
  const control = button("为此标的添加预警", () => {
    $("detail").close();
    show("alerts");
    editRule({code: row.id});
    $("rule-form").scrollIntoView({block: "center"});
  });
  body.append(button("打开 K 线", () => {
    $("detail").close();
    window.marketTerminal?.pick(row);
  }), " ", control);
}

async function openDetail(kind, id) {
  const request = ++detailVersion;
  showDialog("详情");
  $("detail-body").replaceChildren(el("p", "正在读取…", "muted"));
  await loadDetail(kind, id, request);
}

async function loadDetail(kind, id, request) {
  const started = Date.now();
  try {
    const row = await api("/api/detail?" + new URLSearchParams({kind, id}));
    if (detailVersion !== request || !$("detail").open) return;
    $("detail-title").textContent = row.title || row.name;
    const position = $("detail").scrollTop;
    if (kind === "quote") showQuote(row);
    else {
      analyze(row);
    }
    $("detail").scrollTop = position;
    pendingDetail = {kind, id, request};
  } catch (error) {
    if (detailVersion === request) {
      if (!$("detail-body").children.length) $("detail-body").replaceChildren(el("p", error.message));
      pendingDetail = {kind, id, request};
    }
  } finally {
    if (detailVersion === request && $("detail").open && pendingDetail?.request === request) {
      clearTimeout(detailTimer);
      detailTimer = setTimeout(() => loadDetail(kind, id, request), Math.max(0, 1000 - (Date.now() - started)));
    }
  }
}

function openOption(row) {
  ++detailVersion;
  showDialog(row.name);
  const facts = el("div", null, "facts");
  facts.append(fact("买价", number(row.bid)), fact("卖价", number(row.ask)), fact("中间价", metricValue(row.price, row.currency)),
    fact("隐含波动率", metricValue(row.iv, "%")), fact("成交量", number(row.volume)), fact("持仓量", number(row.interest)));
  $("detail-body").replaceChildren(qualityBadge(row), facts, el("p", row.source + " · " + time(row.time), "sub"));
}

function openSector(sector) {
  ++detailVersion;
  showDialog(sector.market + " · " + sector.name);
  const body = $("detail-body");
  const rows = el("div", null, "scroll-table");
  const paging = el("div", null, "controls");
  const status = el("p", "读取成分行情…", "hint");
  const commands = el("div", null, "controls");
  commands.append(button("查看成分标的", () => {
    $("detail").close();
    window.marketTerminal.openBoard(sector);
  }, "link"));
  const link = originLink(sector);
  if (link) commands.append(link);
  body.replaceChildren(
    el("p", [sector.source, sector.asOf ? "来源数据日 " + sector.asOf : "", sector.checked ? "目录核对 " + time(sector.checked, true) : "",
      sector.membershipChecked ? "成分核对 " + time(sector.membershipChecked, true) : "", sector.membershipDay ? "所属交易日 " + sector.membershipDay : ""].filter(Boolean).join(" · "), "hint"),
    ...(typeof sector.count === "number" ? [el("p", "成分等权 " + percent(sector.average) + " · 行情覆盖 " + sector.quoted + " / " + sector.count)] : []),
    commands, status, rows, paging);
  boardDetail = {id: sector.id, window: $("sector-window").value, page: 1, rows, paging, status, request: 0, fetched: 0};
  readBoardMembers(boardDetail);
}

async function readBoardMembers(view) {
  const request = ++view.request;
  view.fetched = Date.now();
  try {
    const data = await api("/api/board-members?" + new URLSearchParams({id: view.id, page: view.page, window: view.window, size: 24}));
    if (boardDetail !== view || view.request !== request || !$("detail").open) return;
    const quotes = data.rows.filter((row) => row.quote).length;
    view.status.textContent = data.total.toLocaleString() + " 个成分 · 本页 " + quotes + " 个有报价" +
      (data.membershipStatus ? " · " + data.membershipStatus : "") + (data.queued ? " · 正在补取行情" : "");
    const signature = JSON.stringify(data.rows.map((row) => [row.id, row.quote?.time, row.quote?.price, row.quote?.day, row.change]));
    if (view.signature !== signature) {
      view.signature = signature;
      const headers = ["成分标的", "最新价", "日涨跌"];
      if (view.window !== "day") headers.push(view.window === "5m" ? "近 5 分钟" : "近 5 个交易日");
      headers.push("报价时间 / 来源");
      view.rows.replaceChildren(data.rows.length ? table(headers, data.rows.map((row) => {
        const quote = row.quote;
        const source = el("div", quote ? time(quote.time) : "—");
        if (quote) source.append(el("span", [quote.source, availability(quote)[0]].filter(Boolean).join(" · "), "sub"));
        return [titleCell(row.name, row.code, () => {
          $("detail").close();
          window.marketTerminal.pick(row);
        }), quote ? number(quote.price) + " " + row.currency : "—", change(quote?.day),
        ...(view.window === "day" ? [] : [change(row.change)]), source];
      })) : empty("当前目录里暂无可查看的成分。"));
    }
    const pages = Math.max(1, Math.ceil(data.total / data.size));
    const pagingKey = view.page + "/" + pages;
    if (view.pagingKey !== pagingKey) {
      view.pagingKey = pagingKey;
      const previous = button("上一页", () => { view.page -= 1; readBoardMembers(view); });
      const next = button("下一页", () => { view.page += 1; readBoardMembers(view); });
      previous.disabled = view.page <= 1;
      next.disabled = view.page >= pages;
      view.paging.replaceChildren(...(pages > 1 ? [previous, el("span", pagingKey, "muted"), next] : []));
    }
  } catch {
    if (boardDetail === view && view.request === request) view.status.textContent = "成分行情暂时无法读取";
  }
}

function readSeen() {
  try {
    return new Set(JSON.parse(localStorage.getItem("dashboard-notices") || "[]"));
  } catch {
    return new Set();
  }
}

async function browserNotices() {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  for (const row of state.alerts) {
    const noticed = row.noticeTime || row.published;
    if (row.acked || ["news", "calendar"].includes(row.type) && row.stars < 3 || noticed < bootTime - 3 || serverTime - noticed > 130 || notificationsSeen.has(row.id)) continue;
    notificationsSeen.add(row.id);
    const title = row.level + " · " + row.title;
    const options = {body: row.summary, tag: row.id, data: {kind: row.type, id: row.target}};
    try {
      const worker = "serviceWorker" in navigator ? await navigator.serviceWorker.getRegistration() : null;
      if (worker?.active) await worker.showNotification(title, options);
      else {
        const notice = new Notification(title, options);
        notice.onclick = () => { window.focus(); alertTarget(row)(); notice.close(); };
      }
      localStorage.setItem("dashboard-notices", JSON.stringify([...notificationsSeen].slice(-180)));
    } catch {
      notificationsSeen.delete(row.id);
    }
  }
}

function updateConnection() {
  const age = Date.now() - lastFrame;
  $("connection").textContent = lastFrame && age < 3200 ? "每秒更新 · 已连接" : lastFrame ? "连接中断 · 重连中" : "连接本地后台";
}

function receive(frame) {
  lastFrame = Date.now();
  if (frame.epoch === epoch && frame.rev < revision) return;
  epoch = frame.epoch;
  revision = frame.rev;
  serverTime = frame.time;
  $("clock").textContent = time(serverTime) + " 北京时间";
  $("demo-banner").hidden = frame.mode !== "demo";
  updateConnection();
  const changed = Object.keys(frame.data);
  Object.assign(state, frame.data);
  for (const alert of frame.data.alerts || []) {
    if (visualSeen.has(alert.id) || alert.acked || serverTime - (alert.noticeTime || alert.published) > 120) continue;
    visualSeen.add(alert.id);
    if (["news", "calendar"].includes(alert.type) && alert.stars < 3) continue;
    if (alert.type === "news" && alert.target) freshNews.set(alert.target, Date.now() + 10000);
    visualQueue.unshift(alert);
  }
  for (const [id, expires] of freshNews) {if (expires <= Date.now()) freshNews.delete(id);}
  if (!visualNotice) visualNotice = visualQueue.shift() || null;
  if (visualNotice && !document.hidden && $("live-notice").hidden) {
    const label = {news: "新闻", calendar: "财经发布", quote: "行情异动", test: "测试提醒"}[visualNotice.type] || "提醒";
    $("live-notice-open").textContent = label + " · " + visualNotice.title + " · 点击查看";
    $("live-notice").hidden = false;
    clearTimeout(visualTimer);
    visualTimer = setTimeout(() => {$("live-notice").hidden = true; visualNotice = null;}, 8000);
  }
  if (activeTab === "news" && Date.now() - newsFetchTime >= 900 && !changed.includes("news")) changed.push("news");
  if (activeTab === "macro" && Date.now() - macroFetchTime >= 900 && !changed.includes("macro")) changed.push("macro");
  if (["sectors", "market"].includes(activeTab) && Date.now() - sectorFetchTime >= 900 && !changed.includes("boardUpdate")) changed.push("boardUpdate");
  if (boardDetail && $("detail").open && Date.now() - boardDetail.fetched >= 900) readBoardMembers(boardDetail);
  if (changed.includes("sources")) {
    const x = state.sources.x;
    $("news-x-status").textContent = x ? "社交来源" + (x.state === "ok" ? "已连接" : x.state === "off" ? "尚未接入" : "连接中") : "社交来源等待检查";
  }
  const status = Object.values(state.quotes).map((row) => availability(row)[0]).join("|");
  if (status !== quoteStatus && !changed.includes("quotes")) changed.push("quotes");
  quoteStatus = status;
  const next = upcoming(1)[0]?.id || "";
  if (next !== nextRelease && !changed.includes("calendar")) changed.push("calendar");
  nextRelease = next;
  if (changed.some((key) => ["instruments", "macro", "news", "options"].includes(key))) populateSelectors();
  if (changed.includes("settings")) {
    const form = $("preferences-form");
    if (!form.contains(document.activeElement)) {
      form.elements.namedItem("sound").checked = state.settings.sound;
      form.elements.namedItem("lead").value = state.settings.lead;
      form.elements.namedItem("fallback").value = state.settings.fallback;
    }
  }
  renderAnchors();
  renderAlertStrip();
  renderTab(changed);
  window.marketTerminal?.sync(changed);
  if (changed.includes("alerts")) browserNotices();
}

function connect() {
  if ("EventSource" in window) {
    const stream = new EventSource("/api/stream");
    stream.onmessage = (event) => receive(JSON.parse(event.data));
  }
  setInterval(async () => {
    updateConnection();
    if (Date.now() - lastFrame < 2800 || requestPending) return;
    requestPending = true;
    try {
      receive(await api("/api/frame?" + new URLSearchParams({since: revision, epoch})));
    } catch {
      updateConnection();
    } finally {
      requestPending = false;
    }
  }, 1000);
}

document.querySelectorAll("[data-tab]").forEach((item) => item.addEventListener("click", () => show(item.dataset.tab)));
for (const id of ["market-filter", "kind-filter", "quote-sort", "quote-search", "only-watch"]) {
  $(id).addEventListener(id === "quote-search" ? "input" : "change", () => { page = 1; renderMarket(); });
}
for (const id of ["sector-market", "sector-window", "sector-query", "sector-source", "sector-level", "sector-coverage"]) $(id).addEventListener("change", () => {
  if (id === "sector-market") {$("sector-source").value = ""; $("sector-level").value = "";}
  sectorPage = 1; renderSectors();
});
for (const item of document.querySelectorAll("[data-board-kind]")) item.addEventListener("click", () => {
  boardKind = item.dataset.boardKind;
  $("sector-level").value = "";
  sectorPage = 1;
  for (const control of document.querySelectorAll("[data-board-kind]")) {
    control.setAttribute("aria-pressed", String(control === item));
  }
  renderSectors();
});
for (const id of ["news-level", "news-topic", "news-kind"]) $(id).addEventListener("change", () => { newsPage = 1; renderNews(); });
$("calendar-scope").addEventListener("change", () => {calendarPage = 1; renderMacro();});
$("calendar-query").addEventListener("change", () => {calendarPage = 1; renderMacro();});
$("live-notice-dismiss").addEventListener("click", () => {$("live-notice").hidden = true; visualNotice = null; clearTimeout(visualTimer);});
$("live-notice-open").addEventListener("click", () => {
  const notice = visualNotice;
  $("live-notice-dismiss").click();
  if (notice) {freshNews.delete(notice.target); alertTarget(notice)();}
});
$("news-refresh").addEventListener("click", async () => {
  const control = $("news-refresh");
  control.disabled = true; control.textContent = "刷新中…";
  try {await api("/api/refresh-news", {}); newsPage = 1; await renderNews();}
  catch (error) {toast(error.message);}
  finally {control.disabled = false; control.textContent = "刷新新闻";}
});
$("news-search").addEventListener("input", () => {
  clearTimeout(newsSearchTimer);
  newsSearchTimer = setTimeout(() => { newsPage = 1; renderNews(); }, 180);
});
$("detail-close").addEventListener("click", () => $("detail").close());
$("detail").addEventListener("close", () => {
  if (!$("detail").open) {
    detailVersion += 1;
    pendingDetail = null;
    boardDetail = null;
    clearTimeout(detailTimer);
    $("live-notice").classList.remove("dialog-notice");
    document.body.append($("live-notice"));
  }
});
$("test-alert").addEventListener("click", () => send("/api/test-alert", {}, "测试提醒已触发"));
$("rule-reset").addEventListener("click", () => editRule());
$("rule-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const data = Object.fromEntries(new FormData(form));
  data.enabled = form.elements.namedItem("enabled").checked;
  data.reference = form.elements.namedItem("reference").checked;
  if (await send("/api/settings", {...data, action: "rule"}, "已保存规则")) editRule();
});
$("preferences-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  send("/api/settings", {...Object.fromEntries(new FormData(form)), sound: form.elements.namedItem("sound").checked, action: "preferences"}, "已保存通知设置");
});
$("expectation-form").addEventListener("submit", (event) => {
  event.preventDefault();
  send("/api/settings", {...Object.fromEntries(new FormData(event.currentTarget)), action: "expectation"}, "已保存预期");
});
$("permit").addEventListener("click", async () => {
  if (!("Notification" in window)) return toast("当前浏览器环境不支持系统通知。");
  try {
    const result = await Notification.requestPermission();
    if (result === "granted") $("permit").textContent = "系统通知已授权";
    toast(result === "granted" ? "系统通知已开启，可在告警页测试。" : "请在浏览器站点设置中开启通知。");
  } catch {
    toast("浏览器通知授权失败。");
  }
});
if ("Notification" in window && Notification.permission === "granted") $("permit").textContent = "系统通知已授权";
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
  navigator.serviceWorker.addEventListener("message", (event) => {
    if (event.data?.id && ["quote", "news", "calendar"].includes(event.data.kind)) openDetail(event.data.kind, event.data.id);
    else show("alerts");
  });
}
const initial = new URLSearchParams(location.search);
if (initial.get("id") && ["quote", "news", "calendar"].includes(initial.get("kind"))) {
  openDetail(initial.get("kind"), initial.get("id"));
} else if (initial.get("page") === "alerts") show("alerts");
createAnchors();
connect();
if (activeTab === "news") renderNews();
