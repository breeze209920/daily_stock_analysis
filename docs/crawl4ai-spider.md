# Crawl4AI 蜘蛛爬虫

## 架构

Crawl4AI 运行在独立 worker 进程中，主服务不直接导入其依赖。原因是 Crawl4AI
0.9.x 自带固定版本的 `unclecode-litellm/openai`，与甲乙主服务的 AI 依赖存在版本冲突。

数据链路：

1. 用户打开个股，前端发送 `subscribe_crawler`。
2. 主服务将当前个股加入爬虫订阅集，并立即触发一次抓取。
3. `scripts/crawl4ai_worker.py` 在隔离运行时中启动 `AsyncWebCrawler`。
4. 同时打开腾讯个股动态页，执行 JS 渲染、`networkidle` 等待、全页滚动、iframe/shadow DOM
   展开，并捕获 XHR/fetch 与 console 摘要。
5. 主服务解析腾讯前复权日线 JSON，计算 MA/MACD/RSI/KDJ/BOLL/ATR；从渲染后的 DOM
   读取名称、现价、昨收、今开、最高、最低和成交信息。
6. 两路数据合并为统一的 `live_snapshot`，经过 OHLC 包络、正价格、日期唯一/升序、
   跨源一致性校验，并生成稳定 SHA-256 摘要。
7. `/api/v1/jiayi-score/live` 在重建四价动态预测前自动合并新鲜 Crawl4AI 快照，
   缺失报价字段由爬虫补齐，同日最高/最低按两源包络取并集。
8. 通过 WebSocket `crawler_ohlc` 推送到中控台实时 OHLC 区域。

## 安装隔离运行时

```bash
cd /root/daily_stock_analysis
CRAWL4AI_MODULE_PATH=/root/crawl4ai_runtime/site-packages \
CRAWL4AI_BROWSERS_PATH=/root/.cache/ms-playwright \
bash scripts/install_crawl4ai_runtime.sh
```

然后在运行环境配置：

```dotenv
CRAWL4AI_ENABLED=true
CRAWL4AI_MODULE_PATH=/root/crawl4ai_runtime/site-packages
CRAWL4AI_BROWSERS_PATH=/root/.cache/ms-playwright
CRAWL4AI_DYNAMIC_ENABLED=true
CRAWL4AI_DYNAMIC_URL_TEMPLATES=https://gu.qq.com/{symbol}/gp
CRAWL4AI_DYNAMIC_MAX_SCROLL_STEPS=5
CRAWL4AI_DYNAMIC_SCROLL_DELAY=0.3
CRAWL4AI_DYNAMIC_CAPTURE_NETWORK=true
CRAWL4AI_DYNAMIC_CAPTURE_CONSOLE=true
CRAWL4AI_WRITE_DOM_ARTIFACT=true
```

不要把 `requirements-crawl4ai.txt` 合并进主 `requirements.txt`。

## 调度与开关

- 中控台打开个股即订阅，关闭或切换个股即退订。
- 甲乙核心中的「Crawl4AI 蜘蛛」开关控制当前浏览器的全局启用状态。
- 交易时段缓存默认 75 秒，非交易时段默认 900 秒。
- worker 内层重试与主服务重试共同生效；连续失败 3 次后进入 60 秒熔断。
- 服务重启后，WebSocket 客户端会自动恢复蜘蛛开关和当前个股订阅。

## 接口

- `GET /api/v1/crawler/status`
- `GET /api/v1/crawler/latest/{stock_code}`
- `POST /api/v1/crawler/run`
- `POST /api/v1/crawler/reload-config`

WebSocket 消息：

- `crawler_control`: `{ type, enabled }`
- `subscribe_crawler`: `{ type, code }`
- `unsubscribe_crawler`: `{ type, code }`
- 服务端推送 `crawler_ohlc` / `crawler_error`

## 数据质量

标准化结果包含：

- `bars`: 最近 120 根 OHLCV 与全部指标列；
- `latest_bar`: 最新一根标准化数据；
- `indicators`: 最新指标值与状态；
- `live_snapshot`: K 线与渲染 DOM 合并后的统一实时快照；
- `dynamic_channels`: 每个动态页的节点数、滚动步数、XHR/fetch、DOM 与文本摘要；
- `dom_artifact`: 全量渲染后 HTML 的 gzip 归档、大小与 SHA-256；
- `system_params`: 指标窗口、缓存周期、重试和校验参数；
- `data_quality`: 校验项、有效根数与最小根数；
- `checksum`: 固定内容的 SHA-256 摘要。

任何不满足 OHLC 包络、正价格、日期唯一/升序或最少 20 根 K 线的数据都会被拒绝，
不会覆盖上一份有效缓存，也不会推送到前端。

深度渲染通道失败不会阻断 K 线通道；此时仍使用 K 线快照，并在通道摘要中保留失败原因。
完整 DOM 默认归档到 `data/crawl4ai/latest/{stock_code}.html.gz`，每次覆盖上一版，
避免全页 HTML 无限增长。

## 机械蜘蛛视觉

中控台的八足机械蜘蛛、蛛网、触手抓取和心跳效果改编自 MIT 许可的
[Prompt Spider UI](https://github.com/Kirito14IT/prompt-spider-ui)：

- `app/spider.js`：八足步态、身体和心跳；
- `app/probes.js`：沿曲线伸出、驻留和收回的抓取触手。

上游 `prompt-spider-ui` 本身是 Canvas 可视化项目，不负责网络抓取。本系统保留
Crawl4AI 作为真实抓取引擎，并将以下真实阶段映射为蜘蛛事件：

`K线通道 → 整页渲染 → 滚动加载 → XHR监听 → 清洗校验 → 四价接入 → 风险复核`

事件状态来自实际抓取结果，不使用虚构分数或虚假的任务进度。MIT 许可全文和上游
署名保存在仓库根目录 `THIRD_PARTY_NOTICES.md`。

## 页面快照落库

`POST /api/v1/crawler/page-snapshot` 负责把一页的采集结果写入账本：

- 前端按 500 条切分，后端按 `itemKey` 幂等合并；后到的分片只追加或更新同 key 条目，
  不会覆盖前序分片，重复上传/网络重放也不会产生重复数据；
- 每个 run 一份账本（`data/crawler_page_snapshots/{stockCode}__{runId}.json`），
  `pages` 按 `page_key` 记录每页状态、深度、链接与条目数；顶层保留最新页字段以兼容旧读取方；
- 写入采用临时文件 + `fsync` + `os.replace` 原子替换；解析失败的账本隔离为 `.corrupt-*`；
- 条目上限由 `DSA_CRAWLER_MAX_PAGE_ITEMS`（默认 20000）控制，超出返回
  `itemsTruncated=true`；非法条目计入 `itemsRejected`；文本、属性与容器深度按边界截断；
- 接口返回 `storedItems`、`pageItemCount`、`itemCount`、`pageCount`；落库异常返回 HTTP 500，
  旧账本保持不变。

相关接口：

- `POST /api/v1/crawler/page-snapshot`
- `GET /api/v1/crawler/page-snapshot/latest/{stock_code}`
