# -*- coding: utf-8 -*-
"""全球资讯 → 个股关联与影响权重量化引擎 (News-Stock Link Engine)

架构定位（全链路打通的一环）：
  资讯采集(多源) → 清洗/标准化(NewsEvent 统一 schema) → 关联(NLP 规则) →
  影响权重量化(可解释公式) → 融合(与全球姿态/板块方向) → API → 前端展示

设计原则：
- 不依赖外部 LLM：情感/因素/关联全部采用词典与规则，逻辑透明、可复核、可离线测试；
- 标准化数据接口：NewsEvent 统一字段，MongoDB news 集合为主源，热点资讯实时抓取为兜底；
- 影响权重公式：impact = 情感分(±1) × 来源权重 × 时效衰减 × 影响范围权重 × 100，
  时效半衰期 24 小时，来源按 source_priority(1-5) 加权，范围按 个股/板块/市场 分级；
- 融合模型：个股最终信号 = 资讯面 70% + 外围姿态面(开盘前全球评分) 30%，输出可解释文本。
"""

from __future__ import annotations

import logging
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from src.data.stock_index_loader import get_index_stock_name

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 词典与规则（可解释 NLP 基础）
# ---------------------------------------------------------------------------

# 关键影响因素词典：宏观指标 / 政策 / 行业动态
MACRO_KEYWORDS = [
    "CPI", "PPI", "PMI", "GDP", "通胀", "通缩", "失业率", "非农", "利率", "降息", "加息",
    "降准", "汇率", "人民币", "美元指数", "美债", "国债收益率", "油价", "原油", "黄金",
    "大宗商品", "出口", "进口", "社融", "M2", "LPR",
]
POLICY_KEYWORDS = [
    "国务院", "央行", "证监会", "发改委", "工信部", "财政部", "商务部", "银保监", "金融监管",
    "政策", "新规", "试点", "补贴", "减税", "降费", "规划", "专项债", "特别国债", "注册制",
    "并购重组", "增持", "回购", "退市", "立案", "处罚",
]
INDUSTRY_KEYWORDS = [
    "半导体", "芯片", "人工智能", "AI", "算力", "大模型", "机器人", "新能源", "锂电",
    "光伏", "风电", "储能", "汽车", "智能驾驶", "消费电子", "白酒", "医药", "创新药",
    "医疗器械", "地产", "银行", "券商", "保险", "军工", "航天", "农业", "猪肉", "煤炭",
    "石油", "有色", "钢铁", "化工", "纺织", "航运", "物流", "房地产", "基建", "通信",
    "游戏", "传媒", "教育", "旅游", "免税", "跨境电商",
]

FACTOR_CATEGORIES = {
    "macro": ("宏观经济指标", MACRO_KEYWORDS),
    "policy": ("政策变动", POLICY_KEYWORDS),
    "industry": ("行业动态", INDUSTRY_KEYWORDS),
}

# 中文金融情感词典（利好 / 利空）
POSITIVE_WORDS = [
    "增长", "上涨", "大涨", "涨停", "超预期", "突破", "创新高", "回暖", "回升", "复苏",
    "景气", "中标", "签约", "获批", "放量", "增持", "回购", "并购", "重组", "降息",
    "降准", "减税", "补贴", "利好", "提振", "加速", "扩张", "盈利", "预增", "扭亏",
    "现金流改善", "订单饱满", "产能释放", "技术突破", "出口增长",
]
NEGATIVE_WORDS = [
    "下跌", "大跌", "跌停", "下滑", "亏损", "不及预期", "低于预期", "承压", "低迷",
    "萎缩", "减持", "处罚", "立案", "警示", "退市", "违约", "暴雷", "下调", "利空",
    "风险", "拖累", "放缓", "收缩", "裁员", "停产", "召回", "诉讼", "冻结", "质押",
]

# 股票代码正则：6 位数字（A股，含北交所 43/83/87/88 与 92x 号段）。
# 与 src/agent/stock_scope.py 的抽码口径保持一致（[03648] 前缀 + 92 开头的北交所新号段），
# 否则新闻正文里的北交所代码完全匹配不到、拿不到资讯关联与情绪分。
_CODE_RE = re.compile(r"(?<!\d)([03648]\d{5}|92\d{4})(?!\d)")
# 带交易所前缀/后缀的代码：600519.SH / 000001.SZ / 920748.BJ
_PREFIXED_CODE_RE = re.compile(r"(?<!\d)([03648]\d{5}|92\d{4})\.(SH|SZ|BJ)", re.IGNORECASE)

# ── 名称级关联词典 ──────────────────────────────────────────────────────────
# 2026-10-08：原先只用「个股栏」(TrackedPrediction)，而该表仅由用户「打勾收藏」写入，
# 实测长期 0 行 → 名称匹配彻底失效，news→个股只能靠正文里的 6 位代码（召回减半：
# 本地 277 条实测 33/277 → 68/277）。这里并入本地 A 股全市场名录作为回退。
_UNIVERSE_DICT_CACHE: Optional[List[Dict[str, str]]] = None
_UNIVERSE_DICT_LOCK = threading.RLock()
# 回滚开关：设为 0/false 时只保留个股栏词典（恢复改动前的行为）
_UNIVERSE_DICT_ENABLED = os.getenv("NEWS_LINK_UNIVERSE_DICT", "1").strip().lower() not in {
    "0", "false", "no", "off",
}


def _load_universe_stocks() -> List[Dict[str, str]]:
    """本地 A 股全市场名录（code/name），进程级缓存；取不到时返回空表。"""
    global _UNIVERSE_DICT_CACHE
    if not _UNIVERSE_DICT_ENABLED:
        return []
    if _UNIVERSE_DICT_CACHE is not None:
        return _UNIVERSE_DICT_CACHE
    with _UNIVERSE_DICT_LOCK:
        if _UNIVERSE_DICT_CACHE is not None:
            return _UNIVERSE_DICT_CACHE
        items: List[Dict[str, str]] = []
        try:
            from src.data.stock_index_loader import get_stock_name_index_map

            seen = set()
            for key, name in (get_stock_name_index_map() or {}).items():
                # 索引里同一标的会有裸代码与带后缀代码等多个键，按裸代码去重
                code = str(key or "").split(".")[0].strip()
                label = str(name or "").strip()
                if len(code) != 6 or not code.isdigit():
                    continue
                if len(label) < 2 or code in seen:
                    continue
                seen.add(code)
                items.append({"code": code, "name": label})
        except Exception as exc:  # noqa: BLE001 - 名录不可用时退化为仅代码匹配
            logger.debug("[NewsStockLink] 加载全市场名录失败: %s", exc)
        _UNIVERSE_DICT_CACHE = items
        return items

# 影响范围权重
SCOPE_WEIGHT = {"stock": 1.0, "sector": 0.7, "market": 0.5}
# 半衰期（小时）
DECAY_HALF_LIFE_HOURS = 24.0
# 单条事件最大影响（避免单条新闻过度支配）
MAX_EVENT_IMPACT = 100.0


@dataclass
class NewsEvent:
    """标准化统一资讯事件 schema（各数据源适配到此结构）。"""

    id: str = ""
    title: str = ""
    content: str = ""
    summary: str = ""
    url: str = ""
    source: str = ""
    source_priority: int = 2
    publish_time: Optional[datetime] = None
    collect_time: Optional[datetime] = None
    sentiment: str = "neutral"  # positive / negative / neutral
    sentiment_score: float = 0.0  # -1.0 ~ 1.0
    impact_scope: str = "market"  # stock / sector / market
    ts_codes: List[str] = field(default_factory=list)
    related_sectors: List[str] = field(default_factory=list)
    tags: List[str] = field(default_factory=list)
    factors: List[Dict[str, str]] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(filter(None, [self.title, self.summary, self.content]))


def _safe_dt(value: Any) -> Optional[datetime]:
    """容错解析时间字段（兼容 str / datetime / None）。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    if isinstance(value, str):
        for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
    return None


class NewsStockLinkEngine:
    """资讯-个股关联引擎：标准化、因素提取、情感、影响权重、融合。"""

    # ------------------------------------------------------------------
    # 数据源适配（标准化数据接口）
    # ------------------------------------------------------------------
    async def _load_mongo_news(self, lookback_hours: int, limit: int) -> List[NewsEvent]:
        """主源：MongoDB news 集合（多源采集管线产出，含情绪/关联代码等字段）。"""
        try:
            from src.agent_core.managers import mongo_manager

            since = datetime.utcnow() - timedelta(hours=lookback_hours)
            docs = await mongo_manager.find_many(
                "news",
                filter={"$or": [{"publish_time": {"$gte": since}}, {"collect_time": {"$gte": since}}]},
                sort=[("collect_time", -1)],
                limit=limit,
            )
            return [self.normalize_mongo_doc(doc) for doc in docs]
        except Exception as exc:  # noqa: BLE001 - MongoDB 不可用时降级
            logger.warning("[NewsStockLink] MongoDB news 读取失败，降级到热点资讯: %s", exc)
            return []

    @staticmethod
    def normalize_mongo_doc(doc: Dict[str, Any]) -> NewsEvent:
        """将 Mongo 文档标准化为 NewsEvent（统一 schema 适配器）。"""
        scope_raw = str(doc.get("impact_scope") or "market").lower()
        scope = scope_raw if scope_raw in SCOPE_WEIGHT else "market"
        sentiment = str(doc.get("sentiment") or "neutral").lower()
        if sentiment not in ("positive", "negative", "neutral"):
            sentiment = "neutral"
        try:
            score = float(doc.get("sentiment_score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        score = max(-1.0, min(1.0, score))
        try:
            priority = int(doc.get("source_priority") or 2)
        except (TypeError, ValueError):
            priority = 2
        ts_codes = []
        seen_codes = set()
        for c in doc.get("ts_codes") or []:
            code = str(c).strip()
            m = _PREFIXED_CODE_RE.match(code)
            if m:
                code = m.group(1)
            if _CODE_RE.fullmatch(code) and code not in seen_codes:
                seen_codes.add(code)
                ts_codes.append(code)
        return NewsEvent(
            id=str(doc.get("id") or doc.get("_id") or ""),
            title=str(doc.get("title") or ""),
            content=str(doc.get("content") or ""),
            summary=str(doc.get("summary") or ""),
            url=str(doc.get("url") or ""),
            source=str(doc.get("source") or ""),
            source_priority=priority,
            publish_time=_safe_dt(doc.get("publish_time")),
            collect_time=_safe_dt(doc.get("collect_time")),
            sentiment=sentiment,
            sentiment_score=score,
            impact_scope=scope,
            ts_codes=ts_codes,
            related_sectors=[str(s) for s in (doc.get("related_sectors") or [])],
            tags=[str(t) for t in (doc.get("tags") or [])],
        )

    async def _load_hot_news(self) -> List[NewsEvent]:
        """兜底源：热点资讯实时抓取（各源 fetch_all_news）。"""
        try:
            from src.services.hot_news_collector import fetch_all_news

            grouped = await fetch_all_news()
            events: List[NewsEvent] = []
            now = datetime.now(timezone.utc)
            for source, items in grouped.items():
                for item in items or []:
                    title = str(item.get("title") or "")
                    url = str(item.get("url") or "")
                    if not title:
                        continue
                    events.append(NewsEvent(
                        title=title,
                        summary=str(item.get("summary") or item.get("snippet") or ""),
                        url=url,
                        source=str(item.get("source") or item.get("source_name") or source),
                        collect_time=now,
                        impact_scope="market",
                    ))
            return events
        except Exception as exc:  # noqa: BLE001
            logger.warning("[NewsStockLink] 热点资讯抓取失败: %s", exc)
            return []

    async def load_events(self, lookback_hours: int = 24, limit: int = 500) -> List[NewsEvent]:
        """标准化数据入口：主源 Mongo + 兜底热点资讯，并补全关联代码与因素。"""
        events = await self._load_mongo_news(lookback_hours, limit)
        if not events:
            events = await self._load_hot_news()
        dictionary = self._load_link_dictionary()
        by_first = self._index_names_by_first_char(dictionary)
        for ev in events:
            if not ev.factors:
                ev.factors = self.extract_factors(ev.text)
            if ev.sentiment == "neutral" and ev.sentiment_score == 0:
                label, score = self.rule_sentiment(ev.text)
                ev.sentiment = label
                ev.sentiment_score = score
            if not ev.ts_codes:
                # 首字预筛后再做名称匹配：避免每条资讯都全量扫描数千个名称
                ev.ts_codes = self.match_stock_codes(
                    ev.text, self._name_candidates(ev.text, by_first)
                )
        return events

    @staticmethod
    def _load_tracked_stocks() -> List[Dict[str, str]]:
        """读取用户关注的个股（个股栏数据源），用于名称级关联。"""
        try:
            from src.storage import DatabaseManager

            db = DatabaseManager.get_instance()
            with db.get_session() as session:
                from sqlalchemy import select

                from src.storage import TrackedPrediction

                rows = session.execute(
                    select(TrackedPrediction).order_by(TrackedPrediction.created_at.desc()).limit(200)
                ).scalars().all()
                seen = set()
                result = []
                for r in rows:
                    code = getattr(r, "code", "") or ""
                    name = getattr(r, "name", "") or ""
                    if code and code not in seen and name:
                        seen.add(code)
                        result.append({"code": code, "name": name})
                return result
        except Exception as exc:  # noqa: BLE001
            logger.debug("[NewsStockLink] 读取个股栏失败: %s", exc)
            return []

    @classmethod
    def _load_link_dictionary(cls) -> List[Dict[str, str]]:
        """名称级关联词典 = 本地全市场名录 ∪ 用户个股栏（个股栏优先）。

        个股栏只有用户「打勾收藏」才有数据（实测长期为空），因此必须并入全市场名录，
        否则 news→个股 的名称级关联永远命中不到任何标的。
        """
        merged: Dict[str, str] = {}
        for stock in _load_universe_stocks():
            code = str(stock.get("code") or "").strip()
            name = str(stock.get("name") or "").strip()
            if code and name:
                merged.setdefault(code, name)
        for stock in cls._load_tracked_stocks():
            code = str(stock.get("code") or "").strip()
            name = str(stock.get("name") or "").strip()
            if code and name:
                merged[code] = name
        return [{"code": code, "name": name} for code, name in merged.items()]

    @staticmethod
    def _index_names_by_first_char(
        dictionary: List[Dict[str, str]],
    ) -> Dict[str, List[Dict[str, str]]]:
        """按名称首字建桶，用于预筛候选（避免 O(文本 × 全部名称) 扫描）。"""
        by_first: Dict[str, List[Dict[str, str]]] = {}
        for stock in dictionary:
            name = str(stock.get("name") or "")
            if len(name) >= 2:
                by_first.setdefault(name[0], []).append(stock)
        return by_first

    @staticmethod
    def _name_candidates(
        text: str,
        by_first: Dict[str, List[Dict[str, str]]],
    ) -> List[Dict[str, str]]:
        """取出正文中「首字出现过」的名称候选；实测 3.8x 加速且命中数不变。"""
        if not by_first or not text:
            return []
        candidates: List[Dict[str, str]] = []
        for ch in set(text):
            bucket = by_first.get(ch)
            if bucket:
                candidates.extend(bucket)
        return candidates

    # ------------------------------------------------------------------
    # NLP 规则处理（可解释、无外部依赖）
    # ------------------------------------------------------------------
    @staticmethod
    def extract_factors(text: str) -> List[Dict[str, str]]:
        """提取关键影响因素：宏观指标 / 政策变动 / 行业动态。"""
        if not text:
            return []
        found: List[Dict[str, str]] = []
        seen = set()
        for category, (label, keywords) in FACTOR_CATEGORIES.items():
            for kw in keywords:
                if kw in text and kw not in seen:
                    seen.add(kw)
                    found.append({"category": category, "category_label": label, "keyword": kw})
        return found[:12]

    @staticmethod
    def rule_sentiment(text: str) -> Tuple[str, float]:
        """词典情感打分（无 LLM）：利好词 +1 / 利空词 -1，归一化到 -1~1。"""
        if not text:
            return "neutral", 0.0
        positive = sum(1 for w in POSITIVE_WORDS if w in text)
        negative = sum(1 for w in NEGATIVE_WORDS if w in text)
        total = positive + negative
        if total == 0:
            return "neutral", 0.0
        score = (positive - negative) / total
        label = "positive" if score > 0.2 else "negative" if score < -0.2 else "neutral"
        return label, round(score, 3)

    @staticmethod
    def match_stock_codes(text: str, tracked: Optional[List[Dict[str, str]]] = None) -> List[str]:
        """关联股票代码：正则识别 6 位代码 + 个股栏股票名称命中。"""
        codes: List[str] = []
        seen = set()
        for m in _PREFIXED_CODE_RE.finditer(text):
            code = m.group(1)
            if code not in seen:
                seen.add(code)
                codes.append(code)
        for m in _CODE_RE.finditer(text):
            code = m.group(1)
            if code not in seen:
                seen.add(code)
                codes.append(code)
        for stock in tracked or []:
            name = stock.get("name", "")
            code = stock.get("code", "")
            if name and len(name) >= 2 and name in text and code not in seen:
                seen.add(code)
                codes.append(code)
        return codes

    # ------------------------------------------------------------------
    # 影响权重量化（可解释公式）
    # ------------------------------------------------------------------
    @staticmethod
    def event_impact(ev: NewsEvent, now: Optional[datetime] = None) -> float:
        """单条资讯对关联个股的影响权重：情感 × 来源 × 时效衰减 × 范围。"""
        now = now or datetime.now(timezone.utc)
        base = ev.sentiment_score if ev.sentiment_score else 0.0
        if base == 0 and ev.sentiment == "positive":
            base = 0.5
        elif base == 0 and ev.sentiment == "negative":
            base = -0.5

        source_weight = min(1.0, 0.5 + 0.1 * max(1, ev.source_priority))
        ts = ev.publish_time or ev.collect_time or now
        hours_ago = max(0.0, (now - ts).total_seconds() / 3600.0)
        decay = 0.5 ** (hours_ago / DECAY_HALF_LIFE_HOURS)
        scope_weight = SCOPE_WEIGHT.get(ev.impact_scope, 0.6)
        impact = base * source_weight * decay * scope_weight * 100.0
        return max(-MAX_EVENT_IMPACT, min(MAX_EVENT_IMPACT, round(impact, 2)))

    # ------------------------------------------------------------------
    # 聚合与融合
    # ------------------------------------------------------------------
    @staticmethod
    def aggregate_stock_links(
        events: List[NewsEvent],
        lookback_hours: int = 24,
        min_abs_impact: float = 5.0,
        min_mentions: int = 2,
    ) -> List[Dict[str, Any]]:
        """按股票聚合关联资讯与影响权重，返回按 |影响| 排序的列表。

        ``min_abs_impact``：影响权重绝对值下限。
        ``min_mentions``：同一标的被 >= 该条数资讯提及也纳入（热度兜底，默认 2，
            与原行为一致）。**传 0 表示关闭该旁路**，此时 ``min_abs_impact`` 是唯一的
            入选条件 —— 调用方若希望「参数名即口径」应显式传 0。
        """
        now = datetime.now(timezone.utc)
        aggregated: Dict[str, Dict[str, Any]] = {}
        for ev in events:
            for code in ev.ts_codes:
                bucket = aggregated.setdefault(code, {
                    "code": code,
                    "impact": 0.0,
                    "news_count": 0,
                    "positive_count": 0,
                    "negative_count": 0,
                    "neutral_count": 0,
                    "top_news": [],
                    "factors": [],
                })
                impact = NewsStockLinkEngine.event_impact(ev, now)
                bucket["impact"] += impact
                bucket["news_count"] += 1
                if ev.sentiment == "positive":
                    bucket["positive_count"] += 1
                elif ev.sentiment == "negative":
                    bucket["negative_count"] += 1
                else:
                    bucket["neutral_count"] += 1
                if len(bucket["top_news"]) < 5:
                    bucket["top_news"].append({
                        "title": ev.title[:80],
                        "source": ev.source,
                        "url": ev.url,
                        "sentiment": ev.sentiment,
                        "factors": ev.factors[:5],
                    })
                for f in ev.factors:
                    if len(bucket["factors"]) < 8 and f not in bucket["factors"]:
                        bucket["factors"].append(f)
        result = []
        for bucket in aggregated.values():
            bucket["impact"] = max(-100.0, min(100.0, round(bucket["impact"], 2)))
            if abs(bucket["impact"]) >= min_abs_impact or (
                min_mentions > 0 and bucket["news_count"] >= min_mentions
            ):
                result.append(bucket)
        result.sort(key=lambda b: abs(b["impact"]), reverse=True)
        return result

    @staticmethod
    def build_fused_signal(
        code: str,
        stock_impact: float,
        global_posture: Optional[str],
        global_score: Optional[float],
    ) -> Dict[str, Any]:
        """统一数据融合模型：资讯面(70%) + 外围姿态面(30%)。"""
        news_norm = max(-1.0, min(1.0, stock_impact / 100.0))
        if global_score is not None:
            global_norm = max(-1.0, min(1.0, global_score / 2.5))
        elif global_posture == "risk_on":
            global_norm = 0.6
        elif global_posture == "risk_off":
            global_norm = -0.6
        else:
            global_norm = 0.0
        fused = round(0.7 * news_norm * 100 + 0.3 * global_norm * 100, 2)

        news_text = ("资讯面偏多" if news_norm > 0.15 else
                     "资讯面偏空" if news_norm < -0.15 else "资讯面中性")
        posture_text = ({
            "risk_on": "外围姿态偏多（开盘前全球评分正面）",
            "risk_off": "外围姿态偏空（开盘前全球评分负面）",
            "neutral": "外围姿态中性",
        }).get(global_posture or "neutral", "外围姿态未知")
        if abs(fused) < 10:
            stance = "观望"
        elif fused >= 10:
            stance = "偏多关注"
        else:
            stance = "偏空警惕"
        return {
            "code": code,
            "news_impact": round(stock_impact, 2),
            "global_posture": global_posture or "unknown",
            "global_score": global_score,
            "fused_score": fused,
            "stance": stance,
            "explanation": (
                f"融合评估：{news_text}（权重 70%）+ {posture_text}（权重 30%），"
                f"综合信号 {fused:+.1f}，建议{stance}。"
            ),
        }

    @staticmethod
    def load_global_posture() -> Tuple[Optional[str], Optional[float]]:
        """读取最新开盘前研判的全球姿态与评分（跨模块数据共享）。"""
        try:
            from src.services.pre_market_service import PreMarketAnalysisService

            latest = PreMarketAnalysisService().get_latest(limit=1)
            if latest:
                return latest[0].get("risk_posture"), latest[0].get("global_score")
        except Exception as exc:  # noqa: BLE001
            logger.debug("[NewsStockLink] 读取开盘前研判失败: %s", exc)
        return None, None

    # ------------------------------------------------------------------
    # 对外查询接口
    # ------------------------------------------------------------------
    async def get_stock_links(
        self,
        lookback_hours: int = 24,
        min_abs_impact: float = 5.0,
        limit: int = 20,
        min_mentions: int = 2,
    ) -> Dict[str, Any]:
        """高影响个股聚合列表（全球资讯 → 个股关联）。

        ``min_mentions`` 透传给 :meth:`aggregate_stock_links`；传 0 时严格按
        ``min_abs_impact`` 过滤（市场复盘候选池用该口径，避免 0 信号标的占位）。
        """
        events = await self.load_events(lookback_hours=lookback_hours)
        stocks = self.aggregate_stock_links(
            events, lookback_hours, min_abs_impact, min_mentions=min_mentions
        )[:limit]
        posture, score = self.load_global_posture()
        names = {s["code"]: s["name"] for s in self._load_tracked_stocks()}
        for stock in stocks:
            stock["name"] = names.get(stock["code"], "") or get_index_stock_name(stock["code"]) or ""
            fused = self.build_fused_signal(stock["code"], stock["impact"], posture, score)
            stock["fused_score"] = fused["fused_score"]
            stock["stance"] = fused["stance"]
            stock["explanation"] = fused["explanation"]
        return {
            "stocks": stocks,
            "meta": {
                "source": "mongo:news + hot_news fallback",
                "lookback_hours": lookback_hours,
                "event_count": len(events),
                "global_posture": posture,
                "global_score": score,
                "collected_at": datetime.now(timezone.utc).isoformat(),
            },
        }

    async def get_stock_signal(self, code: str, lookback_hours: int = 48) -> Dict[str, Any]:
        """单只股票的资讯关联信号与融合评估。"""
        events = await self.load_events(lookback_hours=lookback_hours)
        related = [ev for ev in events if code in ev.ts_codes]
        impact = sum(self.event_impact(ev) for ev in related)
        impact = max(-100.0, min(100.0, round(impact, 2)))
        posture, score = self.load_global_posture()
        fused = self.build_fused_signal(code, impact, posture, score)
        return {
            "code": code,
            "name": get_index_stock_name(code) or "",
            "news_count": len(related),
            "news_impact": impact,
            **fused,
            "news": [
                {
                    "title": ev.title[:120],
                    "source": ev.source,
                    "url": ev.url,
                    "sentiment": ev.sentiment,
                    "sentiment_score": ev.sentiment_score,
                    "factors": ev.factors[:8],
                    "publish_time": (ev.publish_time or ev.collect_time or datetime.now(timezone.utc)).isoformat(),
                }
                for ev in related[:10]
            ],
        }

    async def get_stock_signals(
        self,
        codes: List[str],
        lookback_hours: int = 48,
    ) -> Dict[str, Dict[str, Any]]:
        """批量查询多只股票的资讯关联信号（资讯只采集一次，避免逐股重复抓取）。"""
        events = await self.load_events(lookback_hours=lookback_hours)
        buckets = {
            b["code"]: b
            for b in self.aggregate_stock_links(events, lookback_hours, min_abs_impact=0)
        }
        posture, score = self.load_global_posture()
        result: Dict[str, Dict[str, Any]] = {}
        for code in codes:
            bucket = buckets.get(code)
            impact = round(bucket["impact"], 2) if bucket else 0.0
            news_count = bucket["news_count"] if bucket else 0
            fused = self.build_fused_signal(code, impact, posture, score)
            result[code] = {
                "news_count": news_count,
                "news_impact": impact,
                "top_news": (bucket.get("top_news") or [])[:3] if bucket else [],
                "factors": bucket.get("factors") or [] if bucket else [],
                **fused,
            }
        return result
