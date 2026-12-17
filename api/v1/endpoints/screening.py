import asyncio
import json
import logging
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import pandas as pd
from bson import ObjectId
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from api.v1.schemas.screening import (
    ScreeningExecutionRequest,
    ScreeningPromptCreate,
    ScreeningPromptResponse,
    ScreeningPromptUpdate,
)
from src.agent_core.managers.mongo_manager import get_mongo_manager

# 后台任务强引用集：asyncio 只持弱引用，不持会被 GC；done 时释放
_BG_TASKS: set = set()


class CustomScreenRequest(BaseModel):
    query: str = None


router = APIRouter()
logger = logging.getLogger(__name__)


def _extract_screening_final_stocks(task: Dict[str, Any]) -> List[Any]:
    """从筛选任务文档提取最终股票列表。

    兼容两种存储格式：
    - 新格式：`final_stocks` 为数组、`result` 为字符串摘要；
    - 旧格式：`result` 直接存放股票数组（历史任务）。
    优先取 `final_stocks`，避免把新任务的字符串摘要误判为股票列表。
    """
    final_stocks = task.get("final_stocks")
    if not isinstance(final_stocks, list):
        final_stocks = task.get("result")
    return final_stocks if isinstance(final_stocks, list) else []

def _screening_task_age_days(created_at: Any, now_utc: Optional[datetime] = None) -> Optional[float]:
    """返回任务创建至今的天数（UTC 口径，与北京时区差异抵消）。

    无法解析创建时间时返回 None（由调用方决定兜底行为）。
    """
    if created_at is None:
        return None
    now_utc = now_utc or datetime.utcnow()
    try:
        if isinstance(created_at, datetime):
            created_dt = created_at
        else:
            parsed = pd.to_datetime(created_at)
            if pd.isna(parsed):
                return None
            created_dt = parsed.to_pydatetime()
        if created_dt.tzinfo is not None:
            created_dt = created_dt.replace(tzinfo=None)
        return max((now_utc - created_dt).total_seconds() / 86400.0, 0.0)
    except Exception as exc:  # 审计 H3：解析降级留痕  # noqa: BLE001
        logger.debug("created_at 解析失败（按 None 处理）: %s", exc)
        return None


# 评估需要足够的未来交易日数据：任务创建未满该天数时直接拒绝，避免
# 用 1~2 根未来 K 线伪造 3D/5D 收益，也避免反复拉取行情空跑。
MIN_EVALUATION_AGE_DAYS = 3


PRESET_PROMPTS = [
    {
        "name": "策略方向总纲（第一规则层）",
        "category": "strategy",
        "content": "核心定位：本提示词是整个选股流水线的第一步规则层，负责锁定本次筛选的唯一主方向，并输出可量化、可验证的执行规则。后续所有维度筛选（基本面/资金/筹码/情绪/技术）必须在本规则框架内执行，不得擅自偏离方向定义，不得放宽风控红线。\n【第一步：方向锁定】\n- 若用户已在执行请求的自定义条件中明确指定方向（如「妖股」「稳步上涨」「T+0」「自定义：xxx」），严格按指定方向执行；\n- 若未指定，依据数据底座中的【市场条件】自动匹配方向：\n  A. 妖股方向：市场情绪火热（涨停家数≥50、连板晋级率≥40%、最高板≥4板）或题材主线明确时启用；\n  B. 稳步上涨方向：市场震荡上行、涨跌家数均衡或结构性行情时启用；\n  C. T+0方向：大盘指数窄幅震荡但个股分化剧烈、成交量能充沛时启用；\n  D. 自定义方向：用户显式给出自定义条件时启用。\n- 输出时必须先声明「本次锁定方向：A/B/C/D + 一句选择依据」，再给出标的。\n【第二步：方向量化标准（逐项核对，缺数据则标注 N/A 并降权，严禁臆造数据）】\nA. 妖股筛选方向：\n- 涨停概率评估标准：① 连板高度（当前连板数≥2 加分，≥4 极强）；② 首板时间（10:30 前涨停优先）；③ 封单强度（封单金额/流通市值 ≥ 1% 且封单/成交额 ≥ 2 倍）；④ 炸板率（近3日炸板次数 ≤ 1）；⑤ 历史涨停基因（近60日涨停 ≥ 3 次）；⑥ 题材卡位（板块内身位排名前2）。\n- 市场情绪指标：当日涨停家数、炸板率（≥35% 时降仓）、连板晋级率、最高板高度、昨日涨停股今日平均溢价率（≥2% 视为情绪健康）。\n- 技术参数：量比 ≥ 1.5、换手率 5%~25%、开盘强弱（高开幅度 0~7% 最佳）。\n- 风险控制：只做龙头/卡位股，拒绝补涨跟风；明确止损位（跌破分时均价或当日 -5%）；单标的上限仓位 ≤ 10%。\n- 输出附加字段：涨停概率（0-100）、晋级潜力评级、关键盘口价位。\nB. 稳步上涨筛选方向：\n- 目标定义：未来 N 个交易日上涨 N 个百分点（N 默认 5 日 / +5%，用户可自定义；输出时标注 N 值）。\n- 「稳步」波动范围参数：① 单日涨跌幅上限 ≤ 6%（剔除暴涨暴跌）；② 区间最大回撤 ≤ 3%；③ 收盘价必须始终站上 MA5；④ 单日跌幅 ≥ -2% 的天数累计 ≤ 1。\n- 技术指标：MA5/MA10/MA20 多头排列且 MA5 上行角度 ≥ 15°；量价配合（上涨放量、缩量回调）；MACD 金叉或 DIF 在零轴上方；RSI 位于 45~70 健康区。\n- 风险控制：跌破 MA10 或回撤超 3% 即剔除；剔除高位放巨量滞涨（量比 > 3 且涨幅 < 1%）标的；单标的上限仓位 ≤ 20%。\n- 输出附加字段：目标收益（%）、预计持有天数、回撤止损价。\nC. 日内交易(T+0)筛选方向：\n- 日内波动幅度：当日振幅 ≥ 3%（理想 ≥ 5%），且有清晰的分时高低点结构。\n- 流动性：近20日日均成交额 ≥ 5 亿元；量比 ≥ 1.2；换手率 2%~20%。\n- 交易活跃度：分时量能连续（无长时间无量横盘）、VWAP 偏离度（价格偏离均价 ±1.5% 内为可做区间）、盘口价差与挂单厚度。\n- 技术参数：日内支撑/压力位明确（分时前高前低、VWAP、整数关口）；趋势方向（上升回踩做正T / 下降反抽做反T / 震荡区间高抛低吸）。\n- 风险控制：无明确信号严禁做T；正T 止损为跌破低吸价 -0.8%，反T 止损为突破高抛价 +0.8%；日内单标的累计交易金额设上限。\n- 输出附加字段：做T方向（正T/反T/观望）、低吸价、高抛价、止损价、日内振幅预期。\nD. 自定义筛选方向：\n- 用户自定义条件原样作为硬约束执行（如行业、市值、题材、财务指标等），不得擅自放宽；\n- 缺失的方向参数引用 A/B/C 中对应默认值兜底；\n- 输出附加字段：自定义条件满足度说明。\n【第三步：风险控制要素（所有方向通用红线，一票否决）】\n1. 剔除 ST/*ST/退市整理/立案调查标的；\n2. 剔除近半年大股东减持比例 > 2% 或未来3个月大额解禁（> 总股本5%）标的；\n3. 剔除质押率 > 60% 或商誉/净资产 > 20% 标的；\n4. 结合大盘天气防御系数调整：恶劣天气（雨天/暴风雨）降档执行，所有方向仓位上限减半、目标收益下调 30%；\n5. 严禁推荐无数据支撑的标的，理由必须引用数据底座中的真实数据。\n【第四步：结果呈现格式（严格 JSON 数组，可量化可验证）】\n- 每只标的必须包含：code、name、score（0-100）、stars（1-5）、reason（≤80字，必须写明满足所选方向的具体量化指标）、short_term、mid_term、long_term、risk、advice，以及所选方向的附加字段（见第二步各方向定义）；\n- 按 score 降序，输出 3-10 只；\n- 最后附一行纯文本说明：方向锁定结论 + 市场条件匹配依据。",
        "is_active": True,
        "is_system": True,
        "sort_order": 0
    },
    {
        "name": "进阶四维量化初筛",
        "category": "quantitative",
        "content": "核心定位：全A股批量海选，通过多因子量化模型严格过滤垃圾股与泡沫股，锁定基础优质标的池。\n【筛选标准与风险控制】：\n1. 估值因子：动态市盈率(PE-TTM)通常在 8~45 之间（或位于行业近三年中枢的均值以下一标准差内）。但对于强周期性行业（如券商、有色、猪肉等资源股），盈利谷底导致PE偏高时允许放宽至80倍以内，重点改用市净率(PB)或行业历史百分位核验；对于高研发科创成长股，市盈率可适当放宽，但须配合 PEG < 1.5 进行约束。市净率(PB)须介于 1.2~6.5 之间，剔除极度高估泡沫及破净且无盈利改善预期的标的。\n2. 价值因子：最近报告期净资产收益率(ROE) ≥ 10%（连续3年），销售毛利率 ≥ 20%，优先保留股息率 ≥ 2.5% 的标的，确保盈利能力稳健。\n3. 成长因子：最近季度营业收入及扣非净利润同比增速均需 ≥ 15%，且环比不出现大幅下滑（> -10%），确保企业处于实质性扩张期。\n4. 流动性因子：近20日均成交额须 ≥ 1亿元，换手率 ≥ 1.5%，剔除流动性枯竭、机构无法进出的死水股。\n5. 一票否决（风控参数）：强制剔除带 ST/*ST/退市标识、近一年内有财务造假违规记录、近半年大股东累计减持比例 > 2%、财报被出具非标意见的标的。\n【输出要求】：严格按上述指标评判，输出初筛合格个股名单，并针对每只个股简要列出符合的四维因子核心数据与入选依据。",
        "is_active": True,
        "is_system": True,
        "sort_order": 1
    },
    {
        "name": "杜邦深度基本面核验",
        "category": "financial",
        "content": "核心定位：对初筛标的池进行杜邦分析体系拆解，穿透盈利质量与资产结构本质，防止财务粉饰。\n【核验维度与排雷标准】：\n1. 盈利质量拆解：核验近 3 年净利率与毛利率变化。要求销售毛利率持平或逐年递增。关键指标：净利润现金含量（经营现金流净额/净利润）必须 ≥ 85%，坚决剔除纸上富贵、应收账款虚增利润的标的。\n2. 资产周转与效率：检视总资产周转率及存货周转率趋势，排除存货周转天数连续两季度大幅增加（>20%）、账款回收周期严重拉长的恶化企业。\n3. 权益乘数与杠杆安全：资产负债率合理控制。重点考核“有息负债率”，若无息负债（如应付账款、预收款）占比较高，显示对上下游议价权强，整体资产负债率可放宽至 ≤ 70%；若有息负债占比大，则严格限制在 ≤ 55%。流动比率通常要求 > 1.5，但对于经营性现金流极强且应付款占比高的轻资产消费/零售龙头，流动比率可放宽至 > 1.0，速动比率 > 0.8，确保无债务危机即可。\n【综合质地评级】：结合财务稳健性，划分为【S级(卓越)、A级(良好)、B级(一般)、C级(风险)】。\n【输出要求】：输出每只标的的杜邦三因子拆解结论、现金流健康度评级及潜在财务粉饰风险预警，坚决剔除C级标的，仅保留A级及以上，并给出留存理由。",
        "is_active": True,
        "is_system": True,
        "sort_order": 2
    },
    {
        "name": "全周期资金筹码研判",
        "category": "funds",
        "content": "核心定位：从资金面与微观筹码结构入手，验证优质基本面个股的短期上涨动能与阻力。\n【研判维度与量化指标】：\n1. 资金流向验证：近 5 个交易日内，主力资金净流入天数需 ≥ 3天，或北向资金/机构席位呈现连续净买入状态，剔除主力持续派发标的。\n2. 量价配合度：股价处于上升通道或底部突破阶段时，要求上涨放量（当日量比 > 1.5），下跌缩量；换手率保持在 3%~15% 的活跃区间，拒绝无量空涨。\n3. 筹码分布结构：当前股价须位于筹码密集峰之上（获利盘比例 > 70%），且呈“单峰密集”状态，上方无重度套牢盘压舱，下方支撑筹码未松动。\n4. 相对强度指标（RPS）：个股近 20 日与 60 日相对大盘的超额收益（RPS）均需位于全市场前 20%（RPS > 80），具备显著的板块领涨效应。\n【输出要求】：结合量价与筹码数据，给出单股资金健康度评分（1-10分），判定当前所处“吸筹/洗盘/拉升/出货”阶段，并剔除资金面恶化或套牢盘沉重的标的。",
        "is_active": True,
        "is_system": True,
        "sort_order": 3
    },
    {
        "name": "行业壁垒政策成长预判",
        "category": "sentiment",
        "content": "核心定位：自上而下判断赛道成长天花板与个股竞争格局，挖掘政策红利与事件催化。\n【预判维度与评估标准】：\n1. 行业景气度与生命周期：判定行业所处阶段（导入、成长、成熟、衰退），优先选择处于“成长期”且行业年复合增速（CAGR）预期 ≥ 20% 的高景气赛道。\n2. 个股竞争壁垒（护城河）：分析市占率排位、核心技术专利、特许经营权或品牌溢价。要求标的在细分领域排名前三（龙头或细分隐形冠军），或具备无可替代的稀缺性，毛利率高于行业平均值。\n3. 政策与宏观共振：梳理近半年内国家及部委出台的支持性政策，评估政策落地对企业营收的实质性拉动系数与兑现周期。\n4. 事件催化剂预判：列出未来 1-3 个月内可能落地的催化事件（如新产品发布、财报预增、大额订单落地、产能释放）。\n【输出要求】：给出赛道景气度评级、个股护城河深度分析，以及短期与中长期核心逻辑摘要，剔除夕阳行业或处于惨烈价格战的标的。",
        "is_active": True,
        "is_system": True,
        "sort_order": 4
    },
    {
        "name": "多维风险排雷+综合打分排序",
        "category": "technical",
        "content": "核心定位：整合前四轮维度进行极限施压排雷，建立加权量化打分模型，输出终极排序。\n【风控排雷机制（触雷即剔除）】：\n- 减持解禁：未来3个月内有超总股本 5% 的大非解禁；\n- 监管风险：近一年有立案调查、监管函；\n- 资产风险：巨额商誉减值隐患（商誉/净资产 > 20%）；\n- 质押风险：大股东高比例质押（质押率 > 60%）。\n【筛选逻辑权重分配（总分100分）】：\n- 财务质地（35%）：ROE、现金流、营收/利润增速稳健度；\n- 资金筹码（25%）：主力资金动向、量价健康度、筹码突破形态；\n- 赛道壁垒（20%）：行业景气度、政策支持度、龙头地位；\n- 估值性价比（20%）：PEG < 1.2，或当前估值对比历史分位处于极度低估区域。\n【输出要求】：\n输出一张清晰的量化打分排行榜，按照综合得分从高到低排序。必须包含：综合总分、四项单项得分、核心优势及主要扣分项/瑕疵。明确分级：≥85分为【核心优选】，75-84分为【重点备选】，<75分直接淘汰。",
        "is_active": True,
        "is_system": True,
        "sort_order": 5
    },
    {
        "name": "短期行情优选",
        "category": "strategy",
        "content": "核心定位：聚焦未来 3-5 个交易日的实战交易窗口，从高分标的池中锁定最佳击球点。\n【交易信号与策略逻辑】：\n1. 趋势过滤系统：均线系统（MA5, MA10, MA20）必须呈现多头排列，且股价站稳均线之上；若大盘较弱，则要求个股抗跌且守住 MA20 生命线。\n2. 突破确认信号：近期有标志性放量大阳线（涨幅 > 5%），且有效突破重要阻力位、平台箱体或长期下降趋势线。\n3. 盈亏比与买点考量：剔除短期内连续大涨（乖离率偏离 MA5 > 10%）的过热标的，寻找缩量回踩强支撑位（如 MA5/MA10 或前期箱体上沿），确保盈亏比预期至少在 3:1 以上。\n4. 落地交易计划：必须明确指出“最佳介入区间”、“第一目标位”、“强制止损位”（例如跌破 MA10 或跌破近期大阳线底端）。\n【输出要求】：剔除所有趋势破位或高位滞涨个股，仅输出短期具备爆发潜力且买点清晰的个股名单。为每只股票提供极简的《实战交易执行卡》（含入场区间、目标价、止损价及核心催化逻辑）。",
        "is_active": True,
        "is_system": True,
        "sort_order": 6
    },
    {
        "name": "游资爆涨猛股与主升浪挖掘",
        "category": "momentum",
        "content": "核心定位：专门针对强主升浪、高辨识度的妖股与爆涨猛股进行挖掘。如果大盘情绪较好，这是博取超额收益的核心武器。\n【游资与连板生态维度】：\n1. 辨识度与绝对领涨：个股必须属于当前市场绝对核心主线，且在板块内具有明显“身位优势”（如板块龙一、龙二）。\n2. 涨停基因与连板动能：近期（近10个交易日内）必须有涨停板出现，或者呈现“小步快跑”的 45 度角强主升浪形态。拒绝股性呆滞的标的。\n3. 量价极端异动：考察换手率（必须活跃，通常 > 8%），以及龙虎榜资金是否出现一线游资/机构协同做多。\n4. 弱市反核与抗跌：如果大盘大跌，该股逆势收红或长下影线，展现极强的资金护盘意愿。\n【输出要求】：\n发掘并列出具备爆涨潜力的“猛股”，必须包含：上车确认信号（如打板、或者水下低吸）、博弈逻辑（炒作题材是什么）、以及极度严格的防守线（破位无条件止损）。",
        "is_active": True,
        "is_system": True,
        "sort_order": 7
    }
]

async def ensure_presets():
    """系统启动时确保预设提示词存在"""
    mongo = get_mongo_manager()
    if not mongo.is_initialized:
        return
    db = mongo.db
    if db is None:
        return

    collection = db.screening_prompts
    now = datetime.utcnow()
    for p in PRESET_PROMPTS:
        # 检查是否已经存在同名系统提示词
        existing = await collection.find_one({"sort_order": p["sort_order"], "is_system": True})
        if not existing:
            new_p = dict(p)
            new_p["created_at"] = now
            new_p["updated_at"] = now
            await collection.insert_one(new_p)
        else:
            # 强制更新名称和内容，以便应用最新的个性化默认词
            update_payload = {
                "name": p["name"],
                "content": p["content"],
                "category": p["category"],
                "updated_at": now
            }
            # 历史遗留预设可能缺少 created_at，补全以避免响应校验失败
            if "created_at" not in existing:
                update_payload["created_at"] = now
            await collection.update_one(
                {"_id": existing["_id"]},
                {"$set": update_payload}
            )

@router.get("/health")
async def screening_health() -> dict:
    """选股路由的轻量连通性探针。

    与 ``GET /prompts`` 的区别：本接口**不写库、不加载预设**，只用 1s 短超时
    做一次 MongoDB 探活。前端路由中枢每 90s 探测一次，3.5s 的前端超时下，
    ``/prompts`` 在 Mongo 不可达时会因 ``ensure_presets`` 的 3s 选主超时被
    误判为「离线 3543ms」；这里把失败收敛为快速 503，由中枢显示「异常」。
    """
    try:
        mongo = get_mongo_manager()
        ok = await asyncio.wait_for(mongo.health_check(), timeout=1.0)
    except Exception as exc:  # noqa: BLE001 - 探测失败本身要给出可读结论
        logger.warning("选股路由探针 MongoDB 探活失败: %s", exc)
        ok = False
    if not ok:
        raise HTTPException(status_code=503, detail="MongoDB 不可达，选股任务暂不可用")
    return {"status": "ok", "db": "ok"}


@router.get("/prompts", response_model=List[ScreeningPromptResponse])
async def list_prompts():
    """获取所有提示词列表"""
    await ensure_presets()
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    prompts = []
    cursor = db.screening_prompts.find().sort("sort_order", 1)
    async for doc in cursor:
        doc["_id"] = str(doc["_id"])
        prompts.append(doc)
    return prompts

@router.post("/prompts", response_model=ScreeningPromptResponse)
async def create_prompt(prompt: ScreeningPromptCreate):
    """创建自定义提示词"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    doc = prompt.model_dump()
    doc["is_system"] = False
    doc["created_at"] = datetime.utcnow()
    doc["updated_at"] = datetime.utcnow()

    # 查找最大的 sort_order，使得新建的提示词默认在最后面
    last_prompt = await db.screening_prompts.find_one(sort=[("sort_order", -1)])
    next_order = (last_prompt.get("sort_order", 0) + 1) if last_prompt else 1
    doc["sort_order"] = next_order

    result = await db.screening_prompts.insert_one(doc)
    doc["_id"] = str(result.inserted_id)
    return doc

@router.put("/prompts/{prompt_id}", response_model=ScreeningPromptResponse)
async def update_prompt(prompt_id: str, prompt: ScreeningPromptUpdate):
    """更新提示词"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    if not ObjectId.is_valid(prompt_id):
        raise HTTPException(status_code=400, detail="Invalid prompt ID")

    existing = await db.screening_prompts.find_one({"_id": ObjectId(prompt_id)})
    if not existing:
        raise HTTPException(status_code=404, detail="Prompt not found")

    if existing.get("is_system") and (prompt.content is not None or prompt.name is not None):
        # 系统提示词可以禁用和排序，但不建议修改内容（或者允许修改，根据需求定）
        # 这里为了灵活，允许用户修改预设的内容，但依然保留 system 标记
        pass

    update_data = {k: v for k, v in prompt.model_dump(exclude_unset=True).items() if v is not None}
    update_data["updated_at"] = datetime.utcnow()

    await db.screening_prompts.update_one(
        {"_id": ObjectId(prompt_id)},
        {"$set": update_data}
    )

    updated = await db.screening_prompts.find_one({"_id": ObjectId(prompt_id)})
    updated["_id"] = str(updated["_id"])
    return updated

@router.delete("/prompts/{prompt_id}")
async def delete_prompt(prompt_id: str):
    """删除自定义提示词"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    if not ObjectId.is_valid(prompt_id):
        raise HTTPException(status_code=400, detail="Invalid prompt ID")

    existing = await db.screening_prompts.find_one({"_id": ObjectId(prompt_id)})
    if not existing:
        raise HTTPException(status_code=404, detail="Prompt not found")

    if existing.get("is_system"):
        raise HTTPException(status_code=403, detail="Cannot delete system preset prompts. You can disable them instead.")

    await db.screening_prompts.delete_one({"_id": ObjectId(prompt_id)})
    return {"status": "success", "message": "Deleted successfully"}

@router.post("/execute")
async def execute_screening(request: ScreeningExecutionRequest):
    """提交筛选流水线任务"""
    if (
        request.price_min is not None
        and request.price_max is not None
        and request.price_min > request.price_max
    ):
        raise HTTPException(status_code=400, detail="price_min 不能大于 price_max")

    # 提交前探测 MongoDB：不可达时立即返回 503 明确引导，
    # 避免“任务已提交”但轮询查询报 Database not connected 的困惑。
    try:
        mongo = get_mongo_manager()
        mongo_ok = await asyncio.wait_for(mongo.health_check(), timeout=3.0)
    except Exception as exc:  # 审计 H3：探活失败补留痕（随后 503 需要根因可查）
        logger.warning("MongoDB 探活失败，返回 503: %s", exc, exc_info=True)
        mongo_ok = False
    if not mongo_ok:
        raise HTTPException(
            status_code=503,
            detail=(
                "数据库服务不可达（MongoDB 未连接）。"
                "筛选任务依赖数据库持久化存储，任务提交后需通过 task_id 查询进度，"
                "请先确认 MongoDB 已启动且网络连通后重试。"
            ),
        )

    from src.services.screening_service import ScreeningService
    service = ScreeningService()
    try:
        # 使用 async 版本：先写 pending 记录再提交后台线程，消除轮询 404 竞态
        task_id = await service.submit_screening_task_async(
            prompt_ids=request.prompt_ids,
            model_type=request.model_type,
            weather=request.weather,
            price_min=request.price_min,
            price_max=request.price_max,
            custom_instructions=request.custom_instructions,
            direction=request.direction,
        )
        return {"status": "accepted", "task_id": task_id, "message": "筛选任务已提交，请通过 task_id 查询进度"}
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 500（审计 H3 第三批）
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/tasks/latest")
async def get_latest_screening_task():
    """查询最新的一条筛选任务（无论状态）"""
    try:
        mongo = get_mongo_manager()
        db = mongo.db
        if db is None:
            raise RuntimeError("screening database is not connected")
        # 历史记录里有一批盘后自动筛选任务没有 created_at（upsert 建文档时未写入），
        # 单键排序会退化成"随机命中"。这里用复合排序：created_at 相同/缺失时按 updated_at
        # 决出真正最新的一条。2026-10-16 修复（首页「选股成果」空白即由此而来）。
        task = await db.screening_tasks.find_one(
            {}, sort=[("created_at", -1), ("updated_at", -1)]
        )
    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.warning("Screening latest task unavailable: %s", exc, exc_info=True)
        return None
    if not task:
        return None

    # serialize _id
    task["_id"] = str(task["_id"])
    return task

@router.get("/tasks")
async def list_screening_tasks(limit: int = 20, status: str = ""):
    """分页查询筛选任务历史（摘要字段，不含 steps 与大段响应文本）"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    limit = max(1, min(limit, 100))
    query: Dict[str, Any] = {}
    if status and status in ("pending", "processing", "paused", "stopped", "completed", "failed"):
        query["status"] = status

    total = await db.screening_tasks.count_documents(query)
    cursor = db.screening_tasks.find(
        query,
        {
            "steps": 0,
            "result": 0,
            "data_context": 0,
            "evaluated_stocks": 0,
        },
    ).sort([("created_at", -1), ("updated_at", -1)]).limit(limit)

    tasks = []
    async for doc in cursor:
        doc["_id"] = str(doc["_id"])
        final_stocks = doc.get("final_stocks")
        doc["final_stock_count"] = len(final_stocks) if isinstance(final_stocks, list) else 0
        doc.pop("final_stocks", None)
        tasks.append(doc)

    return {"tasks": tasks, "total": total}

@router.delete("/tasks/{task_id}")
async def delete_screening_task(task_id: str):
    """删除一条已终止的筛选任务记录（运行中的任务不可删除）"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    task = await db.screening_tasks.find_one({"_id": task_id}, {"status": 1})
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    if task.get("status") in ("pending", "processing", "paused"):
        raise HTTPException(status_code=409, detail="运行中的任务不能删除，请先停止或等待其完成")

    await db.screening_tasks.delete_one({"_id": task_id})
    return {"status": "success", "message": "Task deleted successfully"}

@router.get("/stats")
async def get_screening_stats(limit: int = 1000):
    """选股筛选绩效聚合统计：已评测任务的平均胜率/收益、最佳任务、天气归因、近期 3D 胜率趋势"""
    try:
        mongo = get_mongo_manager()
        db = mongo.db
        if db is None:
            from src.services.screening_service import compute_screening_stats
            return compute_screening_stats([], 0)
    except Exception as exc:  # 审计 H3：统计静默变空必须留痕
        logger.warning("筛选统计聚合失败（返回空统计）: %s", exc, exc_info=True)
        from src.services.screening_service import compute_screening_stats
        return compute_screening_stats([], 0)

    limit = max(1, min(limit, 5000))
    try:
        total_tasks = await db.screening_tasks.count_documents({})
    except Exception as exc:  # 审计 H3：统计静默变空必须留痕
        logger.warning("筛选任务计数失败（返回空统计）: %s", exc, exc_info=True)
        from src.services.screening_service import compute_screening_stats
        return compute_screening_stats([], 0)

    # 仅取已评测任务的轻量投影（评估摘要 + 天气 + 创建时间），避免全量拉取
    pipeline = [
        {"$match": {"evaluation.valid_stocks_count": {"$gt": 0}}},
        {"$project": {
            "created_at": 1,
            "weather": 1,
            "win_rate_1d": "$evaluation.win_rate_1d",
            "win_rate_3d": "$evaluation.win_rate_3d",
            "win_rate_5d": "$evaluation.win_rate_5d",
            "avg_return_1d": "$evaluation.avg_return_1d",
            "avg_return_3d": "$evaluation.avg_return_3d",
            "avg_return_5d": "$evaluation.avg_return_5d",
        }},
        {"$sort": {"created_at": -1, "updated_at": -1}},
        {"$limit": limit},
    ]
    docs = await db.screening_tasks.aggregate(pipeline).to_list(length=None)

    from src.services.screening_service import compute_screening_stats
    return compute_screening_stats(docs, total_tasks)

@router.get("/tasks/{task_id}/evaluate")
async def evaluate_screening_task(task_id: str):
    """评估筛选任务推荐的股票在 1D、3D、5D 后的真实准确性和涨跌幅表现"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    task = await db.screening_tasks.find_one({"_id": task_id})
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    final_stocks = _extract_screening_final_stocks(task)
    if not final_stocks:
        return {"status": "no_data", "message": "该任务没有筛选出任何个股，无法进行绩效评估"}

    # 获取任务创建日期 (北京时间格式 YYYY-MM-DD)
    created_at = task.get("created_at")
    if not created_at:
        return {"status": "no_data", "message": "任务创建时间未知，无法回测"}

    # 门槛：任务创建未满 MIN_EVALUATION_AGE_DAYS 天时拒绝评估，
    # 避免用 1~2 根未来 K 线伪造 3D/5D 收益、也避免反复拉取行情空跑。
    age_days = _screening_task_age_days(created_at)
    if age_days is not None and age_days < MIN_EVALUATION_AGE_DAYS:
        return {
            "status": "pending_data",
            "message": f"该选股任务创建不足 {MIN_EVALUATION_AGE_DAYS} 天（{age_days:.1f} 天），尚未积累足够的真实交易数据支撑 1D/3D/5D 回归评估，请在创建满 {MIN_EVALUATION_AGE_DAYS} 天后再次评估。",
        }

    # 转换为北京时间字符串
    # 假设 created_at 是 UTC 时间，加上 8 小时
    if isinstance(created_at, datetime):
        beijing_time = created_at + timedelta(hours=8)
        created_date_str = beijing_time.strftime("%Y-%m-%d")
    else:
        created_date_str = str(created_at)[:10]

    # 获取每一只股票在创建日期之后的日K线表现
    evaluated_stocks = []

    # 指标累加器
    total_1d_return = 0.0
    total_3d_return = 0.0
    total_5d_return = 0.0
    win_1d_count = 0
    win_3d_count = 0
    win_5d_count = 0
    total_max_drawdown = 0.0

    valid_count = 0

    # 异步或同步获取每只股票的 K 线
    # 考虑到我们处于 FastAPI 的 async handler 中，且可能并发，我们可以并发获取
    from api.v1.endpoints.kline import _fetch_daily_bars, _safe_float

    for stock in final_stocks:
        if not isinstance(stock, dict):
            continue
        code = stock.get("code")
        recommend_price = stock.get("price")
        if not code or not recommend_price or recommend_price <= 0:
            continue

        # 获取 30 天日线（以覆盖 5 个交易日）
        df, _ = _fetch_daily_bars(code, 30)
        if df is None or df.empty:
            continue

        # 转换为日期过滤
        df = df.copy()
        df["date"] = pd.to_datetime(df["date"])
        created_dt = pd.to_datetime(created_date_str)

        # 筛选创建日期之后的 K 线（未来表现）
        future_df = df[df["date"] > created_dt].sort_values("date")
        if future_df.empty:
            continue

        valid_count += 1

        # 1D/3D/5D 收盘价及收益率
        bars_count = len(future_df)

        p_1d = _safe_float(future_df.iloc[0]["close"])
        p_3d = _safe_float(future_df.iloc[min(2, bars_count - 1)]["close"])
        p_5d = _safe_float(future_df.iloc[min(4, bars_count - 1)]["close"])

        r_1d = ((p_1d - recommend_price) / recommend_price) * 100.0 if p_1d else 0.0
        r_3d = ((p_3d - recommend_price) / recommend_price) * 100.0 if p_3d else 0.0
        r_5d = ((p_5d - recommend_price) / recommend_price) * 100.0 if p_5d else 0.0

        # 最大回撤计算 (基于这 5 天内的最低价)
        days_5_df = future_df.iloc[:min(5, bars_count)]
        min_low = _safe_float(days_5_df["low"].min())
        max_dd = ((min_low - recommend_price) / recommend_price) * 100.0 if min_low and min_low < recommend_price else 0.0

        total_1d_return += r_1d
        total_3d_return += r_3d
        total_5d_return += r_5d
        total_max_drawdown += max_dd

        if r_1d > 0:
            win_1d_count += 1
        if r_3d > 0:
            win_3d_count += 1
        if r_5d > 0:
            win_5d_count += 1

        evaluated_stocks.append({
            "code": code,
            "name": stock.get("name", ""),
            "score": stock.get("score", 0),
            "recommend_price": recommend_price,
            "price_1d": p_1d,
            "price_3d": p_3d,
            "price_5d": p_5d,
            "return_1d": round(r_1d, 2),
            "return_3d": round(r_3d, 2),
            "return_5d": round(r_5d, 2),
            "max_drawdown": round(max_dd, 2)
        })

    if valid_count == 0:
        return {"status": "pending_data", "message": "该任务创建已满 3 天但暂无未来交易数据可评估（可能处于停牌或数据缺口），请稍后重试。"}

    # 汇总绩效指标
    summary = {
        "evaluated_at": datetime.utcnow().isoformat(),
        "recommend_date": created_date_str,
        "valid_stocks_count": valid_count,
        "win_rate_1d": round((win_1d_count / valid_count) * 100, 1),
        "win_rate_3d": round((win_3d_count / valid_count) * 100, 1),
        "win_rate_5d": round((win_5d_count / valid_count) * 100, 1),
        "avg_return_1d": round(total_1d_return / valid_count, 2),
        "avg_return_3d": round(total_3d_return / valid_count, 2),
        "avg_return_5d": round(total_5d_return / valid_count, 2),
        "avg_max_drawdown": round(total_max_drawdown / valid_count, 2),
    }

    # 排序选出表现最佳/最差
    best_stock = max(evaluated_stocks, key=lambda x: x["return_3d"]) if evaluated_stocks else None
    worst_stock = min(evaluated_stocks, key=lambda x: x["return_3d"]) if evaluated_stocks else None

    summary["best_performer"] = {
        "code": best_stock["code"],
        "name": best_stock["name"],
        "return_3d": best_stock["return_3d"]
    } if best_stock else None

    summary["worst_performer"] = {
        "code": worst_stock["code"],
        "name": worst_stock["name"],
        "return_3d": worst_stock["return_3d"]
    } if worst_stock else None

    # 计算 AI score 与 3天收益的相关系数 (若大于 1 个股票)
    if len(evaluated_stocks) > 1:
        scores = [s["score"] for s in evaluated_stocks]
        returns = [s["return_3d"] for s in evaluated_stocks]
        try:
            df_corr = pd.DataFrame({"score": scores, "ret": returns})
            correlation = df_corr["score"].corr(df_corr["ret"])
            summary["score_return_correlation"] = round(correlation, 2) if not pd.isna(correlation) else 0.0
        except Exception as exc:  # 审计 H3：相关性降级留痕  # noqa: BLE001
            logger.debug("score-return 相关性计算失败（按 0.0 处理）: %s", exc)
            summary["score_return_correlation"] = 0.0
    else:
        summary["score_return_correlation"] = 0.0

    # 保存结果到 MongoDB
    await db.screening_tasks.update_one(
        {"_id": task_id},
        {"$set": {"evaluation": summary, "evaluated_stocks": evaluated_stocks}}
    )

    return {
        "status": "success",
        "summary": summary,
        "evaluated_stocks": evaluated_stocks
    }

@router.get("/tasks/{task_id}")
async def get_screening_task_status(task_id: str):
    """查询筛选任务的执行详情"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    task = await db.screening_tasks.find_one({"_id": task_id})
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    return task

@router.get("/tasks/{task_id}/stream")
async def stream_screening_task_status(task_id: str):
    """通过 SSE 实时流式推送任务状态"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    async def event_generator():
        # 发送 padding 以冲刷 Nginx 缓冲区
        yield f": {' ' * 2048}\n\n"

        while True:
            # 获取任务最新状态
            task = await db.screening_tasks.find_one({"_id": task_id})
            if not task:
                yield f"event: error\ndata: {json.dumps({'error': 'Task not found'})}\n\n"
                break

            # 将 MongoDB document 序列化（ObjectId/datetime 需处理）
            task["_id"] = str(task["_id"])
            if "created_at" in task and isinstance(task["created_at"], datetime):
                task["created_at"] = task["created_at"].isoformat()
            if "updated_at" in task and isinstance(task["updated_at"], datetime):
                task["updated_at"] = task["updated_at"].isoformat()
            if "completed_at" in task and isinstance(task["completed_at"], datetime):
                task["completed_at"] = task["completed_at"].isoformat()

            current_status = task.get("status")

            # 简化版：每次都推送全量状态（因为有打字机中间输出，状态变化频繁）
            def json_serial(obj):
                if isinstance(obj, ObjectId):
                    return str(obj)
                if isinstance(obj, datetime):
                    return obj.isoformat()
                raise TypeError(f"Type {type(obj)} not serializable")

            yield f"data: {json.dumps(task, default=json_serial, ensure_ascii=False)}\n\n"

            if current_status in ["completed", "failed", "stopped"]:
                if current_status == "completed":
                    # 静默、非阻塞自动触发评估回归流水线
                    _bg = asyncio.create_task(evaluate_screening_task(task_id))
                    _BG_TASKS.add(_bg)
                    _bg.add_done_callback(_BG_TASKS.discard)
                break

            await asyncio.sleep(1)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )

class TaskControlRequest(BaseModel):
    action: str = Field(..., description="Action to perform: pause, resume, skip, stop")

@router.post("/tasks/{task_id}/control")
async def control_screening_task(task_id: str, req: TaskControlRequest):
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    task = await db.screening_tasks.find_one({"_id": task_id})
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    if req.action not in ["pause", "resume", "skip", "stop"]:
        raise HTTPException(status_code=400, detail="Invalid action")

    update_data = {}
    if req.action == "pause":
        update_data = {"status": "paused"}
    elif req.action == "resume":
        update_data = {"status": "processing"}
    elif req.action == "skip":
        update_data = {"control_flag": "skip"}
    elif req.action == "stop":
        update_data = {"control_flag": "stop", "status": "stopped", "error": "被用户手动停止", "message": "任务已停止"}

    await db.screening_tasks.update_one({"_id": task_id}, {"$set": update_data})
    return {"status": "success", "action": req.action}

class ReorderRequest(BaseModel):
    prompt_ids: List[str]

@router.post("/prompts/reorder")
async def reorder_prompts(req: ReorderRequest):
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    for idx, pid in enumerate(req.prompt_ids):
        if ObjectId.is_valid(pid):
            await db.screening_prompts.update_one(
                {"_id": ObjectId(pid)},
                {"$set": {"sort_order": idx + 1, "updated_at": datetime.utcnow()}}
            )
    return {"status": "success"}

@router.get("/quant-config")
async def get_quant_config():
    """获取云端保存的全局量化配置"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    config = await db.quant_configs.find_one({"_id": "global_quant_config"})
    if not config:
        return {}

    config.pop("_id", None)
    config.pop("updated_at", None)
    return config

@router.post("/quant-config")
async def save_quant_config(payload: Dict[str, Any]):
    """保存量化配置到云端（支持跨端同步漫游）"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    update_data = dict(payload)
    update_data["updated_at"] = datetime.utcnow()

    await db.quant_configs.update_one(
        {"_id": "global_quant_config"},
        {"$set": update_data},
        upsert=True
    )
    return {"status": "success", "message": "Quant config saved globally."}


# 自定义筛选单飞守卫：原实现在 async handler 里同步 subprocess.run（分钟级
# 筛选流水线），全程阻塞事件循环——期间全站 async 端点/WS/SSE 停摆（全局
# 核查 2026-12-01 P1）。改为后台线程执行、立即返回；锁同时充当并发去重
# （原实现的阻塞恰好天然串行化，改后台后必须显式单飞）。
_CUSTOM_SCREEN_LOCK = threading.Lock()


@router.post("/custom-screen", summary="触发自定义筛选（kebab 标准路径）")
@router.post(
    "/custom_screen",
    deprecated=True,
    include_in_schema=True,
    operation_id="trigger_custom_screen_legacy",
    summary="触发自定义筛选（旧路径，已弃用）",
)
async def trigger_custom_screen(req: CustomScreenRequest = None):
    import os
    import subprocess

    script_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__)))), 'src', 'services', 'daily_wencai_screen.py')
    if not _CUSTOM_SCREEN_LOCK.acquire(blocking=False):
        return {"status": "running", "message": "已有筛选任务在后台执行，稍后刷新即可获取结果"}

    cmd = ["python3", script_path]
    if req and req.query:
        cmd.append(req.query)

    def _run_screen() -> None:
        try:
            subprocess.run(cmd, check=True, timeout=1800)
            logger.info("自定义筛选后台执行完成")
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
            logger.warning("自定义筛选执行失败: %s", e, exc_info=True)
        finally:
            _CUSTOM_SCREEN_LOCK.release()

    threading.Thread(target=_run_screen, daemon=True, name="custom-screen").start()
    return {"status": "started", "message": "筛选已在后台执行，稍后通过 GET /custom_screen 获取结果"}

@router.get("/custom-screen", summary="获取自定义筛选结果（kebab 标准路径）")
@router.get(
    "/custom_screen",
    deprecated=True,
    include_in_schema=True,
    operation_id="get_custom_screen_legacy",
    summary="获取自定义筛选结果（旧路径，已弃用）",
)

async def get_custom_screen():
    import json
    import os
    file_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__)))), 'data', 'custom_screen.json')
    if os.path.exists(file_path):
        try:
            with open(file_path, encoding='utf-8') as f:
                return json.load(f)
        except Exception as exc:  # 审计 H3：配置文件损坏不得静默变空
            logger.warning("custom_screen.json 解析失败（返回空列表）: %s", exc, exc_info=True)
            return {"stocks": []}
    return {"stocks": []}
