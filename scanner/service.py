"""
全市场低位强买扫描 · HTTP 服务 + SQLite 分层落库（纯标准库，零依赖）

启动：
    python service.py --port 8765

端点：
    GET  /api/v1/health
    POST /api/v1/scan/run        {"pool":300, "params":{...}}
    GET  /api/v1/signals?limit=20&grade=strong
    POST /api/v1/backtest        {"pool":800, "params":{...}}
    POST /api/v1/optimize        {}
    POST /api/v1/portfolio       {"pool":300,"capital":100000,"max_positions":5,...}
    GET  /api/v1/stats          最近一次落库的统计

盘后定时扫描：设置环境变量 SCAN_CRON_HOUR / SCAN_CRON_MINUTE 即启用（默认关闭）。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import threading
import time
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from engine import CONFIG, DemoFeed, backtest, build_portfolio, optimize, scan_market

DB_PATH = Path(__file__).parent / "scan_results.db"
_scan_lock = threading.Lock()
_last_stats: dict = {}
_feed_cache: dict[int, list] = {}


MIN_POOL, MAX_POOL = 1, 1200
MAX_LIMIT = 200


def sanitize_params(params: dict | None, base: dict | None = None) -> dict:
    """只接受数值型且键名合法的参数，避免字符串/None 混入导致比较时 TypeError。"""
    out = dict(CONFIG if base is None else base)
    if isinstance(params, dict):
        for k, v in params.items():
            # 只接受有限数值：NaN/Infinity 会污染比较与 score，导致整批信号失真或落库异常。
            if (k in out and isinstance(v, (int, float)) and not isinstance(v, bool)
                    and math.isfinite(v)):
                out[k] = float(v)
    return out


def clamp_pool(pool: int) -> int:
    """钳制池大小到 [1,1200]：负数会污染一次空扫描落库，超大值会拖垮演示服务。"""
    return max(MIN_POOL, min(MAX_POOL, pool))


def safe_limit(raw: object, default: int = 20) -> int:
    """安全解析 limit：非法值回退默认值，SQLite 的 LIMIT -1 表示无上限必须拦住。"""
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return default
    return max(1, min(MAX_LIMIT, n))


def safe_pool(raw: object, default: int) -> int:
    """安全解析 pool：非法字符串/float .nan 回退默认值，再钳制到合法区间。"""
    try:
        return clamp_pool(int(raw))
    except (TypeError, ValueError, OverflowError):
        return default


def portfolio_args(body: dict) -> dict:
    """解析组合决策参数：有限数值 + 区间钳制，非法值回退默认。"""
    def num(key, default, lo, hi):
        try:
            v = float(body[key])
        except (KeyError, TypeError, ValueError, OverflowError):
            return default
        if not math.isfinite(v):
            return default
        return min(hi, max(lo, v))

    return {
        "capital": num("capital", 100_000.0, 1000.0, 1e9),
        "max_positions": int(num("max_positions", 5, 1, 20)),
        "max_weight": num("max_weight", 0.20, 0.01, 1.0),
        "risk_budget": num("risk_budget", 0.02, 0.001, 0.20),
        "cash_reserve": num("cash_reserve", 0.10, 0.0, 0.90),
    }


def get_universe(pool: int) -> list[dict]:
    """演示行情缓存：同规模只生成一次。

    真实工程里这里应改为从内存行情快照 / DataBase 读取，本缓存仅消除演示数据的重复生成开销。
    """
    pool = clamp_pool(pool)
    with _scan_lock:
        if pool not in _feed_cache:
            _feed_cache[pool] = DemoFeed(pool).symbols()
        return _feed_cache[pool]


# ---------------------------------------------------------------- 落库
def init_db() -> None:
    sql = """
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS scan_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        scanned INTEGER NOT NULL,
        strong INTEGER NOT NULL,
        watch INTEGER NOT NULL,
        observe INTEGER NOT NULL,
        latency_ms REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS signals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        code TEXT NOT NULL,
        name TEXT NOT NULL,
        grade TEXT NOT NULL,
        score INTEGER NOT NULL,
        price REAL NOT NULL,
        pred_high REAL NOT NULL,
        pred_low REAL NOT NULL,
        pred_close REAL NOT NULL,
        confidence INTEGER NOT NULL,
        rr REAL NOT NULL,
        p_win REAL NOT NULL,
        pos REAL NOT NULL,
        mc_ok INTEGER NOT NULL,
        factors TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_signals_run ON signals(run_id);
    CREATE INDEX IF NOT EXISTS idx_signals_grade ON signals(grade);
    """
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.executescript(sql)


def grade_counts(result: dict) -> dict[str, int]:
    """统一统计各档信号数（persist_scan 与 run_scan 共用，避免重复实现）。"""
    return {g: sum(1 for x in result["signals"] if x["sc"]["grade"] == g)
            for g in ("strong", "watch", "observe")}


def persist_scan(result: dict, latency_ms: float) -> int:
    now = datetime.now().isoformat(timespec="seconds")
    counts = grade_counts(result)
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.execute(
            "INSERT INTO scan_runs(created_at,scanned,strong,watch,observe,latency_ms) "
            "VALUES(?,?,?,?,?,?)",
            (now, result["scanned"], counts["strong"], counts["watch"],
             counts["observe"], latency_ms),
        )
        run_id = cur.lastrowid
        rows = []
        for x in result["signals"]:
            sc, pr = x["sc"], x["pr"]
            rows.append((
                run_id, now, x["code"], x["name"], sc["grade"], sc["score"],
                x["price"], pr["h"], pr["l"], pr["c"], sc["confidence"],
                round(sc["rr"], 3), round(sc["pWin"], 3), round(sc["pos"], 3),
                int(sc["mcOk"]), json.dumps(sc["parts"], ensure_ascii=False),
            ))
        conn.executemany(
            "INSERT INTO signals(run_id,created_at,code,name,grade,score,price,"
            "pred_high,pred_low,pred_close,confidence,rr,p_win,pos,mc_ok,factors) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        conn.commit()
    return run_id


def query_signals(limit: int, grade: str | None) -> list[dict]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        if grade:
            rows = conn.execute(
                "SELECT * FROM signals WHERE grade=? ORDER BY score DESC,id DESC LIMIT ?",
                (grade, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM signals ORDER BY score DESC,id DESC LIMIT ?",
                (limit,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["factors"] = json.loads(d["factors"])
        d["mc_ok"] = bool(d["mc_ok"])
        out.append(d)
    return out


# ---------------------------------------------------------------- 业务
def run_scan(pool: int, params: dict | None) -> dict:
    pool = clamp_pool(pool)
    cfg = sanitize_params(params)
    t0 = time.perf_counter()
    result = scan_market(get_universe(pool), cfg)
    latency = (time.perf_counter() - t0) * 1000
    counts = grade_counts(result)
    global _last_stats
    with _scan_lock:
        run_id = persist_scan(result, latency)
        # stats 赋值必须紧邻落库且同在锁内：否则并发 scan 时，
        # 先落库的线程可能后写 stats，导致 /stats 指向非最新 run_id。
        _last_stats = {"run_id": run_id, "scanned": result["scanned"],
                       "latency_ms": latency, **counts,
                       "at": datetime.now().isoformat(timespec="seconds")}
    return {
        "run_id": run_id, "scanned": result["scanned"],
        "strong": counts["strong"], "watch": counts["watch"],
        "observe": counts["observe"], "latency_ms": round(latency, 2),
        "signals": [
            {"code": x["code"], "name": x["name"], "grade": x["sc"]["grade"],
             "score": x["sc"]["score"], "price": x["price"],
             "pred": x["pr"], "decision": x["sc"]}
            for x in result["signals"][:50]
        ],
    }


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "LowEntryScanner/1.0"

    def log_message(self, fmt, *args):
        pass  # 精简日志，避免刷屏

    def _json(self, obj: dict, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    MAX_BODY = 1_048_576  # 1MB：参数体远小于此，防止超大 Content-Length 拖垮服务

    def _body(self) -> dict:
        # Content-Length 可能是非法字符串或超大值，必须在 try 内安全解析。
        try:
            n = int(self.headers.get("Content-Length", 0))
        except (TypeError, ValueError):
            return {}
        if n <= 0 or n > self.MAX_BODY:
            return {}
        try:
            data = json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:  # noqa: BLE001 - 请求体解析兜底：任意畸形/编码错误都按空 body 处理
            return {}
        return data if isinstance(data, dict) else {}

    def do_OPTIONS(self):
        self._json({})

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path == "/api/v1/health":
                self._json({"status": "ok", "time": datetime.now().isoformat(timespec="seconds"),
                            "db": str(DB_PATH), "last": _last_stats})
            elif u.path == "/api/v1/signals":
                limit = safe_limit(q.get("limit", ["20"])[0])
                grade = q.get("grade", [None])[0]
                self._json({"items": query_signals(limit, grade)})
            elif u.path == "/api/v1/stats":
                self._json(_last_stats)
            else:
                self._json({"error": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001 - GET 路由兜底：任意异常统一转 500，不拖垮扫描服务
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    def do_POST(self):
        u = urlparse(self.path)
        body = self._body()
        try:
            if u.path == "/api/v1/scan/run":
                self._json(run_scan(safe_pool(body.get("pool", 300), 300), body.get("params")))
            elif u.path == "/api/v1/backtest":
                pool = safe_pool(body.get("pool", 800), 800)
                cfg = sanitize_params(body.get("params"))
                b = backtest(get_universe(pool), cfg)
                b["trades"] = b["trades"][:100]
                self._json(b)
            elif u.path == "/api/v1/optimize":
                self._json(optimize(get_universe(safe_pool(body.get("pool", 500), 500))))
            elif u.path == "/api/v1/portfolio":
                pool = safe_pool(body.get("pool", 300), 300)
                cfg = sanitize_params(body.get("params"))
                result = scan_market(get_universe(pool), cfg)
                self._json(build_portfolio(result, **portfolio_args(body)))
            else:
                self._json({"error": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001 - POST 路由兜底：任意异常统一转 500，不拖垮扫描服务
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)


# ---------------------------------------------------------------- 定时调度
def cron_loop(hour: int, minute: int) -> None:
    """盘后定时全量扫描：每天在指定时间触发一次，避免重复。"""
    last_day = None
    while True:
        now = datetime.now()
        if (now.hour, now.minute) == (hour, minute) and last_day != now.date():
            last_day = now.date()
            try:
                r = run_scan(1200, None)
                print(f"[cron] {now} scan done: strong={r['strong']} latency={r['latency_ms']}ms")
            except Exception as exc:  # noqa: BLE001 - 定时任务兜底：单次扫描失败只告警，守护进程继续
                print(f"[cron] failed: {exc}")
        time.sleep(30)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()

    init_db()
    hour = os.getenv("SCAN_CRON_HOUR")
    minute = os.getenv("SCAN_CRON_MINUTE")
    if hour is not None and minute is not None:
        threading.Thread(target=cron_loop, args=(int(hour), int(minute)),
                         daemon=True).start()
        print(f"[cron] enabled at {int(hour):02d}:{int(minute):02d}")

    # 启动时预热扫描一次，便于 health 立即可用
    try:
        run_scan(300, None)
    except Exception as exc:  # noqa: BLE001 - 预热兜底：预热失败不影响服务正常启动
        print(f"[warmup] failed: {exc}")

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"serving on http://{args.host}:{args.port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
