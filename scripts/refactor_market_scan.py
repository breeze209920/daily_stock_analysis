#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""【已废弃】一次性代码生成器，禁止再执行。

历史用途：把 DuckDB 向量化扫描逻辑写入 src/services/market_scan_service.py。

废止原因：
- 目标路径硬编码为开发机路径（/Users/apple/代码仓库/...），在其他环境必然失败；
- 它用 file_path.write_text() 整体覆盖现役服务文件，会抹掉此后的所有改动
  （北交所剔除、候选清洗 _is_scan_candidate、_dividend_filter 等），把服务退回
  「扫描 daily_bars 全表、北交所混入精品榜单」的旧版。

现在 src/services/market_scan_service.py 已是唯一权威实现，需要调整请直接改该文件。
本文件仅为防止旧脚本被误执行造成回滚，不再提供任何功能。
"""

import sys

_MESSAGE = (
    "scripts/refactor_market_scan.py 已废弃：它会把 src/services/market_scan_service.py "
    "整体覆盖为旧版模板（丢失北交所剔除等改动）。请直接修改 market_scan_service.py。"
)


def main() -> int:
    print(_MESSAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
