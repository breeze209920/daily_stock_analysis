# -*- coding: utf-8 -*-
"""
全系统全链路自动化健康自检与深度审计脚本
覆盖 4 大核心链路（链路 5 的极端边界测试并入链路 2）：
1. 数据源链路 (Data Providers: A50, 北向, 龙头, 实时行情, 历史K线)
   —— 会区分「真实数据」与「兜底/合成数据」：兜底不再算 ok（历史假通过问题）
2. 量化与推演引擎 (KLinePredictor, IntradayQuantEngine) + 极端边界（空帧/短序列）
3. 业务推荐与作战指引 (Playbook, Recommendation)
   —— Sparrow 批量筛选已迁至 screening_service，这里标记为 skipped 而不是判失败
4. API 路由层契约：以 app.openapi() 的路由契约为主判据；
   探测请求收到 401/403 记为 auth_gated（ADMIN_AUTH_ENABLED=true 时属预期行为），
   不再把「未鉴权 401」当成契约失败

退出码：verdict.passed 为假时返回 1（便于接 CI / 定时任务），否则 0。
降级（degraded，如盘后 A50/北向兜底）只记 warning，不影响退出码。
"""

import json
import logging
import os
import subprocess
import sys
from datetime import datetime
from typing import Callable

import pandas as pd

sys.path.insert(0, os.path.abspath("."))

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("SystemAudit")

# 每条链路的硬超时（秒）。数据源降级时（如腾讯 K 线全线 501 → 逐源回退重试）
# 整轮审计可能被拖到十几分钟甚至看似"卡死"；实测 2026-10-09 盘中 chain1 单段
# 就要 121s。超时记为失败并写进报告，保证这个脚本能被当冒烟用。
#
# 分链路给预算：chain_3 是**重活**（recommendation = 候选池构建 + 全市场精品扫描 +
# 逐只行情，盘中实测 >240s 仍未完），给它 600s；其余按轻量检查给 240s。
# 环境变量 AUDIT_CHAIN_TIMEOUT 可对所有链路统一覆盖（CI 快速冒烟用）。
_CHAIN_TIMEOUT_DEFAULTS = {
    "chain_1_data_providers": 240,
    "chain_2_core_quant": 120,
    "chain_3_business_services": 600,
    "chain_4_api_endpoints": 240,
}
_uniform_timeout = os.getenv("AUDIT_CHAIN_TIMEOUT")


def chain_timeout_for(name: str) -> int:
    """取该链路的超时预算（AUDIT_CHAIN_TIMEOUT 优先，其次分链路默认值）。"""
    if _uniform_timeout:
        return int(_uniform_timeout)
    return _CHAIN_TIMEOUT_DEFAULTS.get(name, 240)


_CHILD_CHAIN_SNIPPET = (
    "import importlib.util,json,sys\n"
    "spec=importlib.util.spec_from_file_location('audit_chain', sys.argv[1])\n"
    "m=importlib.util.module_from_spec(spec)\n"
    "spec.loader.exec_module(m)\n"
    "print('__RESULT__'+json.dumps(getattr(m, sys.argv[2])(), ensure_ascii=False, default=str))\n"
)


def run_chain(name: str, fn: Callable[[], dict]) -> dict:
    """在**子进程**里跑单条链路并施加硬超时，超时/崩溃都收敛成 {ok: False, error}。

    为什么必须用子进程而不是 signal.alarm：本仓业务代码里有大量宽泛的
    ``except Exception``（数据源回退、服务降级都在用），SIGALRM 抛出的异常会被
    它们吞掉，闹钟只响一次，链路照样能跑到十几分钟 —— 实测确认（AUDIT_CHAIN_TIMEOUT=5
    时 alarm 版仍然卡住）。子进程 + subprocess timeout 才是真上限。
    子进程里 logging 走 stderr，stdout 只留一行 __RESULT__ 前缀的 JSON。
    """
    started = datetime.now()
    budget = chain_timeout_for(name)
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _CHILD_CHAIN_SNIPPET, os.path.abspath(__file__), fn.__name__],
            capture_output=True, text=True, timeout=budget,
        )
    except subprocess.TimeoutExpired:
        logger.error("[%s] 超时（>%ss），已终止子进程", name, budget)
        return {"ok": False, "error": "chain_timeout: exceeded %ss" % budget,
                "_elapsed_sec": round((datetime.now() - started).total_seconds(), 1),
                "_timeout_budget_sec": budget}

    payload = None
    for line in reversed(proc.stdout.splitlines()):
        if line.startswith("__RESULT__"):
            payload = line[len("__RESULT__"):]
            break
    elapsed = round((datetime.now() - started).total_seconds(), 1)
    if payload is None:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        logger.error("[%s] 子进程无结果（退出码 %s）: %s", name, proc.returncode, " | ".join(tail))
        return {"ok": False, "error": "chain_crash(exit=%s): %s" % (proc.returncode, " | ".join(tail)),
                "_elapsed_sec": elapsed}
    try:
        result = json.loads(payload)
    except ValueError as exc:
        return {"ok": False, "error": "chain_bad_json: %s" % exc, "_elapsed_sec": elapsed}
    result.setdefault("_elapsed_sec", elapsed)
    logger.info("[%s] 完成，用时 %ss", name, elapsed)
    return result

def audit_data_provider_chain():
    """链路 1: 数据提供层审计

    「有返回」不等于「拿到了真实数据」：A50/北向在取不到上游时会返回**合成兜底**
    （is_fallback=True / source=fallback_baseline / default_neutral）。历史版本只看
    bool(quote)，于是上游挂掉时链路 1 仍报 ok=True —— 假通过。这里显式区分：
    ok 要求真实数据；兜底记 degraded（warning），并写明原因。
    """
    logger.info("=== [链路 1] 开始审计数据提供层 ===")
    results = {}

    try:
        from data_provider.a50_futures_fetcher import A50FuturesFetcher

        a50 = A50FuturesFetcher.get_a50_futures_quote() or {}
        a50_source = str(a50.get("source") or "")
        a50_fallback = bool(a50.get("is_fallback")) or a50_source.startswith("fallback")
        results["a50"] = {
            "ok": bool(a50) and not a50_fallback,
            "degraded": a50_fallback,
            "degraded_reason": "返回合成基线（上游未取到真实期指）" if a50_fallback else None,
            "source": a50_source or None,
            "data": a50,
        }

        north = A50FuturesFetcher.get_northbound_intention() or {}
        north_source = str(north.get("source") or "")
        north_default = north_source in ("default_neutral", "")
        results["northbound"] = {
            "ok": bool(north) and not north_default,
            "degraded": north_default,
            "degraded_reason": (
                "返回中性兜底：非盘中时段无北向数据（盘后出现属预期）" if north_default else None
            ),
            "source": north_source or None,
            "data": north,
        }

        leaders = A50FuturesFetcher.get_leader_basket_quotes()
        tech_cnt = len(leaders.get("tech_leaders", []))
        weight_cnt = len(leaders.get("weight_leaders", []))
        results["leaders"] = {"ok": (tech_cnt > 0 and weight_cnt > 0), "tech_cnt": tech_cnt, "weight_cnt": weight_cnt}
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
        results["error"] = str(e)
        logger.error(f"[链路 1] 数据源异常: {e}")

    logger.info(f"[链路 1] 数据源审计结果: {results}")
    return results

def audit_core_quant_chain():
    """链路 2: 核心量化引擎与极端边界审计"""
    logger.info("=== [链路 2] 开始审计核心量化与推演引擎 ===")
    results = {}
    try:
        from src.core.kline_predictor import KLinePredictor
        from src.services.quant.intraday_quant_engine import IntradayQuantEngine
        
        predictor = KLinePredictor()
        intraday = IntradayQuantEngine()
        
        # 正常样本
        dates = pd.date_range("2026-06-01", periods=60, freq="B")
        df_normal = pd.DataFrame({
            "date": dates,
            "open": [100.0 + i * 0.2 for i in range(60)],
            "high": [101.0 + i * 0.2 for i in range(60)],
            "low": [99.0 + i * 0.2 for i in range(60)],
            "close": [100.5 + i * 0.2 for i in range(60)],
            "volume": [50000] * 60,
            "amount": [5000000.0] * 60,
        })
        
        res_normal = predictor.evaluate_signal(df_normal)
        paths_normal = predictor.project_paths(df_normal, pred_len=5, stock_code="600519")
        res_intraday = intraday.predict(df_normal)
        
        results["normal_kline"] = {
            "evaluate_ok": bool(res_normal.get("action")),
            "paths_ok": not paths_normal["base"].empty,
            "intraday_ok": res_intraday.get("ok"),
            "drift_pct": paths_normal.get("drift_pct")
        }
        
        # 极端边界 1: 空 DataFrame
        df_empty = pd.DataFrame()
        res_empty = predictor.evaluate_signal(df_empty)
        paths_empty = predictor.project_paths(df_empty)
        results["boundary_empty"] = {
            "evaluate_handled": res_empty.get("action") == "hold",
            "paths_handled": paths_empty["base"].empty
        }
        
        # 极端边界 2: K 线数量严重不足 (5 根)
        df_short = df_normal.head(5)
        res_short = predictor.evaluate_signal(df_short)
        paths_short = predictor.project_paths(df_short)
        results["boundary_short"] = {
            "evaluate_handled": bool(res_short.get("action")),
            "paths_handled": paths_short["base"].empty
        }
        
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
        results["error"] = str(e)
        logger.error(f"[链路 2] 量化引擎异常: {e}")
        
    logger.info(f"[链路 2] 核心量化审计结果: {results}")
    return results

def audit_services_chain():
    """链路 3: 业务推荐、麻雀战法与操盘指引审计"""
    logger.info("=== [链路 3] 开始审计业务服务层 ===")
    results = {}
    try:
        from src.services.pre_market_playbook_service import PreMarketPlaybookService
        from src.services.recommendation_service import RecommendationService
        # 说明：SparrowService 已不再提供批量筛选入口（原 screen_candidates 调用了一个
        # 全仓不存在的 screen_candidates_for_analysis，已删除）。批量筛选请走
        # screening_service 的 sparrow 方向（_run_sparrow_screening_async）。
        
        playbook_svc = PreMarketPlaybookService()
        rec_svc = RecommendationService()

        
        # 1. Playbook
        pb = playbook_svc.generate_pre_market_playbook()
        results["playbook"] = {
            "ok": bool(pb.get("date")),
            "market_tone": pb.get("market_tone"),
            "min_cash_ratio": pb.get("min_cash_ratio"),
            "scenarios_count": len(pb.get("scenarios", []))
        }
        
        # 2. Recommendation
        rec = rec_svc.generate_daily_recommendation()
        results["recommendation"] = {
            "ok": bool(rec.get("stocks") is not None),
            "stocks_count": len(rec.get("stocks", [])),
            "source": rec.get("source"),
            "market_overview": bool(rec.get("market_overview"))
        }
        
        # 3. Sparrow candidates：批量筛选入口已迁移到 screening_service
        # （_run_sparrow_screening_async）。这里不再留一个恒为 ok=False 的占位——
        # 那会让链路 3 每次都被判失败（假失败）。改为显式 skipped：不参与判定，
        # 并指向真实入口，形状保持兼容。
        results["sparrow"] = {
            "ok": None,
            "skipped": True,
            "candidates_count": None,
            "regime": None,
            "note": "已迁移：src/services/screening_service.py::_run_sparrow_screening_async",
        }
        
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
        results["error"] = str(e)
        logger.error(f"[链路 3] 业务服务层异常: {e}")
        
    logger.info(f"[链路 3] 业务服务审计结果: {results}")
    return results

def audit_api_router_chain():
    """链路 4: API 路由与端点契约审计

    判据分两层：
    * 契约层（主判据）：路径/方法是否注册在 app.openapi() 里 —— 这与鉴权无关，
      不会因为未登录而误判；
    * 探测层：TestClient 实际发请求，401/403 记为 auth_gated。
      ``ADMIN_AUTH_ENABLED=true`` 时未鉴权 401 是**正确行为**，历史版本把它算成
      ok=False，等于链路 4 永远报失败且从未真正验证过（既有假失败也有假安全）。

    入口用 ``api.app``：``server.py`` 是 legacy 别名（uvicorn server:app），
    生产实际入口是 ``main.py --serve-only`` → ``api.app:app``（main.py:954）。
    """
    logger.info("=== [链路 4] 开始审计 API 路由与端点契约 ===")
    results = {}
    probes = {
        "playbook_endpoints": [("today", "/api/v1/playbook/today"), ("history", "/api/v1/playbook/history?days=7")],
        "recommendation_endpoints": [
            ("daily", "/api/v1/recommendation/daily"),
            ("picks", "/api/v1/recommendation/daily-picks"),
        ],
        "screening_endpoint": [("stats", "/api/v1/screening/stats")],
    }
    try:
        from fastapi.testclient import TestClient

        from api.app import app

        paths = app.openapi().get("paths", {})
        contract_detail = {
            route.split("?")[0]: (route.split("?")[0] in paths)
            for group in probes.values() for _, route in group
        }
        results["route_contract"] = {
            "ok": all(contract_detail.values()),
            "route_count": len(paths),
            "detail": contract_detail,
        }

        client = TestClient(app)
        for group, items in probes.items():
            entry: dict = {"auth_gated": False}
            for label, route in items:
                resp = client.get(route)
                registered = route.split("?")[0] in paths
                gated = resp.status_code in (401, 403)
                entry[f"{label}_status"] = resp.status_code
                # ok = 契约已注册且（返回 200 或 鉴权生效的 401/403）
                entry[f"{label}_ok"] = bool(registered and (resp.status_code == 200 or gated))
                entry["auth_gated"] = entry["auth_gated"] or gated
            entry["ok"] = all(v for k, v in entry.items() if k.endswith("_ok"))
            entry["unverified_body"] = entry["auth_gated"]  # 401 时未校验响应体
            results[group] = entry
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
        results["error"] = str(e)
        logger.error(f"[链路 4] API 端点异常: {e}")

    logger.info(f"[链路 4] API 路由审计结果: {results}")
    return results


def _scan_issues(node, path=""):
    """递归收集 error / degraded / ok=False，供总判定使用。

    判定优先级（先判先记，互斥）：error > degraded > ok=False。
    degraded 必须早于 ok=False —— 降级节点同时带 ok=False（表示“非真实数据”），
    但按约定只记 warning、不影响退出码；若先判 ok 会被误记成失败。
    """
    fails, warns = [], []
    if isinstance(node, dict):
        if node.get("error"):
            fails.append("%s: %s" % (path or "<root>", node["error"]))
        elif node.get("degraded") is True:
            warns.append("%s 降级: %s" % (path, node.get("degraded_reason")))
        elif node.get("ok") is False:
            fails.append(path or "<root>")
        for key, value in node.items():
            f, w = _scan_issues(value, "%s.%s" % (path, key) if path else key)
            fails.extend(f)
            warns.extend(w)
    elif isinstance(node, list):
        for idx, value in enumerate(node):
            f, w = _scan_issues(value, "%s[%d]" % (path, idx))
            fails.extend(f)
            warns.extend(w)
    return fails, warns


def run_full_chain_audit():
    budgets = {name: chain_timeout_for(name) for name in _CHAIN_TIMEOUT_DEFAULTS}
    logger.info("🚀 启动系统全链路深度审计...（超时预算 %s）", budgets)
    report = {
        "audit_timestamp": datetime.now().isoformat(),
        "chain_timeout_seconds": budgets,
        "chain_1_data_providers": run_chain("chain_1_data_providers", audit_data_provider_chain),
        "chain_2_core_quant": run_chain("chain_2_core_quant", audit_core_quant_chain),
        "chain_3_business_services": run_chain("chain_3_business_services", audit_services_chain),
        "chain_4_api_endpoints": run_chain("chain_4_api_endpoints", audit_api_router_chain),
    }

    fails, warns = _scan_issues(report)
    report["verdict"] = {
        "passed": not fails,
        "failed_checks": fails,
        "warnings": warns,
    }

    stamp = datetime.now().strftime("%Y-%m-%d")
    out_path = f"docs/eval-baseline/full-system-chain-audit-{stamp}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    logger.info("=" * 62)
    logger.info("🎯 全链路审计总评: %s（失败 %d / 警告 %d）",
                "通过" if report["verdict"]["passed"] else "未通过", len(fails), len(warns))
    for item in fails:
        logger.warning("   ❌ %s", item)
    for item in warns:
        logger.warning("   ⚠️  %s", item)
    logger.info(f"✅ 报告已保存至 {out_path}")
    logger.info("=" * 62)
    return report


if __name__ == "__main__":
    _report = run_full_chain_audit()
    sys.exit(0 if _report["verdict"]["passed"] else 1)
