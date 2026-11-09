(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.ChartTools = factory();
})(typeof globalThis === "undefined" ? this : globalThis, function () {
  const seconds = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "1d": 86400, "1w": 604800};
  const drawings = [
    {key: "trend", label: "趋势线", points: 2}, {key: "ray", label: "射线", points: 2},
    {key: "horizontal", label: "水平线", points: 1}, {key: "vertical", label: "垂直线", points: 1},
    {key: "rect", label: "矩形", points: 2}, {key: "fib", label: "斐波那契", points: 2},
    {key: "measure", label: "区间测量", points: 2},
  ];

  function average(values, length) {
    let sum = 0;
    return values.map((value, i) => {
      sum += value;
      if (i >= length) sum -= values[i - length];
      return i >= length - 1 ? sum / length : null;
    });
  }

  function ema(values, length) {
    const alpha = 2 / (length + 1);
    let previous = values[0];
    return values.map((value) => {
      previous = value * alpha + previous * (1 - alpha);
      return previous;
    });
  }

  function studies(bars) {
    const close = bars.map((bar) => bar.close);
    const ma5 = average(close, 5), ma10 = average(close, 10), ma20 = average(close, 20), ma60 = average(close, 60);
    const e12 = ema(close, 12), e26 = ema(close, 26);
    const dif = close.map((_, i) => e12[i] - e26[i]);
    const dea = ema(dif, 9);
    const variance = average(close.map((value) => value * value), 20);
    const upper = ma20.map((value, i) => value == null ? null : value + 2 * Math.sqrt(Math.max(0, variance[i] - value * value)));
    const lower = ma20.map((value, i) => value == null ? null : value - 2 * Math.sqrt(Math.max(0, variance[i] - value * value)));
    let gain = 0, loss = 0, k = 50, d = 50;
    const rsi = [], ks = [], ds = [], js = [];
    bars.forEach((bar, i) => {
      const delta = i ? bar.close - close[i - 1] : 0;
      if (i > 0 && i <= 14) {
        gain += Math.max(delta, 0) / 14;
        loss += Math.max(-delta, 0) / 14;
      } else if (i > 14) {
        gain = (gain * 13 + Math.max(delta, 0)) / 14;
        loss = (loss * 13 + Math.max(-delta, 0)) / 14;
      }
      rsi.push(i < 14 ? null : gain + loss === 0 ? 50 : 100 * gain / (gain + loss));
      const window = bars.slice(Math.max(0, i - 8), i + 1);
      const high = Math.max(...window.map((row) => row.high)), low = Math.min(...window.map((row) => row.low));
      const rsv = high === low ? 50 : (bar.close - low) / (high - low) * 100;
      k = (2 * k + rsv) / 3;
      d = (2 * d + k) / 3;
      ks.push(k); ds.push(d); js.push(3 * k - 2 * d);
    });
    return {
      MA: [{name: "MA5", values: ma5}, {name: "MA10", values: ma10}, {name: "MA20", values: ma20}, {name: "MA60", values: ma60}],
      EMA: [{name: "EMA12", values: e12}, {name: "EMA26", values: e26}],
      BOLL: [{name: "中轨20", values: ma20}, {name: "上轨2σ", values: upper}, {name: "下轨2σ", values: lower}],
      MACD: [{name: "DIF", values: dif}, {name: "DEA", values: dea}, {name: "MACD", values: dif.map((value, i) => 2 * (value - dea[i]))}],
      RSI: [{name: "RSI14", values: rsi}], KDJ: [{name: "K9", values: ks}, {name: "D3", values: ds}, {name: "J3", values: js}],
    };
  }

  function countdown(end, now, replay) {
    if (replay) return "历史回放";
    if (!end) return "等待 K 线";
    const remaining = Math.max(0, Math.ceil(end - now));
    if (!remaining) return "本根已结束 · 等待新 K 线";
    const hours = Math.floor(remaining / 3600);
    const minutes = Math.floor(remaining / 60) % 60;
    return "本根剩余 " + (hours ? hours + ":" : "") + String(minutes).padStart(2, "0") + ":" + String(remaining % 60).padStart(2, "0");
  }

  function indexBefore(bars, stamp, period) {
    let left = 0, right = bars.length - 1, found = -1;
    while (left <= right) {
      const middle = Math.floor((left + right) / 2);
      if ((bars[middle].end || bars[middle].time + seconds[period]) <= stamp) {found = middle; left = middle + 1;}
      else right = middle - 1;
    }
    return found;
  }

  function strokeShape(ctx, kind, points, bounds) {
    const a = points[0], b = points[1];
    if (!a || !Number.isFinite(a[0]) || !Number.isFinite(a[1])) return;
    ctx.beginPath();
    if (kind === "horizontal") {
      ctx.moveTo(bounds.left, a[1]); ctx.lineTo(bounds.right, a[1]);
    } else if (kind === "vertical") {
      ctx.moveTo(a[0], bounds.top); ctx.lineTo(a[0], bounds.bottom);
    } else if (b) {
      if (kind === "rect" || kind === "measure") {
        ctx.rect(a[0], a[1], b[0] - a[0], b[1] - a[1]);
      } else if (kind === "fib") {
        for (const ratio of [0, .236, .382, .5, .618, .786, 1]) {
          const y = a[1] + (b[1] - a[1]) * ratio;
          ctx.moveTo(Math.min(a[0], b[0]), y); ctx.lineTo(Math.max(a[0], b[0]), y);
          ctx.fillText(String(ratio), Math.min(a[0], b[0]) + 3, y - 3);
        }
      } else {
        let x = b[0], y = b[1];
        if (kind === "ray" && x !== a[0]) {
          x = b[0] > a[0] ? bounds.right : bounds.left;
          y = a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0]);
        }
        ctx.moveTo(a[0], a[1]); ctx.lineTo(x, y);
      }
    }
    ctx.stroke();
  }

  function timeIndex(rows, stamp) {
    if (!rows.length) return 0;
    let low = 0, high = rows.length;
    while (low < high) {const middle = (low + high) >> 1; if (rows[middle].time < stamp) low = middle + 1; else high = middle;}
    if (rows[low]?.time === stamp) return low;
    const left = Math.max(0, Math.min(rows.length - 2, low - 1));
    const a = rows[left], b = rows[left + 1];
    return b && b.time !== a.time ? left + (stamp - a.time) / (b.time - a.time) : left;
  }
  return {seconds, drawings, studies, countdown, strokeShape, indexBefore, timeIndex};
});
