"""
全市场低位强买扫描 · 核心算法引擎（纯标准库 / 零依赖）

设计契约：
  1. 全部为纯函数，输入普通 dict/list，输出 dict，不读库、不发网络请求；
  2. 与前端原型 fullmarket-scanner.html 内的 JS 实现逐口径对齐；
  3. 实时扫描 / T+2 回测 / 参数寻优 共用同一套函数，杜绝口径漂移；
  4. 行情通过 DataFeed 协议注入，默认 DemoFeed 为可复现的带种子模拟数据。

移植到现有 FastAPI 工程时：保留本文件全部纯函数，仅把 DemoFeed 换成真实行情源即可。
"""

from __future__ import annotations

import math
import random
from typing import Any, Callable, Iterable

# ---------------------------------------------------------------- 参数
CONFIG: dict[str, float] = {
    "kHigh": 0.55,      # 预测高点 ATR 放大系数
    "kLow": 0.70,       # 预测低点 ATR 放大系数
    "volCap": 1.00,     # 量能比上限（缩量判定）
    "lowMin": 0.55,     # 低分位下限
    "minRR": 1.40,      # 蒙特卡洛名义盈亏比门槛
    "minWin": 0.46,     # 蒙特卡洛模拟胜率门槛
    "scoreStrong": 72.0,  # 强买触发分
    "scoreWatch": 62.0,   # 观察触发分
    "orderFloor": 0.01,   # 挂单破位地板：不低于信号收盘下方 1%
    "fee": 0.0012,        # 单边费用
}

FACTOR_WEIGHTS = {
    "低分位": 0.25, "量能收敛": 0.20, "动量拐点": 0.18,
    "波动收敛": 0.15, "支撑贴近": 0.12, "RSI回升": 0.10,
}


# ---------------------------------------------------------------- 工具
def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def rint(v: float) -> int:
    """与 JS `Math.round(v)` 逐位等价（向 +∞ 取半，非银行家舍入）。"""
    return int(math.floor(v + 0.5))


def r2(v: float) -> float:
    """与前端 JS `Math.round(v*100)/100` 逐位等价（含负值与 .5 边界）。

    旧实现 `round(v+1e-12,2)` 是银行家舍入，遇到 1.005/0.565 等边界会与
    JS 原型相差 1 分钱。演示数据碰巧不触发，但接入真实行情必然漂移。
    使用 floor(v*100+0.5) 精确复刻 Math.round 的「向 +∞ 取半」语义。
    """
    return math.floor(v * 100 + 0.5) / 100


def mean(xs: Iterable[float]) -> float:
    xs = list(xs)
    return sum(xs) / len(xs) if xs else 0.0


def sma(xs: list[float], n: int) -> list[float | None]:
    if n <= 0:
        return [None] * len(xs)  # 防御：窗口非正时不可用，避免 running/n 除零
    out: list[float | None] = []
    running = 0.0
    for i, x in enumerate(xs):
        running += x
        if i >= n:
            running -= xs[i - n]
        out.append(running / n if i >= n - 1 else None)
    return out


def atr(candles: list[dict], n: int = 14) -> float:
    if not candles:
        return 0.0
    trs = []
    for i, c in enumerate(candles):
        pc = candles[i - 1]["close"] if i else c["open"]
        trs.append(max(c["high"] - c["low"], abs(c["high"] - pc), abs(c["low"] - pc))
                   if i else c["high"] - c["low"])
    vals = [v for v in sma(trs, n) if v is not None]
    return vals[-1] if vals else 0.0


def rsi(closes: list[float], n: int = 14) -> float:
    if len(closes) < 2:
        return 50.0
    gains = losses = 0.0
    for i in range(max(1, len(closes) - n), len(closes)):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    if losses == 0:
        # 边界：全平盘（gains==0 且 losses==0）无方向信息，应中性 50，
        # 而单边上涨才是超买 100。停牌/一字板在真实行情中会触发前者。
        return 100.0 if gains > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + gains / losses)


_MASK32 = 0xFFFFFFFF


def mulberry32(seed: int) -> Callable[[], float]:
    """JS mulberry32 精确等价：全程保持 32 位无符号，imul 取低 32 位。"""
    a = seed & _MASK32

    def nxt() -> float:
        nonlocal a
        a = (a + 0x6D2B79F5) & _MASK32
        t = a
        t = ((t ^ (t >> 15)) * (1 | t)) & _MASK32           # Math.imul(t ^ t>>>15, 1|t)
        t = t ^ ((t + (((t ^ (t >> 7)) * (61 | t)) & _MASK32)) & _MASK32)
        return ((t ^ (t >> 14)) & _MASK32) / 4294967296

    return nxt


def gauss(rnd: Callable[[], float]) -> float:
    u, v = 0.0, 0.0
    while u == 0:
        u = rnd()
    while v == 0:
        v = rnd()
    return math.sqrt(-2 * math.log(u)) * math.cos(2 * math.pi * v)


# ---------------------------------------------------------------- 行情（DataFeed）
PREFIX = ["瑞斯", "华鑫", "中远", "海通", "长江", "万事", "金盾", "云图", "智联", "天马",
          "南华", "北辰", "东方", "嘉禾", "聚力", "恒通", "广联", "锦江", "新锐", "中科"]
SUFFIX = ["康达", "科技", "股份", "集团", "电子", "生物", "新材", "智能", "通信", "能源",
          "医药", "机械", "信息", "环保", "置业", "股份", "高科", "电缆", "软件", "重工"]


def gen_candles(base: float, seed: int, n: int = 140) -> list[dict]:
    """带 10 日均线回归的演示 K 线：使低位支撑具备真实反弹语义。"""
    rnd = mulberry32(seed)
    price = base
    out: list[dict] = []
    trend = (rnd() - 0.5) * 0.0012
    vol = 0.011 + rnd() * 0.008
    for i in range(n):
        if i % 13 == 0:
            trend = (rnd() - 0.5) * 0.0020
        ma10 = mean(x["close"] for x in out[-10:]) if i >= 10 else price
        revert = clamp(-(price - ma10) / ma10 * 0.035, -0.015, 0.015)
        ret = trend * 0.4 + revert + vol * gauss(rnd) * 0.5
        op = price * (1 + vol * gauss(rnd) * 0.15)
        cl = max(0.5, op * (1 + ret))
        hi = max(op, cl) * (1 + abs(gauss(rnd)) * vol * 0.55)
        lo = min(op, cl) * (1 - abs(gauss(rnd)) * vol * 0.55)
        vol_shares = round((8e5 + rnd() * 2.5e6) * (1 + abs(ret) * 12))
        out.append({"open": r2(op), "high": r2(hi), "low": r2(lo),
                    "close": r2(cl), "volume": vol_shares})
        price = cl
    return out


class DataFeed:
    """行情源协议：实现 symbols() 返回 [{code,name,candles}, ...]。"""
    def symbols(self) -> list[dict]:
        raise NotImplementedError


class DemoFeed(DataFeed):
    def __init__(self, size: int = 300, seed: int = 20261216):
        self.size, self.seed = size, seed

    def symbols(self) -> list[dict]:
        rnd = mulberry32(self.seed)
        out = []
        for i in range(self.size):
            base = 6 + rnd() * 180
            out.append({
                "code": str(600000 + i),
                "name": PREFIX[i % len(PREFIX)] + SUFFIX[(i * 7) % len(SUFFIX)],
                "candles": gen_candles(base, 9000 + i),
            })
        return out


def build_universe(size: int = 300) -> list[dict]:
    return DemoFeed(size).symbols()


# ---------------------------------------------------------------- 预测 / 评分
def predict_ohlc(cd: list[dict], cfg: dict = CONFIG) -> dict:
    n = len(cd)
    if n < 21:
        raise ValueError("need at least 21 candles")
    closes = [c["close"] for c in cd]
    c = closes[-1]
    a14 = atr(cd, 14)
    ma20 = sma(closes, 20)[n - 1] or c
    v5 = mean(x["volume"] for x in cd[-5:])
    v20 = mean(x["volume"] for x in cd[-20:])
    vr = v5 / v20 if v20 else 1.0
    ret5 = c / closes[n - 6] - 1
    ret20 = c / closes[n - 21] - 1
    gap = mean(cd[i]["open"] / cd[i - 1]["close"] - 1
               for i in range(max(1, n - 10), n))

    mom = clamp(ret5 * 0.5 + ret20 * 0.3, -0.05, 0.05)
    rev = (ma20 - c) / c * 0.45
    vc = 0.0035 if vr > 1.12 else (-0.0015 if vr < 0.82 else 0.0)
    exp_ret = clamp(mom * 0.35 + rev + vc, -0.07, 0.07)
    fc = c * (1 + exp_ret)
    fo = c * (1 + clamp(gap * 0.4 + vc * 0.3, -0.02, 0.02))
    hi_k = clamp(0.55 + vr * 0.28, 0.55, 1.15) * cfg["kHigh"]
    lo_k = clamp(1.15 - vr * 0.22, 0.7, 1.15) * cfg["kLow"]
    h = max(fo, fc) + a14 * hi_k
    l = min(fo, fc) - a14 * lo_k
    width = (h - l) / c
    conf = clamp(100 - width * 430 - (12 if rsi(closes) > 78 else 0), 45, 96)
    return {"o": r2(fo), "h": r2(h), "l": r2(l), "c": r2(fc),
            "atr": a14, "vr": vr, "rsi": rsi(closes), "conf": conf,
            "expRet": exp_ret}


def score_low_entry(cd: list[dict], pr: dict, cfg: dict = CONFIG) -> dict:
    n = len(cd)
    closes = [c["close"] for c in cd]
    c = closes[-1]
    window = closes[-60:]
    lo60, hi60 = min(window), max(window)
    pos = (c - lo60) / (hi60 - lo60) if hi60 > lo60 else 0.5
    low_score = clamp(1 - pos, 0, 1)

    v5 = mean(x["volume"] for x in cd[-5:])
    v20 = mean(x["volume"] for x in cd[-20:])
    vr = v5 / v20 if v20 else 1.0
    vol_cap = cfg["volCap"]
    vol_score = clamp((vol_cap - vr) / vol_cap * 1.35 + 0.25, 0, 1)

    ret5 = c / closes[n - 6] - 1
    ret10 = c / closes[n - 11] - 1
    turn_score = clamp(0.5 + (ret5 - ret10) * 9 + ret5 * 4, 0, 1)

    a14 = pr["atr"]
    a60 = atr(cd[-60:], 14)
    squeeze = clamp(0.5 + (a60 - a14) / (a60 or 1) * 2.2, 0, 1)
    supp = clamp(1 - (c - lo60) / c / 0.06, 0, 1)
    rsi_score = clamp(1 - abs(pr["rsi"] - 38) / 48, 0, 1)

    parts = {
        "低分位": low_score, "量能收敛": vol_score, "动量拐点": turn_score,
        "波动收敛": squeeze, "支撑贴近": supp, "RSI回升": rsi_score,
    }
    score = sum(parts[k] * w * 100 for k, w in FACTOR_WEIGHTS.items())

    entry = pr["l"]
    target = pr["c"] * 1.018
    stop = min(pr["l"] - pr["atr"] * 0.7, lo60 * 0.985)
    rr = abs(target - entry) / max(0.001, abs(entry - stop))
    p_win = clamp(0.34 + score / 100 * 0.32 + (pr["conf"] - 60) / 100 * 0.1, 0.20, 0.78)
    pf = p_win * rr / max(1 - p_win, 0.001)
    mc_ok = rr >= cfg["minRR"] and p_win >= cfg["minWin"] and pf > 1

    if low_score < cfg["lowMin"]:
        score *= 0.72

    # 分级必须用「未舍入」的 score 判定，与 JS 原型 `if(score>=th)` 逐位一致。
    # 旧实现 `s=round(score)` 后再判定，会让 61.85 这类值跨过 62 门槛误升档。
    if score >= cfg["scoreStrong"] and mc_ok:
        grade = "strong"
    elif score >= cfg["scoreWatch"]:
        grade = "watch"
    elif score >= 58:
        grade = "observe"
    else:
        grade = "none"
    s = rint(score)

    return {
        "score": s, "grade": grade, "confidence": rint(pr["conf"]),
        "pos": pos, "lowScore": low_score,
        "parts": {k: round(v, 4) for k, v in parts.items()},
        "rr": rr, "pWin": p_win, "pf": pf, "mcOk": mc_ok,
        "entry": entry, "target": target, "stop": stop,
        "low": lo60, "high": hi60,
    }


# ---------------------------------------------------------------- 预计算上下文（回测/寻优加速）
def build_context(cd: list[dict]) -> dict:
    """一次性预计算所有滚动指标，供回测/寻优逐 bar O(1) 取用。

    公式与 predict_ohlc / score_low_entry 完全一致，仅为避免每个 bar 重复切片与全量重算。
    """
    n = len(cd)
    closes = [c["close"] for c in cd]
    vols = [c["volume"] for c in cd]

    tr = []
    for i, c in enumerate(cd):
        pc = closes[i - 1] if i else c["open"]
        tr.append(max(c["high"] - c["low"], abs(c["high"] - pc), abs(c["low"] - pc))
                  if i else c["high"] - c["low"])

    # 严格复刻慢路径：atr()/sma() 用滚动累加，v5/v20/gap 用直接切片 mean
    atr_s = sma(tr, 14)
    ma_s = sma(closes, 20)
    atr14: list[float | None] = [v for v in atr_s]
    ma20: list[float | None] = [v for v in ma_s]
    v5: list[float | None] = [None] * n
    v20: list[float | None] = [None] * n
    gap10: list[float | None] = [None] * n
    rsi14: list[float | None] = [None] * n
    a60s: list[float] = [0.0] * n
    lo60: list[float] = [0.0] * n
    hi60: list[float] = [0.0] * n

    for i in range(n):
        if i >= 4:
            v5[i] = mean(vols[i - 4:i + 1])
        if i >= 19:
            v20[i] = mean(vols[i - 19:i + 1])
        if i >= 1:
            lo, hi = max(1, i - 9), i + 1
            gap10[i] = mean(cd[j]["open"] / closes[j - 1] - 1 for j in range(lo, hi))
        if i >= 14:
            # rsi(closes) 在慢路径取最后 14 个 diff → 需 15 个收盘价
            rsi14[i] = rsi(closes[i - 14:i + 1])
        # 慢路径 a60 = atr(cd[-60:],14)：对末段 60 根重新滚动累加
        a60s[i] = atr(cd[max(0, i - 59):i + 1], 14)
        w = closes[max(0, i - 59):i + 1]
        lo60[i], hi60[i] = min(w), max(w)

    return {"closes": closes, "atr14": atr14, "ma20": ma20, "v5": v5,
            "v20": v20, "gap10": gap10, "rsi14": rsi14, "a60": a60s,
            "lo60": lo60, "hi60": hi60}


def predict_ohlc_at(cd: list[dict], i: int, ctx: dict, cfg: dict = CONFIG) -> dict:
    """与 predict_ohlc 同口径，但从预计算上下文取值（O(1)）。"""
    closes = ctx["closes"]
    c = closes[i]
    a14 = ctx["atr14"][i] or 0.0
    ma20 = ctx["ma20"][i] or c
    v5, v20 = ctx["v5"][i] or 0.0, ctx["v20"][i] or 0.0
    vr = v5 / v20 if v20 else 1.0
    ret5 = c / closes[i - 5] - 1
    ret20 = c / closes[i - 20] - 1
    gap = ctx["gap10"][i] or 0.0
    rsi_v = ctx["rsi14"][i] if ctx["rsi14"][i] is not None else 50.0

    mom = clamp(ret5 * 0.5 + ret20 * 0.3, -0.05, 0.05)
    rev = (ma20 - c) / c * 0.45
    vc = 0.0035 if vr > 1.12 else (-0.0015 if vr < 0.82 else 0.0)
    exp_ret = clamp(mom * 0.35 + rev + vc, -0.07, 0.07)
    fc = c * (1 + exp_ret)
    fo = c * (1 + clamp(gap * 0.4 + vc * 0.3, -0.02, 0.02))
    hi_k = clamp(0.55 + vr * 0.28, 0.55, 1.15) * cfg["kHigh"]
    lo_k = clamp(1.15 - vr * 0.22, 0.7, 1.15) * cfg["kLow"]
    h = max(fo, fc) + a14 * hi_k
    l = min(fo, fc) - a14 * lo_k
    conf = clamp(100 - ((h - l) / c) * 430 - (12 if rsi_v > 78 else 0), 45, 96)
    return {"o": r2(fo), "h": r2(h), "l": r2(l), "c": r2(fc),
            "atr": a14, "vr": vr, "rsi": rsi_v, "conf": conf, "expRet": exp_ret}


def score_low_entry_at(cd: list[dict], i: int, ctx: dict, pr: dict,
                       cfg: dict = CONFIG) -> dict:
    """与 score_low_entry 同口径的 O(1) 版本。"""
    closes = ctx["closes"]
    c = closes[i]
    lo60, hi60 = ctx["lo60"][i], ctx["hi60"][i]
    pos = (c - lo60) / (hi60 - lo60) if hi60 > lo60 else 0.5
    low_score = clamp(1 - pos, 0, 1)

    v5, v20 = ctx["v5"][i] or 0.0, ctx["v20"][i] or 0.0
    vr = v5 / v20 if v20 else 1.0
    vol_cap = cfg["volCap"]
    vol_score = clamp((vol_cap - vr) / vol_cap * 1.35 + 0.25, 0, 1)

    ret5 = c / closes[i - 5] - 1
    ret10 = c / closes[i - 10] - 1
    turn_score = clamp(0.5 + (ret5 - ret10) * 9 + ret5 * 4, 0, 1)

    a14 = pr["atr"]
    a60 = ctx["a60"][i]
    squeeze = clamp(0.5 + (a60 - a14) / (a60 or 1) * 2.2, 0, 1)
    supp = clamp(1 - (c - lo60) / c / 0.06, 0, 1)
    rsi_score = clamp(1 - abs(pr["rsi"] - 38) / 48, 0, 1)

    parts = {
        "低分位": low_score, "量能收敛": vol_score, "动量拐点": turn_score,
        "波动收敛": squeeze, "支撑贴近": supp, "RSI回升": rsi_score,
    }
    score = sum(parts[k] * w * 100 for k, w in FACTOR_WEIGHTS.items())

    entry = pr["l"]
    target = pr["c"] * 1.018
    stop = min(pr["l"] - pr["atr"] * 0.7, lo60 * 0.985)
    rr = abs(target - entry) / max(0.001, abs(entry - stop))
    p_win = clamp(0.34 + score / 100 * 0.32 + (pr["conf"] - 60) / 100 * 0.1, 0.20, 0.78)
    pf = p_win * rr / max(1 - p_win, 0.001)
    mc_ok = rr >= cfg["minRR"] and p_win >= cfg["minWin"] and pf > 1
    if low_score < cfg["lowMin"]:
        score *= 0.72

    # 与 score_low_entry 同口径：用未舍入 score 分级（见上方说明）。
    if score >= cfg["scoreStrong"] and mc_ok:
        grade = "strong"
    elif score >= cfg["scoreWatch"]:
        grade = "watch"
    elif score >= 58:
        grade = "observe"
    else:
        grade = "none"
    s = rint(score)

    return {
        "score": s, "grade": grade, "confidence": rint(pr["conf"]),
        "pos": pos, "lowScore": low_score,
        "parts": {k: round(v, 4) for k, v in parts.items()},
        "rr": rr, "pWin": p_win, "pf": pf, "mcOk": mc_ok,
        "entry": entry, "target": target, "stop": stop,
        "low": lo60, "high": hi60,
    }


# ---------------------------------------------------------------- 扫描 / 回测 / 寻优
def scan_market(universe: list[dict], cfg: dict = CONFIG,
                on_progress: Callable[[float], None] | None = None) -> dict:
    signals = []
    step = max(1, len(universe) // 12)
    for i, s in enumerate(universe):
        pr = predict_ohlc(s["candles"], cfg)
        sc = score_low_entry(s["candles"], pr, cfg)
        if sc["grade"] != "none":
            cd = s["candles"]
            last, prev = cd[-1], cd[-2]
            signals.append({
                "code": s["code"], "name": s["name"],
                "price": last["close"],
                "chg": (last["close"] / prev["close"] - 1) * 100,
                "pr": pr, "sc": sc,
            })
        if on_progress and (i % step == 0 or i == len(universe) - 1):
            on_progress((i + 1) / len(universe))
    signals.sort(key=lambda x: x["sc"]["score"], reverse=True)
    return {"scanned": len(universe), "signals": signals}


def _order_band(pr: dict, signal_close: float, cfg: dict) -> tuple[float, float]:
    """挂单带 = max(预测低点, 收盘×0.99) ± 0.3%，避免在破位中接飞刀。"""
    base = max(pr["l"], signal_close * (1 - cfg["orderFloor"]))
    return base * 0.997, base * 1.003


def backtest(universe: list[dict], cfg: dict = CONFIG) -> dict:
    trades: list[dict] = []
    equity = peak = 1.0
    mdd = 0.0
    for s in universe:
        cd = s["candles"]
        ctx = build_context(cd)
        for i in range(60, len(cd) - 2):
            pr = predict_ohlc_at(cd, i, ctx, cfg)
            sc = score_low_entry_at(cd, i, ctx, pr, cfg)
            if sc["grade"] != "strong":
                continue
            band = _order_band(pr, cd[i]["close"], cfg)
            if cd[i + 1]["low"] > band[1]:
                continue
            fill = band[1]
            exit_px = cd[i + 2]["close"]
            ret = (exit_px - fill) / fill - cfg["fee"]
            equity *= (1 + ret)
            peak = max(peak, equity)
            mdd = max(mdd, (peak - equity) / peak)
            trades.append({
                "code": s["code"], "name": s["name"],
                "date": f"T-{len(cd) - i}", "score": sc["score"],
                "band": f"{band[0]:.2f}~{band[1]:.2f}",
                "fill": r2(fill), "exit": r2(exit_px),
                "ret": ret * 100, "win": ret > 0,
            })
    wins = [t for t in trades if t["win"]]
    gross = sum(t["ret"] for t in trades if t["ret"] > 0)
    loss = abs(sum(t["ret"] for t in trades if t["ret"] <= 0))
    return {
        "trades": trades,
        "winRate": len(wins) / len(trades) if trades else 0.0,
        "avg": mean(t["ret"] for t in trades) if trades else 0.0,
        "pf": gross / loss if loss else 0.0,
        "mdd": mdd, "equity": equity, "count": len(trades),
    }


def optimize(universe: list[dict], scores: tuple[int, ...] = (68, 72, 76, 80),
             caps: tuple[float, ...] = (0.72, 0.85, 1.0, 1.15)) -> dict:
    """4x4 网格：触发分门槛 × 量能比上限；命中率带拉普拉斯平滑。"""
    grid: list[list[float]] = []
    contexts = [(s["candles"], build_context(s["candles"])) for s in universe[::2]]
    for cap in caps:
        row = []
        for th in scores:
            cfg = dict(CONFIG, volCap=cap, lowMin=0.62,
                       minRR=1.6, minWin=0.5, scoreStrong=th, scoreWatch=58)
            hit = tot = 0
            for cd, ctx in contexts:
                for i in range(60, len(cd) - 2, 2):
                    pr = predict_ohlc_at(cd, i, ctx, cfg)
                    sc = score_low_entry_at(cd, i, ctx, pr, cfg)
                    if sc["grade"] != "strong":
                        continue
                    band = _order_band(pr, cd[i]["close"], cfg)
                    if cd[i + 1]["low"] > band[1]:
                        continue
                    tot += 1
                    if (cd[i + 2]["close"] - band[1]) / band[1] > 0:
                        hit += 1
            row.append((hit + 2) / (tot + 4))  # 小样本向 50% 收缩
        grid.append(row)
    best_v = -1.0
    best_ri = best_ci = 0
    for ri, row in enumerate(grid):
        for ci, v in enumerate(row):
            if v > best_v:
                best_v, best_ri, best_ci = v, ri, ci
    return {
        "scores": list(scores), "caps": list(caps), "grid": grid,
        "best": {"score": scores[best_ci], "volCap": caps[best_ri], "hitRate": best_v},
    }


# ---------------------------------------------------------------- 组合决策（选股 → 买多少）
def build_portfolio(
    result: dict,
    capital: float = 100_000.0,
    max_positions: int = 5,
    max_weight: float = 0.20,
    risk_budget: float = 0.02,
    cash_reserve: float = 0.10,
) -> dict:
    """把扫描信号转成可执行仓位建议：从「选哪只」闭环到「买多少」。

    风控口径：
      - 只取 strong/watch 且 mcOk 的信号，按分数 × 盈亏比 × 胜率 定优先级；
      - 单票风险（止损距离 × 股数）≤ 总资金 × risk_budget / 持仓数，即风险平价；
      - 单票市值 ≤ 总资金 × max_weight；保留 cash_reserve 现金；
      - A 股 100 股取整；止损/目标直接用评分层口径，杜绝另起一套算法。
    """
    if capital <= 0 or max_positions <= 0 or not 0 < max_weight <= 1 \
            or risk_budget <= 0 or not 0 <= cash_reserve < 1:
        return {"error": "invalid parameters", "positions": [], "summary": {}}

    usable = capital * (1 - cash_reserve)
    per_name_cap = min(usable / max_positions, capital * max_weight)
    risk_per_name = capital * risk_budget / max_positions

    cands = []
    for x in result.get("signals", []):
        sc, pr = x["sc"], x["pr"]
        if sc["grade"] not in ("strong", "watch") or not sc["mcOk"]:
            continue
        entry = x["price"]  # 以当前价为基准预估（挂单带另见 _order_band）
        stop = sc["stop"]
        risk_px = max(entry - stop, 0.01)  # 每股最大亏损，防 0/负
        weight_hint = sc["score"] / 100 * sc["rr"] * sc["pWin"]
        cands.append({"x": x, "sc": sc, "pr": pr, "entry": entry,
                      "risk_px": risk_px, "weight_hint": weight_hint})
    cands.sort(key=lambda c: c["weight_hint"], reverse=True)
    cands = cands[:max_positions]

    positions = []
    used = 0.0
    for c in cands:
        x, sc = c["x"], c["sc"]
        entry = c["entry"]
        # 双重上限：风险预算定股数，同时不超过单票市值上限与剩余可用资金
        by_risk = risk_per_name / c["risk_px"]
        by_cap = per_name_cap / entry
        by_cash = max(0.0, usable - used) / entry
        qty = int(min(by_risk, by_cap, by_cash) // 100 * 100)
        if qty < 100:
            continue
        amount = qty * entry
        used += amount
        positions.append({
            "code": x["code"], "name": x["name"], "grade": sc["grade"],
            "score": sc["score"], "qty": qty,
            "entry": r2(entry),
            "amount": r2(amount),
            "weight": round(amount / capital, 4),
            "stop": r2(sc["stop"]), "target": r2(sc["target"]),
            "risk_px": r2(c["risk_px"]),
            "risk_amount": r2(c["risk_px"] * qty),
            "rr": round(sc["rr"], 2), "pWin": round(sc["pWin"], 3),
        })

    invested = sum(p["amount"] for p in positions)
    total_risk = sum(p["risk_amount"] for p in positions)
    return {
        "positions": positions,
        "summary": {
            "capital": r2(capital),
            "invested": r2(invested),
            "cash": r2(capital - invested),
            "invested_pct": round(invested / capital * 100, 2) if capital else 0.0,
            "total_risk": r2(total_risk),
            "risk_pct": round(total_risk / capital * 100, 2) if capital else 0.0,
            "count": len(positions),
        },
        "params": {"max_positions": max_positions, "max_weight": max_weight,
                   "risk_budget": risk_budget, "cash_reserve": cash_reserve},
    }
