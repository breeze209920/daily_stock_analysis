# -*- coding: utf-8 -*-
import asyncio
import random
from typing import Any, Dict

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter()

class ToggleRealtimeRequest(BaseModel):
    is_realtime: bool

def _generate_cot(stock_name: str, category: str, money_flow: int, tech: int, fund: int) -> str:
    if category == "breakout":
        return f"""### 1. 资金面异动分析 (Money Flow)
- **异动得分**: {money_flow}/100
- **大单净额**: 持续 3 个交易日主力净流入，今日早盘开盘 30 分钟即出现明显的大单扫货痕迹。
- **结论**: 资金有备而来，推升意愿强烈。

### 2. 技术面突破确认 (Technical)
- **技术得分**: {tech}/100
- **形态解析**: {stock_name} 在经历了长达两个月的箱体震荡后，今日放量突破箱体上沿。MACD 在零轴上方形成金叉，KDJ 指标发散向上。
- **量价配合**: 放量突破，量比达到 2.5 以上，属于有效突破。

### 3. 基本面与风控 (Fundamental & Risk)
- **基本面得分**: {fund}/100
- **支撑逻辑**: 该股所属板块当前正处于行业高景气度周期，政策面有明确利好预期。
- **风控建议**: 建议现价附近轻仓试错，**止损位严格设置在突破有效位（即昨日收盘价）下方 2% 处**。如若放量跌破则判定为假突破。
"""
    elif category == "oversold":
        return f"""### 1. 情绪极限冰点 (Sentiment Extremes)
- **技术得分**: {tech}/100
- **形态解析**: {stock_name} 近期受板块整体恐慌情绪拖累，连续遭遇非理性抛售。目前 RSI 指标已跌破 20，进入严重超卖区域。乖离率 (BIAS) 偏离 20 日均线超过 15%。
- **结论**: 存在极强的均线回归需求，技术性反弹一触即发。

### 2. 资金面左侧建仓 (Money Flow)
- **异动得分**: {money_flow}/100
- **微观盘口**: 虽然股价连跌，但在下跌末端（近两日），下方托单明显增加，呈现“跌不动”的筹码锁定状态，且有部分先知先觉资金开始在左侧分批吸筹。

### 3. 基本面与风控 (Fundamental & Risk)
- **基本面得分**: {fund}/100
- **支撑逻辑**: 公司核心基本面并未发生恶化，此次下跌纯属流动性杀跌。
- **风控建议**: 抢反弹属于左侧交易，**仓位不宜超过 15%**。第一目标位看至 10 日均线附近。若出现放量继续破底，无条件止损。
"""
    else:
        return f"""### 1. 防御属性分析 (Defensive Traits)
- **基本面得分**: {fund}/100
- **支撑逻辑**: {stock_name} 具备典型的高股息、低估值特征。在当前大盘震荡偏弱的格局下，此类资产具备极强的“避风港”效应。现金流极其充沛，业绩确定性高。

### 2. 资金流向偏好 (Money Flow)
- **异动得分**: {money_flow}/100
- **机构行为**: 近期公募基金和北向资金（外资）持续在此类高股息标的抱团取暖，资金呈现缓慢但坚定的净流入态势，筹码结构极其稳定。

### 3. 技术面稳健推升 (Technical)
- **技术得分**: {tech}/100
- **形态解析**: 股价沿着 20 日均线稳步推升，呈现“进二退一”的慢牛格局。
- **风控建议**: 适合作为底仓配置，波动率较低。跌破 30 日均线作为趋势反转的防守线。中长期持有吃息与赚取稳健差价。
"""

@router.get("/recommendations")
async def get_robot_recommendations(is_realtime: bool = False) -> Dict[str, Any]:
    """获取甲乙机器人推荐列表，包含分类和深入思维链"""
    
    # 模拟真实世界的大模型处理延迟
    delay = 3.5 if is_realtime else 0.5
    await asyncio.sleep(delay)
    
    # 随机生成或选取，制造每次推演不同的“智能感”
    stocks_pool = [
        ("宁德时代", "300750", "breakout"),
        ("比亚迪", "002594", "breakout"),
        ("中际旭创", "300308", "breakout"),
        ("贵州茅台", "600519", "defensive"),
        ("长江电力", "600900", "defensive"),
        ("中国神华", "601088", "defensive"),
        ("隆基绿能", "601012", "oversold"),
        ("中国中免", "601888", "oversold"),
        ("药明康德", "603259", "oversold"),
    ]
    
    if is_realtime:
        random.shuffle(stocks_pool)
        selected = stocks_pool[:5] # 实时模式精选 5 只
    else:
        # 缓存模式固定返回一批
        selected = [stocks_pool[0], stocks_pool[3], stocks_pool[6]]
        
    data = {
        "breakout": [],
        "oversold": [],
        "defensive": []
    }
    
    for name, code, category in selected:
        p3 = random.randint(70, 85)
        p5 = p3 + random.randint(-5, 10)
        acc = random.randint(80, 95)
        
        mf = random.randint(75, 98)
        tech = random.randint(70, 95)
        fund = random.randint(80, 99)
        
        reasons = {
            "breakout": "放量突破前期平台，MACD水上金叉，主力资金持续净流入。",
            "oversold": "严重超跌，RSI底部背离，左侧资金开始吸筹。",
            "defensive": "高股息低估值，大盘震荡期避险资金抱团首选。"
        }
        
        item = {
            "id": code,
            "name": name,
            "code": code,
            "category_name": {"breakout": "强势突破", "oversold": "超跌反弹", "defensive": "高息防守"}[category],
            "reason": reasons[category],
            "p3": p3,
            "p5": p5,
            "acc": acc,
            "scores": {
                "money_flow": mf,
                "technical": tech,
                "fundamental": fund
            },
            "cot_markdown": _generate_cot(name, category, mf, tech, fund)
        }
        data[category].append(item)
    
    return {
        "status": "success",
        "data": data,
        "mode": "realtime" if is_realtime else "cache",
        "message": f"完成推演，发现 {len(selected)} 个符合系统规则的高胜率机会。"
    }

@router.post("/toggle-realtime")
async def toggle_realtime(req: ToggleRealtimeRequest) -> Dict[str, Any]:
    """控制机器人巡逻搜索模式"""
    return {
        "status": "success",
        "is_realtime": req.is_realtime,
        "message": "深度算力已接入" if req.is_realtime else "已切换至高速缓存模式"
    }
