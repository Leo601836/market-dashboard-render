import math

from providers import number


INITIAL = 1000000
MULTIPLIERS = {"WTI": 1000, "BRENT": 1000, "GOLD": 100, "COPPER": 25000, "NG": 10000, "ES": 50, "NQ": 20}


def multiplier(item):
    return 100 if item.get("kind") == "期权" else MULTIPLIERS.get(item["id"], 1)


def account(trades, price, factor):
    position, entry, realized = 0, 0, 0
    for trade in trades:
        quantity = trade["quantity"] if trade["action"] == "buy" else -trade["quantity"]
        previous = position
        if previous * quantity < 0:
            closed = min(abs(previous), abs(quantity))
            realized += closed * (trade["price"] - entry) * (1 if previous > 0 else -1) * factor
        position += quantity
        if not position:
            entry = 0
        elif not previous or previous * position < 0:
            entry = trade["price"]
        elif previous * quantity > 0:
            entry = (abs(previous) * entry + abs(quantity) * trade["price"]) / abs(position)
    unrealized = (price - entry) * position * factor if price is not None else 0
    cash = INITIAL + realized
    equity = cash + unrealized
    margin = abs(position * entry * factor)
    return {"initial": INITIAL, "position": position, "entry": entry, "realized": realized,
            "unrealized": unrealized, "equity": equity, "available": max(0, equity - margin), "multiplier": factor}


class PaperBook:
    def __init__(self, store):
        self.store = store
        self.sessions = store.load("paper_sessions", {})

    @staticmethod
    def key(identifier, mode, period):
        if mode not in {"live", "replay"}:
            raise ValueError("模拟模式无效")
        return identifier + ":" + mode + (":" + period if mode == "replay" else "")

    def view(self, item, mode, period, cursor, price):
        key = self.key(item["id"], mode, period)
        trades = self.sessions.get(key, [])
        visible = [trade for trade in trades if mode == "live" or trade["cursor"] <= cursor]
        return {**account(visible, price, multiplier(item)), "trades": visible[-100:], "currency": item["currency"],
                "tradable": item.get("kind") not in {"指数", "利率"} and item["currency"] not in {"点", "%"},
                "mode": mode, "price": price, "cursor": cursor, "basis": ("可见历史收盘价撮合" if mode == "replay" else "最新可用报价模拟撮合") + " · 零费用 · 全额名义金额"}

    def order(self, item, mode, period, cursor, price, body):
        if item.get("kind") in {"指数", "利率"} or item["currency"] in {"点", "%"}:
            raise ValueError("此项为指数或利率监控值，请选择正股、ETF或合约进行模拟交易")
        key = self.key(item["id"], mode, period)
        request_id = body.get("requestId")
        if not isinstance(request_id, str) or not 8 <= len(request_id) <= 80:
            raise ValueError("模拟订单缺少有效请求编号")
        history = self.sessions.get(key, [])
        if any(row["id"] == request_id for row in history):
            return self.view(item, mode, period, cursor, price)
        if price is None or not math.isfinite(price) or price <= 0:
            raise ValueError("当前没有有效撮合价格")
        action = body.get("action")
        trades = [trade for trade in history if mode == "live" or trade["cursor"] <= cursor]
        current = account(trades, price, multiplier(item))
        quantity = number(body.get("quantity"))
        if action == "close":
            action = "sell" if current["position"] > 0 else "buy"
            quantity = abs(current["position"])
        if action not in {"buy", "sell"} or quantity is None or not 0 < quantity <= 1e9:
            raise ValueError("请选择买入、卖出或平仓，并填写正数量")
        if item.get("kind") in {"期货", "期权"} and quantity != int(quantity):
            raise ValueError("期货和期权的模拟数量使用完整合约张数")
        trade = {"id": request_id, "action": action, "quantity": quantity, "price": price, "cursor": cursor}
        projected = account([*trades, trade], price, multiplier(item))
        if projected["position"] < 0 and (item.get("directoryMarket") == "A股" or item.get("kind") == "现货"):
            raise ValueError("此现金品种仅支持买入与卖出已有模拟持仓")
        reducing = (projected["position"] * current["position"] >= 0 and
                    abs(projected["position"]) <= abs(current["position"]))
        if not reducing and abs(projected["position"] * projected["entry"] * multiplier(item)) > projected["equity"] + 1e-7:
            raise ValueError("模拟资金不足，全额名义金额超过账户权益")
        if len(trades) >= 5000:
            raise ValueError("此模拟账户已达 5000 笔成交")
        self.sessions[key] = [*trades, trade]
        self.store.save({"paper_sessions": self.sessions})
        return self.view(item, mode, period, cursor, price)
