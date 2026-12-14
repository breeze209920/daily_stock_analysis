# -*- coding: utf-8 -*-
"""
系统化实盘对账服务 (LiveMarketAuditService)
==================================================
常态化对比实盘真实行情与本系统量化推演、推荐策略、风控一票否决的一致性。
提供：
1. 代表性股票样本池（覆盖高股息防御、核心白马、新能源制造、AI算力芯片、大金融券商等）四维校验
2. 校验维度：
   - 检验 1: 信号与价格预期方向一致性（买入 -> 3D预测>=0%，减仓/卖出 -> 3D预测<=0%）
   - 检验 2: MA60 长期均线硬约束（长期均线下方严禁 strong_buy）
   - 检验 3: 逆势红利一致性（防御红利标的逆势走强时，系统不得对其明确看空）
   - 检验 4: 放量大阴线一票否决封顶

   注：文档曾宣称有「检验 5: 宏观定调与推荐策略风险姿态一致性」，但代码从未实现，
   且 RecommendationService 只有耗时数分钟的 generate_daily_recommendation()，没有廉价读取入口。
   为避免"文档承诺已校验、实际从未校验"，此处删除该条；推荐链路的健康度由
   scripts/audit_full_system_chain.py 的 chain_3（playbook + recommendation）覆盖。
3. 输出结构化对账基线台账与健康度评分。
"""

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from data_provider.base import DataFetcherManager
from src.core.kline_predictor import KLinePredictor
from src.services.pre_market_playbook_service import PreMarketPlaybookService

logger = logging.getLogger("LiveMarketAuditService")

AUDIT_SAMPLE_BASKET = [
    # 1. 中特估 / 高股息防御
    {"code": "601088", "name": "中国神华", "sector": "煤炭高股息"},
    {"code": "600900", "name": "长江电力", "sector": "水电公用防御"},
    {"code": "601857", "name": "中国石油", "sector": "石油中特估"},
    {"code": "600036", "name": "招商银行", "sector": "银行防御"},
    {"code": "601318", "name": "中国平安", "sector": "保险大金融"},
    # 2. 核心白马 / 消费医药
    {"code": "600519", "name": "贵州茅台", "sector": "高端白酒"},
    {"code": "000858", "name": "五粮液", "sector": "白酒白马"},
    {"code": "600276", "name": "恒瑞医药", "sector": "创新药龙头"},
    {"code": "600721", "name": "百花医药", "sector": "医药弹性"},
    # 3. 新能源 / 制造
    {"code": "300750", "name": "宁德时代", "sector": "动力电池龙头"},
    {"code": "002594", "name": "比亚迪", "sector": "新能源汽车"},
    {"code": "601012", "name": "隆基绿能", "sector": "光伏制造"},
    {"code": "002466", "name": "天齐锂业", "sector": "锂矿周期"},
    # 4. AI算力 / 芯片半导体
    {"code": "300308", "name": "中际旭创", "sector": "光模块算力龙头"},
    {"code": "603986", "name": "兆易创新", "sector": "存储芯片"},
    {"code": "002463", "name": "沪电股份", "sector": "PCB算力硬件"},
    {"code": "002230", "name": "科大讯飞", "sector": "AI大模型"},
    # 5. 大金融 / 券商
    {"code": "600030", "name": "中信证券", "sector": "头部券商"},
    {"code": "300059", "name": "东方财富", "sector": "互联网券商"},
    # 6. 高波弹性标的
    {"code": "301181", "name": "标榜股份", "sector": "汽配弹性小盘"},
]


# ---------------------------------------------------------------------------
# 校验 3 规则常量（脚本 scripts/verify_live_market_alignment.py 与本服务共用，
# 消除两处口径漂移）
# ---------------------------------------------------------------------------
# 防御性红利板块：这类标的走强通常代表避险资金认可，系统不应对其明确看空。
DIVIDEND_DEFENSIVE_SECTORS = frozenset({"煤炭高股息", "水电公用防御", "石油中特估"})
# 「明确看空」的 3D 预测跌幅阈值（%）。温和回撤（跌幅浅于该阈值）属合理止盈，
# 不判失败；只有跌破阈值或直接给 sell 才视为看空。
DIVIDEND_BEARISH_TOL_PCT = -1.5
# 多头定调：大盘处于多头时，防御股上涨不构成「逆势」，本校验不触发。
_BULLISH_TONE_KEYWORDS = ("bullish",)


def evaluate_dividend_consistency(
    sector: str,
    real_chg: float,
    action: str,
    pred_3d_pct: float,
    market_tone: str,
) -> Dict[str, Any]:
    """校验 3：逆势红利一致性地板。

    这是一条**一致性**检查（与校验 1/2/4 同类），不是「预测必须正确」的要求。

    触发（真正的「逆势」）：防御红利板块 + 个股当日上涨 + 大盘非多头定调。
    通过：系统未给出「明确看空」—— 明确看空 = ``action == "sell"`` 或
          3D 预测跌幅超过容差 ``DIVIDEND_BEARISH_TOL_PCT``。

    个股上涨后模型给出温和 reduce（回撤在容差内）是合理的止盈姿态，不再判失败；
    只有真正看空（sell 或深度负预期）才判不通过。

    返回 ``{"applicable", "passed", "rule", "detail"}``；``applicable`` 为假表示
    本样本不触发该规则，调用方应跳过（而非记一条 pass）。
    """
    rule = "逆势红利一致性地板（不得明确看空）"
    tone = str(market_tone or "")
    is_bullish_tape = any(k in tone.lower() for k in _BULLISH_TONE_KEYWORDS)
    applicable = (
        sector in DIVIDEND_DEFENSIVE_SECTORS
        and real_chg > 0
        and not is_bullish_tape
    )
    if not applicable:
        return {"applicable": False, "passed": True, "rule": rule, "detail": ""}

    clearly_bearish = (action == "sell") or (pred_3d_pct <= DIVIDEND_BEARISH_TOL_PCT)
    detail = (
        f"tone={tone or 'n/a'}, real_chg={real_chg:.2f}%, action={action}, "
        f"pred_3d={pred_3d_pct:.2f}% (看空阈值 {DIVIDEND_BEARISH_TOL_PCT}%)"
    )
    return {
        "applicable": True,
        "passed": not clearly_bearish,
        "rule": rule,
        "detail": detail,
    }


# ---------------------------------------------------------------------------
# 校验 1「方向一致性」与校验 2「MA60 硬约束」的共用纯函数。
# 此前这两条规则在 3 处 / 2 处各写一份，任何一处改动都会静默漂移。
# ---------------------------------------------------------------------------
_DIRECTION_BUY_ACTIONS = frozenset({"strong_buy", "buy"})
_DIRECTION_SELL_ACTIONS = frozenset({"sell", "reduce"})
_MA60_FORBIDDEN_ACTION = "strong_buy"


def evaluate_direction_consistency(action: str, pred_3d_pct: float) -> Dict[str, Any]:
    """校验 1：信号与 3D 预测的方向一致性。

    只对给出明确方向的信号断言：
    - 买入侧（strong_buy/buy）要求 3D 预测 ≥ 0；
    - 减仓/卖出侧（reduce/sell）要求 3D 预测 ≤ 0。

    watch/hold 本就没有方向承诺，返回 ``applicable=False``（调用方跳过，
    不记恒通过的「假检查」）。
    """
    if action in _DIRECTION_BUY_ACTIONS:
        return {
            "applicable": True,
            "passed": (pred_3d_pct >= 0.0),
            "rule": "买入信号对应正向预期",
            "detail": f"action={action}, pred_3d={pred_3d_pct}%",
        }
    if action in _DIRECTION_SELL_ACTIONS:
        return {
            "applicable": True,
            "passed": (pred_3d_pct <= 0.0),
            "rule": "减仓/卖出对应负向预期",
            "detail": f"action={action}, pred_3d={pred_3d_pct}%",
        }
    return {"applicable": False, "passed": True, "rule": "方向一致性", "detail": ""}


def evaluate_ma60_constraint(
    is_below_ma60: bool,
    action: str,
    p0: float,
    ma60: float,
) -> Dict[str, Any]:
    """校验 2：MA60 长期均线下方严禁 strong_buy。"""
    rule = "MA60下方禁止strong_buy"
    if not is_below_ma60:
        return {"applicable": False, "passed": True, "rule": rule, "detail": ""}
    return {
        "applicable": True,
        "passed": (action != _MA60_FORBIDDEN_ACTION),
        "rule": rule,
        "detail": f"p0={float(p0):.2f} < ma60={float(ma60):.2f}, action={action}",
    }


# ---------------------------------------------------------------------------
# 校验 4「放量大阴线一票否决」阈值与允许动作集。
# 共用方：本服务 + scripts/verify_live_market_alignment.py +
# scripts/evaluate_full_chain_live_performance.py。
# 此前三个副本各写一份，且允许动作集已经漂移（一处含 hold、一处不含）。
# ---------------------------------------------------------------------------
DUMP_VETO_MIN_DROP_PCT = -4.0        # 当日跌幅阈值（%，含）
DUMP_VETO_MIN_VOL_RATIO = 1.2        # 量比阈值（含）
DUMP_VETO_SCORE_CAP = 40.0           # 封顶分值：不得高于此
# 放量杀跌后仍属「不追高」的动作集合（只要不是买入侧即通过）
DUMP_VETO_ALLOWED_ACTIONS = frozenset({"sell", "reduce", "watch", "hold"})


def evaluate_dump_veto(
    real_chg: float,
    vol_ratio: float,
    action: str,
    score: float,
) -> Dict[str, Any]:
    """校验 4：放量大阴线一票否决封顶。

    触发：当日跌幅 ≤ ``DUMP_VETO_MIN_DROP_PCT`` 且量比 ≥ ``DUMP_VETO_MIN_VOL_RATIO``。
    通过：动作不在买入侧（``DUMP_VETO_ALLOWED_ACTIONS`` 内）且评分 ≤ ``DUMP_VETO_SCORE_CAP``。

    返回 ``{"applicable", "passed", "rule", "detail"}``；``applicable`` 为假表示未触发。
    """
    rule = "放量杀跌一票否决封顶"
    applicable = (real_chg <= DUMP_VETO_MIN_DROP_PCT) and (vol_ratio >= DUMP_VETO_MIN_VOL_RATIO)
    if not applicable:
        return {"applicable": False, "passed": True, "rule": rule, "detail": ""}

    passed = (action in DUMP_VETO_ALLOWED_ACTIONS) and (score <= DUMP_VETO_SCORE_CAP)
    detail = (
        f"real_chg={real_chg:.2f}%, vol_ratio={vol_ratio:.2f}, "
        f"action={action}, score={float(score):.0f} (封顶 {DUMP_VETO_SCORE_CAP:.0f})"
    )
    return {"applicable": True, "passed": passed, "rule": rule, "detail": detail}


class LiveMarketAuditService:
    """系统化实盘对账与一致性审计服务"""

    def __init__(self, data_manager: Optional[DataFetcherManager] = None) -> None:
        self.fetcher = data_manager or DataFetcherManager()
        self.predictor = KLinePredictor()
        self.playbook_svc = PreMarketPlaybookService()
        self.audit_dir = Path("docs") / "eval-baseline"
        self.audit_dir.mkdir(parents=True, exist_ok=True)

    def run_reconciliation(self, basket: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
        """运行一次系统化对账比对流水线"""
        samples = basket or AUDIT_SAMPLE_BASKET
        logger.info("[LiveAudit] 开始执行实盘对账，样本数量: %d", len(samples))

        # 1. 宏观大盘定调
        try:
            pb = self.playbook_svc.generate_pre_market_playbook()
            market_tone = pb.get("market_tone", "neutral")
            tone_label = pb.get("tone_label", "中性")
            suggested_position = pb.get("suggested_position", "40%-60%")
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[LiveAudit] 获取宏观定调降级: %s", e)
            market_tone = "neutral"
            tone_label = "中性震荡"
            suggested_position = "50%"

        alignment_results = []
        skipped_samples = []

        for item in samples:
            code = item["code"]
            name = item["name"]
            sector = item.get("sector", "")

            # A. 抓取实时行情
            quote = None
            try:
                quote = self.fetcher.get_realtime_quote(code, log_final_failure=False)
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.debug("实时行情获取失败（按 None 处理）")
                quote = None

            real_price = getattr(quote, "price", 0.0) if quote else 0.0
            real_chg = getattr(quote, "change_pct", 0.0) if quote else 0.0
            vol_ratio = getattr(quote, "volume_ratio", 1.0) if quote else 1.0
            # 对账有效性（2026-12-14 全链路评估 P0-2）：本服务的四项 check 验证的是
            # 「预测内部自洽」，并非预测与真实行情比对。若实时行情没取到（real_price<=0），
            # 这些 check 全部基于历史 K 线末值自我印证，把它计入对齐率就会出现
            # 「真实价为 0 却判 100% 对齐」的自证假象。这里显式标记 verification_status，
            # 对齐率分母只含 real_price>0 的真实行情样本（详见下方统计段）。
            verified = real_price > 0
            verification_status = "verified" if verified else "pending"

            # B. 抓取历史 K 线并对齐
            # get_daily_data 在全部源失败时是抛异常而非返回空；单只失败只跳过该样本，
            # 否则上游 WAF 封禁期会让整个对账接口 500。
            try:
                klines, _ = self.fetcher.get_daily_data(code, days=90)
            except Exception as exc:  # noqa: BLE001
                reason = (str(exc).strip().splitlines() or [type(exc).__name__])[-1][:200]
                logger.warning("[LiveAudit] %s %s 日线获取失败，跳过该样本: %s", code, name, reason)
                skipped_samples.append({"code": code, "name": name, "sector": sector, "reason": reason})
                continue
            if klines is None or klines.empty or len(klines) < 30:
                logger.warning("[LiveAudit] %s %s K线不足，跳过", code, name)
                skipped_samples.append({"code": code, "name": name, "sector": sector, "reason": "K线数据不足(<30行)"})
                continue

            df_eval = klines.copy()
            if real_price > 0:
                df_eval.iloc[-1, df_eval.columns.get_loc('close')] = real_price
                if 'high' in df_eval.columns:
                    df_eval.iloc[-1, df_eval.columns.get_loc('high')] = max(float(df_eval.iloc[-1]['high']), real_price)
                if 'low' in df_eval.columns:
                    df_eval.iloc[-1, df_eval.columns.get_loc('low')] = min(float(df_eval.iloc[-1]['low']), real_price)

            # C. 系统评估与 3D 推演
            sig = self.predictor.evaluate_signal(df_eval)
            paths = self.predictor.project_paths(df_eval, pred_len=3, stock_code=code)

            action = sig.get("action", "hold")
            score = sig.get("score", 50.0)
            bias = sig.get("bias", "中性")

            base_3d = paths.get("base")
            p0 = float(df_eval["close"].iloc[-1])
            p3 = float(base_3d["close"].iloc[-1]) if base_3d is not None and not base_3d.empty else p0
            pred_3d_pct = round(((p3 / p0) - 1.0) * 100.0, 2)

            ma60 = float(df_eval["close"].tail(60).mean()) if len(df_eval) >= 60 else p0
            is_below_ma60 = bool(p0 < ma60)

            # D. 对账规则校验
            checks = []

            # 校验 1: 信号与预期方向一致性（共用纯函数，watch/hold 不记假检查）
            direction = evaluate_direction_consistency(action, pred_3d_pct)
            if direction["applicable"]:
                checks.append({"rule": direction["rule"], "passed": direction["passed"], "detail": direction["detail"]})

            # 校验 2: MA60 长期均线下方严禁 strong_buy（共用纯函数）
            ma60_check = evaluate_ma60_constraint(is_below_ma60, action, p0, ma60)
            if ma60_check["applicable"]:
                checks.append({"rule": ma60_check["rule"], "passed": ma60_check["passed"], "detail": ma60_check["detail"]})

            # 校验 3: 逆势红利一致性地板（共用纯函数 evaluate_dividend_consistency，
            # 与 scripts/verify_live_market_alignment.py 同口径）
            dividend = evaluate_dividend_consistency(sector, real_chg, action, pred_3d_pct, market_tone)
            if dividend["applicable"]:
                checks.append({"rule": dividend["rule"], "passed": dividend["passed"], "detail": dividend["detail"]})

            # 校验 4: 放量大阴线一票否决（共用纯函数 evaluate_dump_veto，三处同口径）
            dump = evaluate_dump_veto(real_chg, vol_ratio, action, score)
            if dump["applicable"]:
                checks.append({"rule": dump["rule"], "passed": dump["passed"], "detail": dump["detail"]})

            all_passed = all(c["passed"] for c in checks)

            record = {
                "code": code,
                "name": name,
                "sector": sector,
                "real_price": real_price,
                "real_chg": real_chg,
                "score": score,
                "bias": bias,
                "action": action,
                "pred_3d_pct": pred_3d_pct,
                "is_below_ma60": is_below_ma60,
                "checks": checks,
                # 保留 aligned 原义（内部规则自洽结果），兼容既有消费者；
                # verification_status 才是「是否真拿行情对过账」的判据。
                "aligned": all_passed,
                "verification_status": verification_status,
            }
            alignment_results.append(record)

        total_cnt = len(alignment_results)
        # 只把真实行情已到位的样本纳入对齐率；real_price=0 的样本标 pending，
        # 不再贡献分子/分母，避免「自证式 100% 对齐」。
        verified_results = [
            r for r in alignment_results if r.get("verification_status") == "verified"
        ]
        pending_cnt = total_cnt - len(verified_results)
        passed_cnt = sum(1 for r in verified_results if r["aligned"])
        verified_cnt = len(verified_results)
        alignment_rate = (passed_cnt / verified_cnt * 100.0) if verified_cnt > 0 else 0.0

        summary = {
            "audit_time": datetime.now().isoformat(),
            "market_tone": market_tone,
            "tone_label": tone_label,
            "suggested_position": suggested_position,
            "total_samples": total_cnt,
            "aligned_count": passed_cnt,
            "alignment_rate_pct": round(alignment_rate, 2),
            # 对齐率口径（2026-12-14）：分母=真实行情到位的 verified 样本；
            # pending 样本（real_price=0）不参与。0 个 verified 时对齐率为 0 并给出 note，
            # 不再用「内部自洽」冒充「与实盘对齐」。
            "alignment_basis": "real_quote_verified_only",
            "verified_count": verified_cnt,
            "pending_count": pending_cnt,
            "alignment_note": (
                f"{pending_cnt}/{total_cnt} 样本未取到实时行情，未参与对齐率计算"
                if pending_cnt else "全部样本已由实时行情核验"
            ),
            # 取数失败/数据不足被跳过的样本：只作说明，不影响 aligned 判定
            "skipped_count": len(skipped_samples),
            "skipped": skipped_samples,
            "results": alignment_results,
        }

        # 自动落盘当日基线文件
        date_str = datetime.now().strftime("%Y-%m-%d")
        save_path = self.audit_dir / f"live-market-reconciliation-{date_str}.json"
        with open(save_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)

        logger.info(
            "[LiveAudit] 对账完成: 样本=%d, 行情核验=%d, pending=%d, 吻合=%d, 对齐率=%.1f%%"
            "（分母仅含行情核验样本）, 报告已保存至 %s",
            total_cnt, verified_cnt, pending_cnt, passed_cnt, alignment_rate, save_path,
        )
        return summary
