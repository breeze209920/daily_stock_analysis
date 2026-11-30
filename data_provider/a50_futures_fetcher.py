# -*- coding: utf-8 -*-
"""
================================================================================
富时中国 A50 期指与开盘溢价数据抓取器 (A50 Futures & Cross-Border Fetcher)
================================================================================

职责：
1. 实时获取新加坡交易所 (SGX) 富时中国 A50 指数期货主力连续合约行情；
2. 获取早盘 09:15-09:25 北向资金撮合意向流向与净流入态势；
3. 获取核心科技龙头与权重蓝筹的集合竞价与开盘量能承接数据；
4. 提供健壮的重试、缓存与降级机制（支持离线/网络波动时的优雅降级）。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 核心监控科技龙头与权重蓝筹清单（用于早盘 09:30-09:45 承接力测算）
TECH_LEADERS = [
    {"code": "600584", "name": "长电科技", "sector": "半导体封测"},
    {"code": "688981", "name": "中芯国际", "sector": "晶圆代工"},
    {"code": "002230", "name": "科大讯飞", "sector": "AI应用/大模型"},
    {"code": "300033", "name": "同花顺", "sector": "金融科技/AI"},
    {"code": "002475", "name": "立讯精密", "sector": "消费电子/算力硬件"},
    {"code": "603986", "name": "兆易创新", "sector": "存储/MCU"},
    {"code": "300308", "name": "中际旭创", "sector": "光模块/CPO"},
    {"code": "002463", "name": "沪电股份", "sector": "PCB/AI服务器"},
]

WEIGHT_LEADERS = [
    {"code": "600519", "name": "贵州茅台", "sector": "白酒/核心资产"},
    {"code": "601318", "name": "中国平安", "sector": "非银金融/保险"},
    {"code": "600036", "name": "招商银行", "sector": "银行/核心权重"},
    {"code": "300750", "name": "宁德时代", "sector": "新能源/创业板龙头"},
    {"code": "601857", "name": "中国石油", "sector": "中字头/能源权重"},
    {"code": "600900", "name": "长江电力", "sector": "公用事业/高股息托底"},
]


class A50FuturesFetcher:
    """富时中国 A50 期指与开盘数据抓取器"""

    _cache: Dict[str, Any] = {}
    _cache_time: float = 0.0
    _CACHE_TTL = 30.0  # 30 秒缓存，满足数据延迟要求

    @classmethod
    def get_a50_futures_quote(cls) -> Dict[str, Any]:
        """
        获取富时中国 A50 指数期货实时行情
        返回字段：
        - symbol: 代码 (如 A50 / CN)
        - name: 名称 (富时中国A50期指)
        - price: 最新价
        - change_pct: 涨跌幅 (%)
        - change_val: 涨跌额
        - high: 最高价
        - low: 最低价
        - open: 开盘价
        - prev_close: 昨结价
        - updated_at: 更新时间
        - source: 数据源
        """
        now = time.time()
        if "a50_quote" in cls._cache and (now - cls._cache_time) < cls._CACHE_TTL:
            return cls._cache["a50_quote"]

        # 尝试通过 akshare 或新浪/东方财富期货接口抓取
        quote = cls._fetch_a50_live()
        if quote:
            cls._cache["a50_quote"] = quote
            cls._cache_time = now
            return quote

        # 降级备用：返回最近一次成功缓存或默认平稳基准
        return cls._cache.get("a50_quote", {
            "symbol": "CN",
            "name": "富时中国A50期指",
            "price": 12500.0,
            "change_pct": 0.0,
            "change_val": 0.0,
            "high": 12550.0,
            "low": 12480.0,
            "open": 12500.0,
            "prev_close": 12500.0,
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "source": "fallback_baseline",
            "is_fallback": True,
        })

    @classmethod
    def _fetch_a50_live(cls) -> Optional[Dict[str, Any]]:
        """从三方数据源获取最新 A50 期指"""
        try:
            import akshare as ak
            # 尝试获取外盘期货实时行情
            df = ak.futures_foreign_commodity_realtime(symbol="富时中国A50指数")
            if df is not None and not df.empty:
                row = df.iloc[0]
                latest_price = float(row.get("最新价", 0) or 0)
                change_pct = float(row.get("涨跌幅", 0) or 0)
                change_val = float(row.get("涨跌额", 0) or 0)
                open_p = float(row.get("开盘价", latest_price) or latest_price)
                high_p = float(row.get("最高价", latest_price) or latest_price)
                low_p = float(row.get("最低价", latest_price) or latest_price)
                prev_c = float(row.get("昨结", latest_price) or latest_price)

                return {
                    "symbol": "CN",
                    "name": "富时中国A50期指",
                    "price": latest_price,
                    "change_pct": round(change_pct, 2),
                    "change_val": round(change_val, 2),
                    "open": open_p,
                    "high": high_p,
                    "low": low_p,
                    "prev_close": prev_c,
                    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "source": "akshare_futures",
                    "is_fallback": False,
                }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.debug("[A50FuturesFetcher] akshare 获取 A50 失败，尝试备用接口: %s", exc)

        # 备用方案 2：请求东财或新浪外盘期货 HTTP API
        try:
            import urllib.request
            # 新浪富时A50行情代码: hf_CHA50CFD
            url = "https://hq.sinajs.cn/list=hf_CHA50CFD"
            req = urllib.request.Request(url, headers={"Referer": "https://finance.sina.com.cn"})
            with urllib.request.urlopen(req, timeout=3) as resp:
                content = resp.read().decode("gbk", errors="ignore")
                if "hf_CHA50CFD=" in content:
                    raw_data = content.split("=")[1].strip().strip('"').strip(';')
                    parts = raw_data.split(",")
                    if len(parts) >= 13:
                        price = float(parts[0])
                        open_p = float(parts[8])
                        high_p = float(parts[4])
                        low_p = float(parts[5])
                        prev_c = float(parts[7])
                        change_pct = round(((price - prev_c) / prev_c) * 100, 2) if prev_c > 0 else 0.0
                        return {
                            "symbol": "CHA50CFD",
                            "name": "富时中国A50期指",
                            "price": price,
                            "change_pct": change_pct,
                            "change_val": round(price - prev_c, 2),
                            "open": open_p,
                            "high": high_p,
                            "low": low_p,
                            "prev_close": prev_c,
                            "updated_at": f"{parts[12]} {parts[6]}" if len(parts) > 12 else time.strftime("%Y-%m-%d %H:%M:%S"),
                            "source": "sina_futures",
                            "is_fallback": False,
                        }
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.warning("[A50FuturesFetcher] 新浪 A50 获取失败: %s", e)

        return None

    @classmethod
    def get_northbound_intention(cls) -> Dict[str, Any]:
        """
        获取集合竞价时段北向资金撮合意向流向
        返回：
        - net_flow_w: 净流入预测/实时金额（万元）
        - direction: inflow / outflow / neutral
        - intensity_label: 强力做多 / 温和流入 / 净流出承压 / 平稳
        - source: 东方财富 / 实时网关
        """
        try:
            from data_provider.cross_border_flow import CrossBorderFlowFetcher
            flow = CrossBorderFlowFetcher.get_northbound_flow()
            if flow and "value_w" in flow:
                val = float(flow["value_w"])
                direction = "inflow" if val > 5000 else "outflow" if val < -5000 else "neutral"
                intensity = (
                    "大幅净流入·共振抢筹" if val > 20000 else
                    "温和流入·多头意向" if val > 5000 else
                    "大幅流出·避险抛售" if val < -20000 else
                    "小幅流出·观望" if val < -5000 else "中性平衡"
                )
                return {
                    "net_flow_w": val,
                    "net_flow_str": f"{val / 10000:+.2f} 亿元" if abs(val) >= 10000 else f"{val:+.0f} 万元",
                    "direction": direction,
                    "intensity_label": intensity,
                    "source": "eastmoney_hsgt",
                    "date": flow.get("date", ""),
                }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.warning("[A50FuturesFetcher] 北向资金意向获取失败: %s", exc)

        return {
            "net_flow_w": 0.0,
            "net_flow_str": "0.00 亿元",
            "direction": "neutral",
            "intensity_label": "中性平稳",
            "source": "default_neutral",
        }

    @classmethod
    def get_leader_basket_quotes(cls) -> Dict[str, List[Dict[str, Any]]]:
        """
        获取科技龙头与权重龙头的盘口快照（用于 09:30-09:45 承接量能评估）
        """
        tech_results: List[Dict[str, Any]] = []
        weight_results: List[Dict[str, Any]] = []

        try:
            from data_provider.akshare_fetcher import AkshareFetcher
            fetcher = AkshareFetcher()
            all_codes = [x["code"] for x in TECH_LEADERS] + [x["code"] for x in WEIGHT_LEADERS]
            quotes_dict = {}
            for code in all_codes:
                try:
                    q = fetcher.get_realtime_quote(code)
                    if q:
                        quotes_dict[code] = q
                except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                    logger.debug("A50 通道探测失败（跳过候选）")
                    continue

            def _safe_val(obj, *keys, default=0.0):
                if obj is None:
                    return default
                for k in keys:
                    if isinstance(obj, dict) and k in obj and obj[k] is not None:
                        return obj[k]
                    elif hasattr(obj, k) and getattr(obj, k) is not None:
                        return getattr(obj, k)
                return default

            for t in TECH_LEADERS:
                c = t["code"]
                q = quotes_dict.get(c)
                price = float(_safe_val(q, "price", "current_price", default=0.0))
                change_pct = float(_safe_val(q, "change_pct", "pct_change", default=0.0))
                vol = float(_safe_val(q, "volume", default=0.0))
                amount = float(_safe_val(q, "amount", default=0.0))
                open_pct = float(_safe_val(q, "open_pct", default=change_pct))
                tech_results.append({
                    **t,
                    "price": price,
                    "change_pct": change_pct,
                    "volume": vol,
                    "amount_w": round(amount / 10000, 2),
                    "open_pct": open_pct,
                })

            for w in WEIGHT_LEADERS:
                c = w["code"]
                q = quotes_dict.get(c)
                price = float(_safe_val(q, "price", "current_price", default=0.0))
                change_pct = float(_safe_val(q, "change_pct", "pct_change", default=0.0))
                vol = float(_safe_val(q, "volume", default=0.0))
                amount = float(_safe_val(q, "amount", default=0.0))
                open_pct = float(_safe_val(q, "open_pct", default=change_pct))
                weight_results.append({
                    **w,
                    "price": price,
                    "change_pct": change_pct,
                    "volume": vol,
                    "amount_w": round(amount / 10000, 2),
                    "open_pct": open_pct,
                })
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.warning("[A50FuturesFetcher] 龙头股行情抓取降级: %s", e)
            tech_results = [{**t, "price": 0.0, "change_pct": 0.0, "volume": 0.0, "amount_w": 0.0, "open_pct": 0.0} for t in TECH_LEADERS]
            weight_results = [{**w, "price": 0.0, "change_pct": 0.0, "volume": 0.0, "amount_w": 0.0, "open_pct": 0.0} for w in WEIGHT_LEADERS]

        return {
            "tech_leaders": tech_results,
            "weight_leaders": weight_results,
        }
