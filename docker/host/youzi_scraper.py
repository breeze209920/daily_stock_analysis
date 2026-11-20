# -*- coding: utf-8 -*-
"""
游资龙虎榜数据采集脚本
从东方财富(akshare)获取近5个交易日龙虎榜营业部数据，
映射到知名游资席位，生成 youzi_data.js
"""
import akshare as ak
import pandas as pd
import json
import os
from datetime import datetime, timedelta

# ============ 游资席位映射表 ============
# 每个游资对应一个或多个营业部名称（模糊匹配关键词）
YOUZI_SEAT_MAP = {
    "敢死队": ["国泰君安证券股份有限公司宁波彩虹北路", "中国银河证券股份有限公司宁波和源路"],
    "宁波桑田路": ["国盛证券股份有限公司宁波桑田路"],
    "欢乐海岸": ["华泰证券股份有限公司深圳益田路荣超商务中心", "国泰海通证券股份有限公司深圳前海"],
    "赵老哥": ["中国银河证券股份有限公司绍兴", "浙商证券股份有限公司绍兴"],
    "章盟主": ["国泰海通证券股份有限公司南京太平南路", "国泰海通证券股份有限公司上海静安区江苏路", "国泰君安证券股份有限公司南京"],
    "孙哥": ["中信证券股份有限公司上海溧阳路", "国泰海通证券股份有限公司上海"],
    "乔帮主": ["中国中投证券有限责任公司深圳蛇口"],
    "金田路": ["申万宏源证券有限公司深圳金田路", "联储证券股份有限公司深圳金田路"],
    "歌神": ["国泰君安证券股份有限公司杭州"],
    "方新侠": ["兴业证券股份有限公司陕西", "兴业证券股份有限公司西安"],
    "小鳄鱼": ["中国中投证券有限责任公司南京太平南路"],
    "交易猿": ["国金证券股份有限公司上海互联网"],
    "瑞鹤仙": ["国泰君安证券股份有限公司宜昌"],
    "一花一残忆": ["华泰证券股份有限公司上海武定路"],
    "独股一剑": ["中国银河证券股份有限公司北京"],
    "陈小群": ["国泰海通证券股份有限公司大连"],
    "流沙河": ["华鑫证券有限责任公司上海分公司"],
    "一瞬流光": ["国泰海通证券股份有限公司上海松江区"],
    "92科比": ["华泰证券股份有限公司上海浦东新区世纪大道"],
    "涅槃重升": ["国盛证券有限责任公司上海"],
    "著名刺客": ["华鑫证券有限责任公司上海茅台路", "华鑫证券有限责任公司上海梅园路"],
    "牛散马信琪": ["国信证券股份有限公司深圳红岭中路"],
    "徐留胜": ["华泰证券股份有限公司深圳"],
    "牛散葛卫东": ["国泰海通证券股份有限公司上海"],
    "徐晓": ["国元证券股份有限公司"],
    "牛散唐汉若": [""],
    "温州帮": ["华福证券股份有限公司温州", "浙商证券股份有限公司温州", "方正证券股份有限公司温州"],
    "成都系": ["国泰海通证券股份有限公司成都", "国金证券股份有限公司成都"],
    "山东帮": ["国泰海通证券股份有限公司济南", "中泰证券股份有限公司"],
    "杭州帮": ["华泰证券股份有限公司杭州", "国泰海通证券股份有限公司杭州"],
    "苏南帮": ["华泰证券股份有限公司苏州", "国泰海通证券股份有限公司苏州", "东吴证券股份有限公司"],
    "深圳帮": ["招商证券股份有限公司深圳", "华泰证券股份有限公司深圳"],
    "广东帮": ["广发证券股份有限公司广州", "国泰海通证券股份有限公司广州"],
    "苏州帮": ["东吴证券股份有限公司苏州", "华泰证券股份有限公司苏州"],
    "成泉系": ["中信证券股份有限公司北京"],
    "北京帮": ["华泰证券股份有限公司北京", "国泰海通证券股份有限公司北京"],
    "T王": ["华鑫证券有限责任公司上海", "国泰海通证券股份有限公司上海"],
    "玉兰路": ["华鑫证券有限责任公司上海玉兰路"],
    "粉葛": ["华泰证券股份有限公司上海黄浦区"],
}

# 所有游资名称
ALL_YOUZI_NAMES = list(YOUZI_SEAT_MAP.keys())

def match_youzi(branch_name):
    """根据营业部名称匹配游资，返回匹配的游资名称列表"""
    matched = []
    for yz_name, keywords in YOUZI_SEAT_MAP.items():
        for kw in keywords:
            if kw and kw in branch_name:
                matched.append(yz_name)
                break
    return matched

def get_trading_days(n=5):
    """获取近n个交易日（简化：取近10天自然日，akshare会过滤非交易日）"""
    end = datetime.now()
    start = end - timedelta(days=10)
    return start.strftime("%Y%m%d"), end.strftime("%Y%m%d")

def main():
    print(f"[{datetime.now()}] 开始采集游资龙虎榜数据...")
    
    start_date, end_date = get_trading_days(5)
    print(f"日期范围: {start_date} ~ {end_date}")
    
    # 1. 获取营业部龙虎榜数据
    print("获取营业部数据...")
    df_yyb = ak.stock_lhb_hyyyb_em(start_date=start_date, end_date=end_date)
    print(f"营业部记录数: {len(df_yyb)}")
    
    # 2. 获取龙虎榜个股明细（用于涨跌幅和股票名称）
    print("获取个股明细...")
    df_stock = ak.stock_lhb_detail_em(start_date=start_date, end_date=end_date)
    print(f"个股记录数: {len(df_stock)}")
    
    # 构建股票代码->名称/涨跌幅映射
    stock_info = {}
    for _, row in df_stock.iterrows():
        code = str(row["代码"]).zfill(6)
        stock_info[code] = {
            "name": row["名称"],
            "change_rate": float(row["涨跌幅"]) if pd.notna(row["涨跌幅"]) else 0.0,
            "date": str(row["上榜日"]),
        }
    
    # 3. 构建游资活动数据
    # youzi_stocks[yz_name] = {code: {"name":..., "dates": [...], "sides": [...]}}
    youzi_stocks = {yz: {} for yz in ALL_YOUZI_NAMES}
    
    for _, row in df_yyb.iterrows():
        branch = str(row["营业部名称"])
        date_str = str(row["上榜日"])
        buy_stocks_str = str(row["买入股票"]) if pd.notna(row["买入股票"]) else ""
        buy_count = int(row["买入个股数"]) if pd.notna(row["买入个股数"]) else 0
        sell_count = int(row["卖出个股数"]) if pd.notna(row["卖出个股数"]) else 0
        
        matched_youzis = match_youzi(branch)
        if not matched_youzis:
            continue
        
        # 买入股票列表
        buy_stocks = [s.strip() for s in buy_stocks_str.split() if s.strip()]
        
        for yz_name in matched_youzis:
            for stock_name in buy_stocks:
                # 从stock_info找代码
                code = None
                for c, info in stock_info.items():
                    if info["name"] == stock_name:
                        code = c
                        break
                if code is None:
                    # 无法匹配代码，跳过
                    continue
                if code not in youzi_stocks[yz_name]:
                    youzi_stocks[yz_name][code] = {
                        "name": stock_name,
                        "dates": [],
                        "sides": [],
                    }
                youzi_stocks[yz_name][code]["dates"].append(date_str)
                youzi_stocks[yz_name][code]["sides"].append("buy")
            
            # 卖出的股票：从stock_detail中获取更准确，这里简化处理
            # 卖出的股票在买入股票中可能重复，需要区分
    
    # 4. 构建 youzi_summary
    youzi_summary = {}
    for yz_name in ALL_YOUZI_NAMES:
        stocks_dict = youzi_stocks[yz_name]
        total_count = sum(len(v["dates"]) for v in stocks_dict.values())
        stock_count = len(stocks_dict)
        
        recent_stocks = []
        latest_date = None
        for code, info in stocks_dict.items():
            dates = sorted(info["dates"], reverse=True)
            side = info["sides"][0] if info["sides"] else "buy"
            recent_stocks.append({
                "code": code,
                "name": info["name"],
                "date": dates[0],
                "side": side,
            })
            if latest_date is None or dates[0] > latest_date:
                latest_date = dates[0]
        
        # 按日期降序排列
        recent_stocks.sort(key=lambda x: x["date"], reverse=True)
        
        youzi_summary[yz_name] = {
            "active": total_count > 0,
            "latest_date": latest_date,
            "total_count": total_count,
            "stock_count": stock_count,
            "recent_stocks": recent_stocks[:10],
        }
    
    # 5. 构建 common_stocks（多游资参与的个股）
    # 统计每只股票被哪些游资参与
    stock_youzi_map = {}  # code -> set of youzi names
    stock_dates = {}  # code -> latest_date
    stock_first_dates = {}  # code -> first_date
    
    for yz_name, stocks_dict in youzi_stocks.items():
        for code, info in stocks_dict.items():
            if code not in stock_youzi_map:
                stock_youzi_map[code] = set()
                stock_dates[code] = None
                stock_first_dates[code] = None
            stock_youzi_map[code].add(yz_name)
            dates = sorted(info["dates"])
            if stock_dates[code] is None or dates[-1] > stock_dates[code]:
                stock_dates[code] = dates[-1]
            if stock_first_dates[code] is None or dates[0] < stock_first_dates[code]:
                stock_first_dates[code] = dates[0]
    
    common_stocks = []
    for code, yz_set in stock_youzi_map.items():
        if len(yz_set) >= 2:  # 至少2个游资参与
            info = stock_info.get(code, {})
            common_stocks.append({
                "code": code,
                "name": info.get("name", code),
                "youzis": sorted(list(yz_set)),
                "youzi_count": len(yz_set),
                "latest_date": stock_dates.get(code),
                "first_date": stock_first_dates.get(code),
                "change_rate": info.get("change_rate", 0.0),
            })
    
    # 按游资数量降序，再按日期降序
    common_stocks.sort(key=lambda x: (-x["youzi_count"], x["latest_date"] or ""), reverse=False)
    common_stocks.sort(key=lambda x: (-x["youzi_count"], x.get("latest_date") or ""))
    
    # 6. 组装最终数据
    all_dates = [d for d in stock_dates.values() if d]
    max_date = max(all_dates) if all_dates else end_date
    active_count = sum(1 for v in youzi_summary.values() if v["active"])
    total_lhb = len(df_stock["代码"].unique()) if not df_stock.empty else 0
    
    result = {
        "update_date": max_date,
        "update_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data_range": "5个交易日",
        "total_lhb_stocks": total_lhb,
        "active_youzi_count": active_count,
        "youzi_summary": youzi_summary,
        "common_stocks": common_stocks,
    }
    
    # 7. 写入 youzi_data.js
    output_path = "/var/www/jiayiai/youzi/youzi_data.js"
    backup_path = output_path + ".bak"
    
    # 备份旧文件
    if os.path.exists(output_path):
        os.replace(output_path, backup_path)
    
    js_content = "// 游资动态数据\n"
    js_content += "// 由采集脚本自动生成\n"
    js_content += f"// 更新时间: {result['update_time']}\n\n"
    js_content += "const YOUZI_DATA = "
    js_content += json.dumps(result, ensure_ascii=False, indent=2)
    js_content += ";\n"
    
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(js_content)
    
    print(f"\n[{datetime.now()}] 采集完成!")
    print(f"活跃游资: {active_count}/{len(ALL_YOUZI_NAMES)}")
    print(f"共同个股数: {len(common_stocks)}")
    print(f"龙虎榜个股数: {total_lhb}")
    print(f"数据日期: {max_date}")
    print(f"输出文件: {output_path}")

if __name__ == "__main__":
    main()
