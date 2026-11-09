"use strict";

window.marketTerminal = (() => {
  const markets = ["A股", "港股", "美股", "加密", "期货", "期权"];
  const times = {"1m": "1 分钟", "5m": "5 分钟", "15m": "15 分钟", "1h": "1 小时", "1d": "日 K", "1w": "周 K"};
  const seconds = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400, "1w": 604800};
  const liveSources = {binance: "Binance 现货", binance_futures: "Binance 合约", okx: "OKX 永续"};
  const size = 32;
  const canvas = $("terminal-overlay");
  const stage = $("terminal-chart");
  const nav = $("terminal-markets");
  const plotMessage = $("terminal-chart-message");
  const rowLabels = new Map();
  let market = markets[0];
  let cryptoSegment = "spot";
  let hkKind = "";
  let totals = {};
  let listingPage = 1;
  let listingRequest = 0;
  let listingSignature = "";
  let listingBoard;
  let listingTimer;
  let selected;
  let period = "1d";
  let seriesSource = "";
  let canLoadOlder = false;
  let olderLoading = false;
  let seriesRequest = 0;
  let drawingRequest = 0;
  let chart, candles, volumes;
  let bars = [];
  let drawings = [];
  let drawMode = "";
  let editingShape = null;
  let firstPoint = null;
  let draft = null;
  let note = "";
  let saving = false;
  let redraw = 0;
  let lastFetch = 0;
  let seriesKey = "";
  let lastQuoteTime = 0;
  let nextClose = 0;
  let indicatorSeries = [];
  let replay = false;
  let replayIndex = 0;
  let replayTimer;
  let paperRequest = 0;
  let paperFetch = 0;
  let paperPending = false;
  let paperReading = false;
  const tools = window.ChartTools;
  const palette = ["#c07816", "#1d78a5", "#8954a1", "#3d8671"];
  for (const tool of tools.drawings) {
    const item = document.createElement("button");
    item.type = "button"; item.dataset.draw = tool.key; item.textContent = tool.label;
    item.setAttribute("aria-pressed", "false");
    $("terminal-drawings").append(item);
  }

  function visibleBars() { return replay ? bars.slice(0, replayIndex + 1) : bars; }

  function renderIndicators() {
    for (const series of indicatorSeries) chart.removeSeries(series);
    indicatorSeries = [];
    const rows = visibleBars();
    const values = tools.studies(rows);
    for (const [selector, pane] of [["chart-indicator", 0], ["chart-oscillator", 1]]) {
      const studies = values[$(selector).value] || [];
      studies.forEach((study, index) => {
        const series = chart.addSeries(window.LightweightCharts.LineSeries, {
          color: palette[index], lineWidth: 1, title: study.name, priceLineVisible: false, lastValueVisible: true,
        }, pane);
        series.setData(rows.flatMap((row, i) => study.values[i] == null ? [] : [{time: row.time, value: study.values[i]}]));
        indicatorSeries.push(series);
      });
    }
    if (chart.panes().length > 1) chart.panes()[1].setHeight(120);
  }

  function displayBars(fit) {
    const rows = visibleBars();
    candles.setData(rows.map(({time, open, high, low, close}) => ({time, open, high, low, close})));
    volumes.setData(rows.filter((row) => row.volume != null).map((row) => ({
      time: row.time, value: row.volume, color: row.close >= row.open ? "#aa303064" : "#11664364",
    })));
    renderIndicators();
    if (fit && rows.length) chart.timeScale().setVisibleLogicalRange({from: Math.max(0, rows.length - 100), to: rows.length + 2});
    ohlc(rows.at(-1));
    requestDraw();
    renderReplay();
    chartStatus();
    renderQuoteCells();
  }

  function pauseReplay() {
    clearInterval(replayTimer); replayTimer = null;
    $("replay-play").textContent = "播放";
  }

  function renderReplay() {
    $("replay-toggle").textContent = replay ? "退出回放" : "进入回放";
    $("replay-tools").hidden = !replay;
    for (const id of ["replay-date", "replay-seek", "replay-play", "replay-next", "replay-speed", "replay-position"]) $(id).disabled = !replay;
    $("replay-position").max = Math.max(0, bars.length - (nextClose > serverTime ? 2 : 1));
    $("replay-position").value = replayIndex;
    const row = visibleBars().at(-1);
    $("replay-status").textContent = replay ? "已显示至 " + time(row?.time) + " · " + (replayIndex + 1) + "/" + bars.length + " 根" : "实时模式";
    if (replay && row && document.activeElement !== $("replay-date")) $("replay-date").value = new Date(((row.end || row.time + tools.seconds[period]) + 28800) * 1000).toISOString().slice(0, 16);
    $("candle-countdown").textContent = tools.countdown(nextClose, serverTime, replay);
  }

  function seekReplay(index) {
    if (!replay || !bars.length) return;
    replayIndex = Math.max(0, Math.min(Number($("replay-position").max), index));
    setMode(""); displayBars(true); readPaper();
  }

  function paperQuery() {
    if (!selected) return null;
    const query = {id: selected.id, mode: replay ? "replay" : "live", period};
    if (!replay) return query;
    return visibleBars().length ? {...query, cursor: visibleBars().at(-1).time} : null;
  }

  function showPaper(data) {
    for (const control of document.querySelectorAll("[data-paper]")) control.disabled = !data.tradable;
    if (!data.tradable) {
      $("paper-summary").textContent = "当前为指数或利率监控值，请选择正股、ETF或合约进行模拟交易";
      $("paper-trades").replaceChildren();
      return;
    }
    $("paper-summary").textContent = ["权益 " + number(data.equity) + " " + data.currency, "持仓 " + number(data.position),
      "均价 " + number(data.entry), "浮盈 " + number(data.unrealized), "已实现 " + number(data.realized), "乘数 " + data.multiplier,
      "撮合价 " + number(data.price), "行情时间 " + time(data.cursor), data.basis].join(" · ");
    $("paper-trades").replaceChildren(table(["时间", "操作", "数量", "成交价"], data.trades.slice(-8).reverse().map((row) =>
      [time(row.cursor), row.action === "buy" ? "买入" : "卖出", number(row.quantity), number(row.price)])));
  }

  async function readPaper() {
    const query = paperQuery();
    if (!query || paperPending || paperReading) return;
    paperReading = true;
    const request = ++paperRequest;
    paperFetch = Date.now();
    try {
      const data = await api("/api/paper?" + new URLSearchParams(query));
      if (request === paperRequest && JSON.stringify(query) === JSON.stringify(paperQuery())) showPaper(data);
    } catch (error) {
      if (request === paperRequest) $("paper-summary").textContent = error.message;
    } finally {
      paperReading = false;
    }
  }

  function renderMarkets() {
    if (!nav.children.length) {
      nav.replaceChildren(...markets.map((name) => {
        const item = button(name, () => chooseMarket(name));
        item.dataset.market = name;
        return item;
      }));
    }
    for (const item of nav.children) {
      const name = item.dataset.market;
      const label = name === "期权" ? "美股期权" : name;
      item.textContent = totals[name] ? label + " " + totals[name].toLocaleString() : label;
      item.setAttribute("aria-pressed", String(market === name));
    }
  }

  function chooseMarket(name) {
    if (market === name && !listingBoard) return;
    market = name;
    setBoard(null);
    hkKind = "";
    cryptoSegment = "spot";
    listingPage = 1;
    $("listing-group").value = "";
    $("listing-query").value = name === "期权" ? "SPY" : "";
    selected = null;
    resetPlot();
    listingSignature = "";
    renderMarkets();
    renderProducts();
    readListing();
  }

  function renderProducts() {
    const control = $("terminal-products");
    control.hidden = market !== "加密" && market !== "港股";
    if (control.hidden) return;
    const crypto = market === "加密";
    const choices = crypto ? [["spot", "现货"], ["contract", "USDT 本位合约"]] :
      [["", "全部"], ["正股", "正股"], ["权证", "窝轮（权证）"], ["牛熊证", "牛熊证"]];
    const signature = [market, cryptoSegment, hkKind].join("|");
    if (control.dataset.signature === signature) return;
    control.dataset.signature = signature;
    control.replaceChildren(...choices.map(([value, label]) => {
      const item = button(label, () => {
        if (crypto) cryptoSegment = value;
        else hkKind = value;
        listingPage = 1;
        $("listing-group").value = "";
        $("listing-query").value = "";
        selected = null;
        resetPlot();
        renderProducts();
        readListing();
      });
      item.setAttribute("aria-pressed", String((crypto ? cryptoSegment : hkKind) === value));
      return item;
    }));
  }

  function setBoard(board) {
    listingBoard = board;
    const filter = $("listing-board");
    filter.hidden = !board;
    filter.replaceChildren(...(board ? [el("span", board.name), button("清除板块筛选", () => chooseMarket(market), "link")] : []));
  }

  function labelText(labels) {
    if (!labels?.length) return "暂无公开归属";
    return labels.slice(0, 2).map((item) => item.name).join("、") + (labels.length > 2 ? " +" + (labels.length - 2) : "");
  }

  function renderClasses(row) {
    const target = $("terminal-classes");
    target.replaceChildren(...(row ? [
      classGroup("概念", row.concepts, row.directoryMarket === "期权" ? "美股" : row.directoryMarket),
      classGroup("行业", row.industries, row.directoryMarket === "期权" ? "美股" : row.directoryMarket),
    ] : []));
  }

  function classGroup(name, labels, market) {
    const area = el("div", null, "class-group");
    area.append(el("strong", name));
    if (!labels?.length) area.append(el("span", "暂无公开归属", "muted"));
    for (const item of labels || []) {
      const text = item.name + (item.detail ? " · " + item.detail : "");
      const node = item.id ? button(text, () => openSector({...item, market, count: "—", quoted: "—"}), "link")
        : el("span", text);
      node.title = [item.source, item.asOf, item.inherited ? "继承标的分类" : ""].filter(Boolean).join(" · ");
      area.append(node);
    }
    return area;
  }

  function listingPrice(row) {
    const quote = latestQuote(row);
    return [quote ? number(quote.price) : "—", quote?.day,
      quote ? [availability(quote)[0], quote.source].filter(Boolean).join(" · ") : row.listSource || "目录"];
  }

  function latestQuote(row) {
    const live = state.quotes[row.id];
    return (live?.time || 0) >= (row.quote?.time || 0) ? live : row.quote;
  }

  function renderQuoteCells() {
    for (const {row, price, move, info, concept, industry} of rowLabels.values()) {
      const [latest, delta, quality] = listingPrice(row);
      price.textContent = latest;
      move.textContent = percent(delta);
      move.className = delta > 0 ? "up" : delta < 0 ? "down" : "muted";
      info.textContent = quality;
      concept.textContent = "概念 " + labelText(row.concepts);
      industry.textContent = "行业 " + labelText(row.industries);
    }
    if (!selected) return;
    const quote = latestQuote(rowLabels.get(selected.id)?.row || selected);
    const watched = watchGroupContains(selected.id);
    $("terminal-watch").disabled = false;
    $("terminal-watch").textContent = watched ? "移除自选" : "加入自选";
    $("terminal-meta").textContent = [
      selected.code || selected.id, selected.exchange, selected.group,
      replay ? number(visibleBars().at(-1)?.close) + " " + selected.currency + " · 历史回放" : quote ? number(quote.price) + " " + selected.currency : "",
      replay ? time(visibleBars().at(-1)?.end || visibleBars().at(-1)?.time) : quote ? availability(quote)[0] : "",
    ].filter(Boolean).join(" · ");
  }

  function renderRows(rows) {
    rowLabels.clear();
    const entries = rows.map((row) => {
      const symbol = titleCell(row.name, [row.code, row.group, row.exchange].filter(Boolean).join(" · "), () => choose(row));
      const price = el("span");
      const move = el("span");
      const info = el("span", "", "sub");
      const concept = el("span", "", "sub");
      const industry = el("span", "", "sub");
      symbol.append(concept, industry);
      if (!listingBoard) {
        const toggle = button(row.watched ? "删除自选" : "加入自选", async () => {
          try {
            await api("/api/settings", {action: "watch", code: row.id, groupId: $("watch-group").value, enabled: !row.watched});
            readListing();
          } catch (error) { toast(error.message); }
        });
        symbol.append(toggle);
      }
      const latest = el("div");
      latest.append(price, " ", move, info);
      rowLabels.set(row.id, {row, price, move, info, concept, industry});
      return [symbol, latest];
    });
    const body = $("listing-rows");
    body.replaceChildren(entries.length ? table(["名称 / 代码", "最新 / 涨跌"], entries)
      : empty("这个筛选下暂无标的。目录状态可在「数据源」查看。"));
    const list = body.querySelectorAll("tbody tr");
    rows.forEach((row, index) => { list[index].dataset.symbol = row.id; });
    highlightSelection();
  }

  function highlightSelection() {
    for (const row of $("listing-rows").querySelectorAll("tbody tr")) row.classList.toggle("selected", row.dataset.symbol === selected?.id);
    renderQuoteCells();
  }

  function watchGroupContains(id) {
    const group = state.settings.watchGroups?.find(group => group.id === $("watch-group").value);
    return (group?.codes || state.settings.watch).includes(id);
  }

  function updateWatchGroups() {
    const groups = state.settings.watchGroups || [{id: "default", name: "默认自选"}];
    updateSelect($("watch-group"), groups.map(group => [group.id, group.name]));
  }

  async function readListing() {
    updateWatchGroups();
    const request = ++listingRequest;
    const params = new URLSearchParams({
      market, group: hkKind || $("listing-group").value, q: $("listing-query").value.trim(),
      segment: market === "加密" ? cryptoSegment : "",
      watch: $("listing-watch").checked ? "1" : "0", watchGroup: $("watch-group").value, page: listingPage, size, board: listingBoard?.id || "",
    });
    try {
      const result = await api("/api/symbols?" + params);
      if (request !== listingRequest) return;
      totals = result.totals;
      renderMarkets();
      const choices = Object.entries(result.groups).map(([group, count]) => [
        group, (group === "权证" ? "窝轮（权证）" : group) + " " + count.toLocaleString(),
      ]);
      updateSelect($("listing-group"), choices, [["", "全部"]]);
      const pageCount = Math.max(1, Math.ceil(result.matched / size));
      if (listingPage > pageCount) {
        listingPage = pageCount;
        return readListing();
      }
      $("listing-coverage").textContent = market + "目录 " + (totals[market] || 0).toLocaleString() + " · 当前 " + result.matched.toLocaleString();
      const signature = JSON.stringify(result.rows.map(({id, watched, watchAlias}) => [id, watched, watchAlias]));
      if (signature !== listingSignature || !$("listing-rows").children.length) {
        listingSignature = signature;
        renderRows(result.rows);
      } else {
        for (const row of result.rows) {
          const cell = rowLabels.get(row.id);
          if (cell) cell.row = row;
        }
      }
      renderQuoteCells();
      applyLiveQuote();
      const current = result.rows.find((row) => row.id === selected?.id);
      if (current && JSON.stringify([current.concepts, current.industries]) !== JSON.stringify([selected.concepts, selected.industries])) {
        selected = {...selected, concepts: current.concepts, industries: current.industries};
        renderClasses(selected);
      }
      if (!selected && result.rows.length) choose(result.rows[0]);
      const prev = button("上一页", () => { listingPage -= 1; readListing(); });
      const next = button("下一页", () => { listingPage += 1; readListing(); });
      prev.disabled = listingPage === 1;
      next.disabled = listingPage === pageCount;
      $("listing-pages").replaceChildren(...(pageCount > 1 ? [prev, el("span", listingPage + " / " + pageCount, "muted"), next] : []));
    } catch (error) {
      if (request === listingRequest && !$("listing-rows").children.length) $("listing-rows").replaceChildren(empty(error.message));
    }
  }

  function initChart() {
    if (chart) return true;
    const lib = window.LightweightCharts;
    if (!lib) {
      showMessage("本地图表组件未加载");
      return false;
    }
    chart = lib.createChart(stage, {
      autoSize: true,
      layout: {background: {type: lib.ColorType.Solid, color: "#fff"}, textColor: "#53636d", attributionLogo: true},
      grid: {vertLines: {color: "#edf1f3"}, horzLines: {color: "#edf1f3"}},
      crosshair: {mode: lib.CrosshairMode.Normal},
      rightPriceScale: {borderColor: "#dce4e9", scaleMargins: {top: .08, bottom: .25}},
      timeScale: {borderColor: "#dce4e9", timeVisible: false, secondsVisible: false, rightOffset: 3},
      localization: {locale: "zh-CN", timeFormatter: (stamp) => time(stamp)},
    });
    candles = chart.addSeries(lib.CandlestickSeries, {
      upColor: "#aa3030", downColor: "#116643", borderUpColor: "#aa3030", borderDownColor: "#116643",
      wickUpColor: "#aa3030", wickDownColor: "#116643",
    });
    volumes = chart.addSeries(lib.HistogramSeries, {priceScaleId: "", priceFormat: {type: "volume"}});
    volumes.priceScale().applyOptions({scaleMargins: {top: .81, bottom: 0}});
    chart.subscribeCrosshairMove((param) => {
      const candle = param.seriesData?.get(candles);
      const volume = param.seriesData?.get(volumes)?.value;
      ohlc(candle ? {...candle, volume} : visibleBars().at(-1));
      requestDraw();
    });
    chart.timeScale().subscribeVisibleLogicalRangeChange(requestDraw);
    new ResizeObserver(requestDraw).observe(stage);
    return true;
  }

  function ohlc(row) {
    $("terminal-ohlc").textContent = row ? [
      time(row.time), "开 " + number(row.open), "高 " + number(row.high), "低 " + number(row.low),
      "收 " + number(row.close), row.volume == null ? "" : "量 " + number(row.volume, 2),
    ].filter(Boolean).join("　") : "—";
  }

  function showMessage(text) {
    plotMessage.textContent = text || "";
    plotMessage.hidden = !text;
  }

  function resetPlot() {
    for (const control of document.querySelectorAll("[data-paper]")) control.disabled = true;
    ++seriesRequest;
    ++drawingRequest;
    setMode("");
    pauseReplay(); replay = false; replayIndex = 0; nextClose = 0; paperRequest += 1;
    bars = [];
    seriesKey = "";
    lastQuoteTime = 0;
    drawings = [];
    renderDrawings();
    if (chart) {
      candles.setData([]);
      volumes.setData([]);
      for (const series of indicatorSeries) chart.removeSeries(series);
      indicatorSeries = [];
    }
    if (!selected) {
      $("terminal-title").textContent = "选择标的";
      $("terminal-meta").textContent = "";
      $("terminal-watch").disabled = true;
      renderClasses(null);
    }
    ohlc(null);
    requestDraw();
    renderReplay();
  }

  function chartStatus() {
    $("chart-load-older").hidden = !canLoadOlder || replay;
    $("chart-load-older").disabled = olderLoading;
    $("replay-toggle").disabled = olderLoading;
    const tool = tools.drawings.find((row) => row.key === drawMode);
    const instruction = tool ? tool.label + " · " + (firstPoint ? "点击第二个端点" : tool.points === 1 ? "点击要标记的位置" : "点击起点") : "";
    const description = replay ? "历史回放 · " + visibleBars().length + " 根 · " + time(visibleBars().at(-1)?.end || visibleBars().at(-1)?.time) : note;
    $("terminal-chart-status").textContent = [description, instruction, drawings.length ? drawings.length + " 条划线已保存" : ""].filter(Boolean).join(" · ");
  }

  async function readSeries(fit, older = false) {
    if (!selected || !initChart() || olderLoading && !fit) return;
    if (older && (!canLoadOlder || !bars.length || replay)) return;
    if (fit) canLoadOlder = false;
    olderLoading = older;
    chartStatus();
    const id = selected.id;
    const request = ++seriesRequest;
    if (fit) showMessage("读取 " + times[period] + "…");
    lastFetch = Date.now();
    try {
      const query = new URLSearchParams({id, period});
      if (older) {
        query.set("before", bars[0].time);
        query.set("source", seriesSource);
      }
      const response = await api("/api/chart?" + query, undefined, 26000);
      if (request !== seriesRequest || id !== selected?.id) return;
      selected = {...selected, ...response.symbol};
      renderClasses(selected);
      const visible = fit ? null : chart.timeScale().getVisibleRange();
      bars = response.bars;
      seriesSource = response.source;
      canLoadOlder = Boolean(response.coverage?.canLoadOlder);
      nextClose = response.nextClose || (bars.at(-1)?.time || 0) + seconds[period];
      if (replay) replayIndex = Math.min(replayIndex, Math.max(0, bars.length - (nextClose > serverTime ? 2 : 1)));
      seriesKey = id + ":" + period;
      lastQuoteTime = 0;
      const price = Math.abs(bars.at(-1)?.close || 1);
      const precision = price < 1 ? Math.min(12, Math.max(4, 3 - Math.floor(Math.log10(price)))) : 2;
      candles.applyOptions({priceFormat: {type: "price", precision, minMove: 10 ** -precision}});
      chart.applyOptions({timeScale: {timeVisible: !["1d", "1w"].includes(period)}});
      displayBars(fit);
      if (!fit && visible && bars.length) {
        chart.timeScale().setVisibleRange(visible);
      }
      ohlc(visibleBars().at(-1));
      note = [response.source, response.quality, bars.length ? bars.length + " 根 · " + time(bars[0].time, true) + " 至 " + time(bars.at(-1).time, true) : "",
        response.coverage?.gaps ? "时间空档 " + response.coverage.gaps + " 处" : "", response.message].filter(Boolean).join(" · ");
      chartStatus();
      showMessage(bars.length ? "" : response.message || "当前周期暂无可用 K 线");
      applyLiveQuote();
      readPaper();
      requestDraw();
    } catch (error) {
      if (request === seriesRequest) {
        note = older ? error.message || "更早历史暂时不可用" : "K 线读取失败";
        chartStatus();
        if (fit || !bars.length) showMessage(error.message);
      }
    } finally {
      if (request === seriesRequest) {
        olderLoading = false;
        chartStatus();
      }
    }
  }

  $("chart-load-older").addEventListener("click", () => readSeries(false, true));

  function applyLiveQuote() {
    if (replay || !selected || seriesKey !== selected.id + ":" + period || !bars.length) return;
    const quote = latestQuote(rowLabels.get(selected.id)?.row || selected);
    if (!quote || quote.quality !== "live" || quote.source !== liveSources[selected.provider] ||
        serverTime - quote.time > 22 || quote.time <= lastQuoteTime) return;
    const current = bars.at(-1);
    if (quote.time < current.time || quote.time >= current.time + seconds[period]) return;
    lastQuoteTime = quote.time;
    const updated = {...current, close: quote.price, high: Math.max(current.high, quote.price), low: Math.min(current.low, quote.price)};
    bars[bars.length - 1] = updated;
    const {time: stamp, open, high, low, close} = updated;
    candles.update({time: stamp, open, high, low, close});
    renderIndicators();
    ohlc(updated);
    requestDraw();
  }

  async function readDrawings(id) {
    const request = ++drawingRequest;
    try {
      const data = await api("/api/drawings?" + new URLSearchParams({id}));
      if (request !== drawingRequest || id !== selected?.id) return;
      drawings = data.drawings;
      renderDrawings();
      chartStatus();
      requestDraw();
    } catch (error) {
      if (request === drawingRequest) toast(error.message);
    }
  }

  function choose(row) {
    if (selected?.id === row.id) return;
    selected = row;
    resetPlot();
    $("terminal-title").textContent = row.name;
    renderClasses(row);
    highlightSelection();
    readSeries(true);
    readPaper();
    readDrawings(row.id);
  }

  function setMode(kind, shapeId = null) {
    editingShape = shapeId;
    drawMode = kind;
    firstPoint = null;
    draft = null;
    canvas.classList.toggle("drawing", Boolean(kind));
    for (const item of document.querySelectorAll("[data-draw]")) item.setAttribute("aria-pressed", String(item.dataset.draw === kind));
    chartStatus();
    requestDraw();
  }

  function snap(stamp) {
    if (!bars.length || stamp < bars[0].time - 600 || stamp > bars.at(-1).time + 604800) return null;
    let left = 0;
    let right = bars.length - 1;
    while (left < right) {
      const mid = (left + right) >> 1;
      if (bars[mid].time < stamp) left = mid + 1;
      else right = mid;
    }
    if (left > 0 && stamp - bars[left - 1].time <= bars[left].time - stamp) left -= 1;
    return bars[left].time;
  }

  function plotWidth() {
    return stage.clientWidth - (chart?.priceScale("right").width() || 0);
  }

  function draw() {
    redraw = 0;
    if (!chart || !stage.clientWidth || !stage.clientHeight) return;
    const width = stage.clientWidth, height = stage.clientHeight, ratio = window.devicePixelRatio || 1;
    const targetWidth = Math.round(width * ratio), targetHeight = Math.round(height * ratio);
    if (canvas.width !== targetWidth) canvas.width = targetWidth;
    if (canvas.height !== targetHeight) canvas.height = targetHeight;
    const ctx = canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const timeScale = chart.timeScale();
    const bottom = chart.panes()[0].getHeight();
    const right = plotWidth();
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, right, bottom);
    ctx.clip();
    ctx.lineWidth = 1.6;
    const tool = tools.drawings.find((row) => row.key === drawMode);
    const preview = firstPoint && draft ? [{kind: drawMode, points: [firstPoint, draft], preview: true}] :
      tool?.points === 1 && draft ? [{kind: drawMode, points: [draft], preview: true}] : [];
    for (const line of [...drawings, ...preview]) {
      ctx.strokeStyle = line.preview ? "#768e9a" : "#185d91";
      ctx.setLineDash(line.kind === "horizontal" || line.preview ? [5, 4] : []);
      const a = line.points[0];
      const y = candles.priceToCoordinate(a[1]);
      if (y == null) continue;
      const at = snap(a[0]);
      const ax = at == null ? null : timeScale.timeToCoordinate(at);
      if (replay && a[0] > visibleBars().at(-1)?.time) continue;
      let points = [[line.kind === "horizontal" ? 0 : ax, y]];
      if (line.points.length > 1) {
        const b = line.points[1];
        const bt = snap(b[0]);
        const bx = bt == null ? null : timeScale.timeToCoordinate(bt);
        const by = candles.priceToCoordinate(b[1]);
        if ([ax, bx, by].some((coord) => coord == null)) continue;
        points.push([bx, by]);
        if (line.kind === "measure") ctx.fillText(percent((b[1] / a[1] - 1) * 100), Math.min(ax, bx) + 4, Math.min(y, by) + 14);
      }
      tools.strokeShape(ctx, line.kind, points, {left: 0, right, top: 0, bottom});
    }
    if (firstPoint) {
      const x = timeScale.timeToCoordinate(firstPoint[0]), y = candles.priceToCoordinate(firstPoint[1]);
      if (x != null && y != null) {ctx.setLineDash([]); ctx.fillStyle = "#185d91"; ctx.beginPath(); ctx.arc(x, y, 4, 0, Math.PI * 2); ctx.fill();}
    }
    ctx.restore();
  }

  function requestDraw() {
    if (!redraw) redraw = requestAnimationFrame(draw);
  }

  function plotPoint(event) {
    if (!chart || !bars.length) return null;
    const bounds = canvas.getBoundingClientRect();
    const x = event.clientX - bounds.left, y = event.clientY - bounds.top;
    if (x < 0 || x >= plotWidth() || y < 0 || y >= chart.panes()[0].getHeight()) return null;
    const logical = chart.timeScale().coordinateToLogical(x);
    if (typeof logical !== "number") return null;
    const stamp = visibleBars()[Math.round(logical)]?.time;
    const price = candles.coordinateToPrice(y);
    if (typeof stamp !== "number" || typeof price !== "number") return null;
    return [stamp, price];
  }

  function renderDrawings() {
    $("saved-drawings").replaceChildren(...drawings.map((line, index) => {
      const group = document.createElement("span");
      group.textContent = (index + 1) + " · " + (tools.drawings.find(tool => tool.key === line.kind)?.label || line.kind) + " ";
      for (const [label, action, disabled] of [
        ["调整", () => setMode(line.kind, line.id), line.locked],
        [line.locked ? "解锁" : "锁定", () => saveDrawing({action: "lock", shapeId: line.id, locked: !line.locked}), false],
        ["删除", () => saveDrawing({action: "remove", shapeId: line.id}), line.locked],
      ]) {
        const control = document.createElement("button");
        control.type = "button";
        control.textContent = label;
        control.disabled = Boolean(disabled);
        control.addEventListener("click", action);
        group.append(control);
      }
      return group;
    }));
  }

  async function saveDrawing(body) {
    if (!selected || saving) return;
    const id = selected.id;
    saving = true;
    try {
      const result = await api("/api/drawings", {id, ...body});
      if (selected?.id === id) {
        drawings = result.drawings;
        renderDrawings();
        chartStatus();
        requestDraw();
      }
    } catch (error) {
      toast(error.message);
    } finally {
      saving = false;
    }
  }

  canvas.addEventListener("pointermove", (event) => {
    if (drawMode) {
      draft = plotPoint(event);
      requestDraw();
    }
  });
  canvas.addEventListener("pointerleave", () => { draft = null; requestDraw(); });
  canvas.addEventListener("pointerdown", (event) => {
    if (!drawMode || saving) return;
    const point = plotPoint(event);
    if (!point) return;
    const tool = tools.drawings.find((row) => row.key === drawMode);
    if (tool?.points === 2 && !firstPoint) {
      firstPoint = point;
      chartStatus();
      requestDraw();
      return;
    }
    const shape = {kind: drawMode, points: tool?.points === 2 ? [firstPoint, point] : [point]};
    const shapeId = editingShape;
    setMode("");
    saveDrawing(shapeId ? {action: "update", shapeId, shape} : {action: "add", shape});
  });
  document.addEventListener("keydown", (event) => { if (event.key === "Escape" && drawMode) setMode(""); });
  for (const item of $("terminal-periods").querySelectorAll("button")) {
    item.addEventListener("click", () => {
      if (period === item.dataset.period) return;
      period = item.dataset.period;
      pauseReplay(); replay = false;
      for (const control of $("terminal-periods").children) control.setAttribute("aria-pressed", String(control === item));
      setMode("");
      readSeries(true);
    });
  }
  for (const item of document.querySelectorAll("[data-draw]")) {
    item.addEventListener("click", () => {
      if (bars.length) setMode(drawMode === item.dataset.draw ? "" : item.dataset.draw);
    });
  }
  $("draw-undo").addEventListener("click", () => {
    const last = drawings.filter(line => !line.locked).at(-1);
    if (last) saveDrawing({action: "remove", shapeId: last.id});
  });
  $("chart-fit").addEventListener("click", () => chart?.timeScale().fitContent());
  for (const id of ["chart-indicator", "chart-oscillator"]) $(id).addEventListener("change", () => {if (chart) {renderIndicators(); requestDraw();}});
  $("replay-toggle").addEventListener("click", () => {
    if (olderLoading) return;
    if (!bars.length) return;
    pauseReplay(); replay = !replay; replayIndex = Math.max(0, bars.length - 100);
    setMode(""); displayBars(true); readPaper();
  });
  $("replay-position").addEventListener("input", () => {pauseReplay(); seekReplay(Number($("replay-position").value));});
  $("replay-seek").addEventListener("click", () => {
    const stamp = Date.parse($("replay-date").value + "+08:00") / 1000;
    const index = tools.indexBefore(bars, stamp, period);
    if (!Number.isFinite(stamp) || index < 0) return toast("所选时间早于已加载历史，请选择当前历史范围内的时间");
    pauseReplay(); seekReplay(index);
  });
  $("replay-next").addEventListener("click", () => {pauseReplay(); seekReplay(replayIndex + 1);});
  $("replay-play").addEventListener("click", () => {
    if (replayTimer) return pauseReplay();
    if (!replay) return;
    $("replay-play").textContent = "暂停";
    replayTimer = setInterval(() => {
      if (activeTab !== "symbols" || document.hidden || replayIndex >= Number($("replay-position").max)) return pauseReplay();
      seekReplay(replayIndex + 1);
    }, 1000 / Number($("replay-speed").value));
  });
  $("replay-speed").addEventListener("change", () => {if (replayTimer) {pauseReplay(); $("replay-play").click();}});
  for (const control of document.querySelectorAll("[data-paper]")) control.addEventListener("click", async () => {
    const query = paperQuery();
    if (!query || paperPending) return;
    paperPending = true;
    const signature = JSON.stringify(query);
    const requestId = crypto.randomUUID();
    try {
      const data = await api("/api/paper", {...query, action: control.dataset.paper,
        quantity: Number($("paper-quantity").value), requestId});
      if (signature === JSON.stringify(paperQuery())) showPaper(data);
      toast("模拟成交已记录");
    } catch (error) {toast(error.message);} finally {paperPending = false;}
  });
  $("terminal-watch").addEventListener("click", async () => {
    if (selected && await send("/api/settings", {action: "watch", code: selected.id, groupId: $("watch-group").value, enabled: !watchGroupContains(selected.id)}, "自选已更新")) readListing();
  });
  $("listing-group").addEventListener("change", () => { hkKind = ""; listingPage = 1; renderProducts(); readListing(); });
  $("watch-group").addEventListener("change", () => { listingPage = 1; listingSignature = ""; readListing(); });
  for (const create of [true, false]) {
    $("watch-group-" + (create ? "new" : "rename")).addEventListener("click", async () => {
      const picker = $("watch-group");
      const name = window.prompt(create ? "新建自选组" : "自选组改名", create ? "" : picker.selectedOptions[0]?.textContent || "");
      if (name === null) return;
      try {
        await api("/api/settings", {action: create ? "watch_group_create" : "watch_group_rename", groupId: create ? undefined : picker.value, name});
      } catch (error) { toast(error.message); }
    });
  }
  $("listing-watch").addEventListener("change", () => { listingPage = 1; readListing(); });
  $("listing-query").addEventListener("input", () => {
    clearTimeout(listingTimer);
    listingTimer = setTimeout(() => { listingPage = 1; readListing(); }, 170);
  });

  let lastListingTick = 0;
  setInterval(() => {
    if (activeTab !== "symbols" || document.hidden) return;
    renderReplay();
    if (Date.now() - paperFetch >= 900) readPaper();
    if (Date.now() - lastListingTick >= 900) {
      lastListingTick = Date.now();
      readListing();
    }
    const rate = ["binance", "binance_futures", "okx"].includes(selected?.provider) ? 28000 : 70000;
    if (selected && !replay && !drawMode && Date.now() - lastFetch >= rate) readSeries(false);
  }, 1000);

  renderMarkets();
  renderReplay();
  return {
    open() {
      renderMarkets();
      renderProducts();
      readListing();
      if (selected) requestDraw();
    },
    sync(changed) {
      if (changed.includes("settings")) updateWatchGroups();
      if (activeTab === "symbols" && changed.some((key) => ["quotes", "settings", "instruments"].includes(key))) {
        renderQuoteCells();
        if (changed.includes("quotes")) applyLiveQuote();
      }
    },
    pick(row) {
      market = row.directoryMarket || row.market;
      if (!markets.includes(market)) market = "美股";
      cryptoSegment = row.kind === "现货" ? "spot" : "contract";
      hkKind = "";
      listingPage = 1;
      setBoard(null);
      $("listing-group").value = "";
      $("listing-query").value = row.code || row.id;
      $("listing-watch").checked = false;
      show("symbols");
      renderProducts();
      choose(row);
    },
    openBoard(board) {
      market = board.market;
      hkKind = "";
      cryptoSegment = "spot";
      listingPage = 1;
      listingSignature = "";
      selected = null;
      setBoard(board);
      renderProducts();
      resetPlot();
      $("listing-group").value = "";
      $("listing-query").value = "";
      $("listing-watch").checked = false;
      if (activeTab === "symbols") readListing();
      else show("symbols");
    },
  };
})();
