"""
热点新闻采集器 (金融 + 娱乐版)

参考 newsnow 项目实现，专注于金融和娱乐类新闻源:

金融类:
- cls: 财联社 (电报)
- xueqiu: 雪球 (热门股票)
- wallstreetcn: 华尔街见闻 (快讯)
- gelonghui: 格隆汇 (事件)
- jin10: 金十数据 (快讯)

娱乐类:
- douyin: 抖音 (热搜)
- bilibili: 哔哩哔哩 (热搜)

科技类:
- github: Github Trending

采集策略:
- 异步并发抓取多个来源
- 统一数据格式存入 Redis (TTL=2小时)
- 支持手动触发刷新

调度时间: 每小时执行一次
"""

import logging
import re
from typing import Any, Dict, List

from src.nodes.data_sync.collectors.news.hot_news import (
    BilibiliSource,
    CLSSource,
    DouyinSource,
    GelonghuiSource,
    GithubSource,
    HotNewsSource,
    ITHomeSource,
    Jin10Source,
    JuejinSource,
    KaopuSource,
    ThePaperSource,
    WallstreetcnSource,
    XueqiuSource,
)

logger = logging.getLogger(__name__)  # 审计 H3 第五批：降级留痕

# ==================== 热点新闻采集器 ====================


"""
国务院采集器

采集内容:
- 政策文库 (重要政策文件)
- 政策解读
"""


class GovSource(HotNewsSource):
    name = "gov"
    display_name = "国务院"
    color = "red"
    column = "china"

    async def fetch(self) -> List[Dict[str, Any]]:
        try:
            url = "https://sousuo.www.gov.cn/search-gov/data"
            params = {
                "t": "zhengcelibrary_gw",
                "sort": "publishDate",
                "sortType": "1",
                "pageSize": "30",
                "pageNum": "0",
            }
            resp = await self.client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
            list_vo = data.get("searchVO", {}).get("listVO", [])

            result = []
            for _idx, item in enumerate(list_vo[:30]):
                title = item.get("title", "")
                title = re.sub(r'<[^>]+>', '', title).strip()
                url = item.get("url", "")
                if not title or not url:
                    continue
                result.append({
                    "title": title,
                    "url": url,
                    "hot": 30 - len(result),
                    "rank": len(result) + 1,
                    "extra": {"summary": item.get("summary", "")}
                })
            return result
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning(f"[GovSource] Fetch error: {e}", exc_info=True)
            return []

class MIITSource(HotNewsSource):
    name = "miit"
    display_name = "工信部"
    color = "red"
    column = "tech"

    async def fetch(self) -> List[Dict[str, Any]]:
        try:
            url = "https://www.miit.gov.cn/search-api/search/interface/miit/front/search/moreNews"
            payload = {
                "websiteId": "110000000000000",
                "pColumn": "zwgk",
                "pageSize": 30,
                "pageNum": 1,
            }
            resp = await self.client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            items = data.get("data", {}).get("list", [])

            result = []
            for _idx, item in enumerate(items[:30]):
                title = item.get("title", "")
                title = re.sub(r'<[^>]+>', '', title).strip()
                url = item.get("url", "")
                if url and not url.startswith("http"):
                    url = f"https://www.miit.gov.cn{url}"
                if not title or not url:
                    continue
                result.append({
                    "title": title,
                    "url": url,
                    "hot": 30 - len(result),
                    "rank": len(result) + 1,
                    "extra": {"pubDate": item.get("publishDate", "")}
                })
            return result
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning(f"[MIITSource] Fetch error: {e}", exc_info=True)
            return []

async def fetch_all_news() -> Dict[str, List[Dict[str, Any]]]:
    sources = [
        CLSSource(), XueqiuSource(), WallstreetcnSource(), GelonghuiSource(),
        Jin10Source(), DouyinSource(), BilibiliSource(), GithubSource(),
        JuejinSource(), KaopuSource(), ThePaperSource(), ITHomeSource(),
        GovSource(), MIITSource()
    ]
    results = {}
    import asyncio

    async def fetch_source(s):
        try:
            res = await s.fetch()
            results[s.name] = res
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("Error fetching %s: %s", s.name, e, exc_info=True)
            results[s.name] = []
        finally:
            await s.close()

    await asyncio.gather(*(fetch_source(s) for s in sources))
    return results
