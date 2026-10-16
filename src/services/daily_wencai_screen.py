import datetime
import json
import logging
import os

import pywencai

# 配置日志
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

def run_custom_screen(custom_query: str = None):
    query = custom_query if custom_query else "市盈率(pe)大于0小于等于20,近1年的销售毛利率大于20%,近1年的每股现金流量净额大于0元,近1年的资产负债率小于等于70%,股息率(股票获利率)大于4%"
    logging.info(f"开始使用问财执行自定义选股: {query}")
    
    try:
        res = pywencai.get(query=query, sort_key='股票代码', sort_order='asc')
        if res is None or res.empty:
            logging.warning("未筛选出任何股票。")
            stocks = []
        else:
            stocks = []
            for _, row in res.iterrows():
                code_raw = str(row.get('股票代码', ''))
                name = str(row.get('股票简称', ''))
                price = row.get('最新价')
                change_pct = row.get('涨跌幅:前复权')
                
                # 规范化代码 (例如 600428.SH)
                if '.' in code_raw:
                    code, market = code_raw.split('.')
                    if market == 'SH':
                        code = f"{code}.SH"
                    elif market == 'SZ':
                        code = f"{code}.SZ"
                    elif market == 'BJ':
                        code = f"{code}.BJ"
                else:
                    code = code_raw
                    
                stocks.append({
                    "code": code,
                    "name": name,
                    "price": float(price) if not pd.isna(price) else 0.0,
                    "change_pct": float(change_pct) if not pd.isna(change_pct) else 0.0,
                })
                
            logging.info(f"筛选完成，共找到 {len(stocks)} 只股票。")
            
        # 写入文件
        data_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'data')
        os.makedirs(data_dir, exist_ok=True)
        file_path = os.path.join(data_dir, 'custom_screen.json')
        
        output = {
            "query": query,
            "updated_at": datetime.datetime.now().isoformat(),
            "stocks": stocks
        }
        
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(output, f, ensure_ascii=False, indent=2)
            
        logging.info(f"结果已保存到 {file_path}")
        
    except Exception as e:
        logging.error(f"执行选股失败: {e}", exc_info=True)

if __name__ == '__main__':
    import sys

    import pandas as pd
    custom_query = sys.argv[1] if len(sys.argv) > 1 else None
    run_custom_screen(custom_query)
