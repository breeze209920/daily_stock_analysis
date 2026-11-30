# -*- coding: utf-8 -*-
"""后端通知与机器人回复文案解析器。

默认文案保存在本模块（值与迁移前代码里的原文逐字一致），后台只在
``ui_text_overrides`` 表里保存 override。解析优先级：

当前语言 override → 中文 override → 默认文案 → 键名

覆盖值按 ``UITextStore.get_bundle()`` 返回的 ``version`` 做进程内缓存，
最多每 5 秒探测一次；任何数据库 / 解析异常都会被吞掉并退回默认文案，
保证文案层故障不影响通知发送或机器人回复。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Dict, List, Mapping, Optional

from src.report_language import normalize_report_language

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 5.0
SUPPORTED_OVERRIDE_LANGUAGES = ("zh", "en")

BACKEND_COPY_DEFAULTS: Dict[str, str] = {
    # ── 通知渠道展示名（ChannelDetector.get_channel_name）──
    "backend.notify.channel.wechat": "企业微信",
    "backend.notify.channel.feishu": "飞书",
    "backend.notify.channel.dingtalk": "钉钉",
    "backend.notify.channel.telegram": "Telegram",
    "backend.notify.channel.email": "邮件",
    "backend.notify.channel.pushover": "Pushover",
    "backend.notify.channel.ntfy": "ntfy",
    "backend.notify.channel.gotify": "Gotify",
    "backend.notify.channel.pushplus": "PushPlus",
    "backend.notify.channel.serverchan3": "Server酱3",
    "backend.notify.channel.custom": "自定义Webhook",
    "backend.notify.channel.discord": "Discord机器人",
    "backend.notify.channel.slack": "Slack",
    "backend.notify.channel.astrbot": "ASTRBOT机器人",
    "backend.notify.channel.webui": "前端 Web UI",
    "backend.notify.channel.unknown": "未知渠道",
    # ── 通知内容 ──
    "backend.notify.marketClosed": "🎯 大盘复盘\n\n今日相关市场休市，已跳过大盘复盘。",
    # ── 帮助命令 ──
    "backend.bot.help.unknownCommand": "未知命令: {cmd_name}",
    "backend.bot.help.title": "📚 **股票分析助手 - 命令帮助**",
    "backend.bot.help.availableCommands": "可用命令：",
    "backend.bot.help.hint": "💡 输入 {prefix}help <命令名> 查看详细用法",
    "backend.bot.help.examples": "**示例：**",
    "backend.bot.help.commandTitle": "📖 **{command}** - {description}",
    "backend.bot.help.usage": "**用法：** `{usage}`",
    "backend.bot.help.aliases": "**别名：** {aliases}",
    "backend.bot.help.adminOnly": "⚠️ **需要管理员权限**",
    # ── 个股分析命令 ──
    "backend.bot.analyze.missingCode": "请输入股票代码",
    "backend.bot.analyze.invalidCode": "无效的股票代码: {code}（A股6位数字 / 港股HK+5位数字 / 美股1-5个字母）",
    "backend.bot.analyze.taskSubmitted": (
        "✅ **分析任务已提交**\n\n"
        "• 股票代码: `{code}`\n"
        "• 报告类型: {report_type}\n"
        "• 任务 ID: `{task_id}...`\n\n"
        "分析完成后将自动推送结果。"
    ),
    "backend.bot.analyze.submitFailed": "提交分析任务失败: {error}",
    "backend.bot.analyze.failed": "分析失败: {error}",
    # ── 批量分析命令 ──
    "backend.bot.batch.emptyStockList": "自选股列表为空，请先配置 STOCK_LIST",
    "backend.bot.batch.invalidLimit": "数量必须大于0",
    "backend.bot.batch.invalidNumber": "无效的数量: {value}",
    "backend.bot.batch.started": (
        "✅ **批量分析任务已启动**\n\n"
        "• 分析数量: {count} 只\n"
        "• 股票列表: {stocks}{ellipsis}\n\n"
        "分析完成后将自动推送汇总报告。"
    ),
    # ── 大盘复盘命令 ──
    "backend.bot.market.running": "⚠️ 大盘复盘正在执行中，请稍后再试。",
    "backend.bot.market.startFailed": "大盘复盘启动失败，已释放运行锁；请稍后重试",
    "backend.bot.market.started": (
        "✅ **大盘复盘任务已启动**\n\n"
        "正在分析：\n"
        "• 主要指数表现\n"
        "• 板块热点分析\n"
        "• 市场情绪判断\n"
        "• 后市展望\n\n"
        "分析完成后将自动推送结果。"
    ),
    # ── 状态命令 ──
    "backend.bot.status.title": "📊 **股票分析助手 - 系统状态**",
    "backend.bot.status.ready": "✅ **系统就绪，可以开始分析！**",
    "backend.bot.status.aiUnavailable": "⚠️ **AI 服务未配置，分析功能不可用**",
    "backend.bot.status.aiUnavailableHint": "请配置 LITELLM_MODEL、LLM_CHANNELS、LITELLM_CONFIG 或任一 provider API Key",
    # ── 历史命令 ──
    "backend.bot.history.storageUnavailable": "⚠️ 存储模块不可用，无法查询对话历史。",
    "backend.bot.history.cleared": "✅ 已清除当前会话 ({count} 条消息)",
    "backend.bot.history.foreignSession": "⚠️ 你只能查看自己的会话记录。",
    "backend.bot.history.empty": "📭 暂无对话历史记录",
    "backend.bot.history.listTitle": "📋 **最近对话会话**",
    "backend.bot.history.listHint": "💡 使用 `/history <session_id>` 查看具体会话内容",
    "backend.bot.history.newSessionTitle": "新对话",
    # ── 对话命令 ──
    "backend.bot.chat.missingQuestion": "请提供要询问的问题。",
    "backend.bot.chat.agentModeDisabled": "⚠️ Agent 模式未开启，无法使用对话功能。\n请在配置中设置 `AGENT_MODE=true`。",
    "backend.bot.chat.missingQuestionUsage": "⚠️ 请提供要询问的问题。\n用法: `/chat <问题>`\n示例: `/chat 帮我分析一下茅台最近的走势`",
    "backend.bot.chat.failed": "⚠️ 对话失败: {error}",
    # ── 深度研究命令 ──
    "backend.bot.research.usage": "Usage: {usage}\nExample: /research 600519 近期有哪些风险\nExample: /research 新能源板块前景分析",
    "backend.bot.research.agentModeDisabled": "⚠️ Agent 模式未开启，无法使用深度研究功能。\n请在配置中设置 `AGENT_MODE=true`。",
    "backend.bot.research.timeout": "⏳ 深度研究超时（{duration}s / {timeout}s），请稍后重试或缩小研究范围。",
    "backend.bot.research.failed": "⚠️ Research did not complete successfully.\nPartial results: {count} findings collected.\nTime: {duration}s",
    "backend.bot.research.error": "❌ Research failed: {error}",
    # ── 策略列表命令 ──
    "backend.bot.strategies.empty": "📋 暂无可用策略。请检查 strategies/ 目录。",
    "backend.bot.strategies.noActive": "📋 当前没有激活的策略。",
    "backend.bot.strategies.title": "📋 **交易策略列表**",
    "backend.bot.strategies.summary": "共 {total} 个策略，已激活 {active} 个",
    "backend.bot.strategies.hint": "💡 使用 `/ask <股票代码> <策略名>` 指定策略分析",
    "backend.bot.strategies.failed": "⚠️ 获取策略列表失败: {error}",
    # ── 问股命令 ──
    "backend.bot.ask.invalidCode": "无效的股票代码: {code}（A股6位数字 / 港股HK+5位数字 / 美股1-5个字母）",
    "backend.bot.ask.missingCode": "请输入股票代码。用法: /ask <股票代码[,代码2,...]> [技能名称]",
    "backend.bot.ask.tooManyCodes": "一次最多分析 5 只股票",
    "backend.bot.ask.agentModeDisabled": "⚠️ Agent 模式未开启，无法使用问股功能。\n请在配置中设置 `AGENT_MODE=true`。",
    "backend.bot.ask.analysisFailed": "⚠️ 分析失败: {error}",
    "backend.bot.ask.error": "⚠️ 问股执行出错: {error}",
    "backend.bot.ask.timeout": "分析超时",
    "backend.bot.ask.failureNote": "[分析失败] {error}",
    "backend.bot.ask.multiTitle": "📊 **多股对比分析** | 技能: {skill_name}",
}

_cache_lock = threading.RLock()
_cached_entries: Dict[str, Dict[str, str]] = {}
_cached_version: Optional[int] = None
_cache_seeded = False
_cache_checked_at = 0.0


def reset_backend_copy_cache() -> None:
    """Drop the in-process override cache (used by tests and manual reloads)."""
    global _cached_entries, _cached_version, _cache_seeded, _cache_checked_at
    with _cache_lock:
        _cached_entries = {}
        _cached_version = None
        _cache_seeded = False
        _cache_checked_at = 0.0


def backend_copy(key: str, **params: Any) -> str:
    """Resolve one backend copy key and fill ``{name}`` placeholders.

    Missing parameters keep the placeholder untouched; unknown keys fall back
    to the key itself. No failure is ever raised to the caller.
    """
    key_text = str(key or "")
    try:
        template = _lookup(key_text)
    except Exception as exc:  # pragma: no cover - defensive, cache already guards  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.warning("后端文案解析失败，使用默认文案: %s", exc)
        template = BACKEND_COPY_DEFAULTS.get(key_text, key_text)
    return _render(template, params)


def backend_copy_group(key: str) -> str:
    """Derive the settings-page group from a backend copy key."""
    if key.startswith("backend.notify."):
        return "notify"
    if key.startswith("backend.bot."):
        return "bot"
    return "other"


def build_backend_copy_catalog(
    entries: Optional[Mapping[str, Mapping[str, str]]] = None,
) -> List[Dict[str, Any]]:
    """Build the catalog payload consumed by ``GET /api/v1/ui-text/catalog``."""
    override_entries = entries or {}
    items: List[Dict[str, Any]] = []
    for key in sorted(BACKEND_COPY_DEFAULTS):
        zh_values = override_entries.get("zh") or {}
        en_values = override_entries.get("en") or {}
        items.append(
            {
                "key": key,
                "group": backend_copy_group(key),
                "default_text": BACKEND_COPY_DEFAULTS[key],
                "override": {
                    "zh": str(zh_values.get(key) or ""),
                    "en": str(en_values.get(key) or ""),
                },
            }
        )
    return items


def _lookup(key: str) -> str:
    language = _resolve_language()
    entries = _load_overrides()
    for candidate in (
        entries.get(language, {}).get(key),
        entries.get("zh", {}).get(key),
    ):
        if candidate:
            return candidate
    default = BACKEND_COPY_DEFAULTS.get(key)
    return default if default is not None else key


def _resolve_language() -> str:
    try:
        raw = os.getenv("REPORT_LANGUAGE")
        if not raw:
            from src.config import get_config

            raw = getattr(get_config(), "report_language", None)
        return normalize_report_language(raw, default="zh")
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug("语言检测失败（默认 zh）")
        return "zh"


def _load_overrides() -> Dict[str, Dict[str, str]]:
    """Return cached overrides, re-reading at most once every 5 seconds."""
    global _cached_entries, _cached_version, _cache_seeded, _cache_checked_at

    now = time.monotonic()
    with _cache_lock:
        if _cache_seeded and (now - _cache_checked_at) < CACHE_TTL_SECONDS:
            return _cached_entries

        try:
            from src.services.ui_text_store import UITextStore

            bundle = UITextStore().get_bundle()
            version = bundle.get("version") if isinstance(bundle, dict) else None
            if not _cache_seeded or version != _cached_version:
                entries = bundle.get("entries") if isinstance(bundle, dict) else None
                _cached_entries = _normalize_entries(entries)
                _cached_version = version if isinstance(version, int) else None
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            # 文案覆盖是增强能力：读不到就继续用当前缓存 / 默认文案，绝不打断主流程。
            logger.warning("后端文案覆盖值读取失败，继续使用默认文案: %s", exc)
        finally:
            _cache_seeded = True
            _cache_checked_at = time.monotonic()

        return _cached_entries


def _normalize_entries(entries: Any) -> Dict[str, Dict[str, str]]:
    normalized: Dict[str, Dict[str, str]] = {language: {} for language in SUPPORTED_OVERRIDE_LANGUAGES}
    if not isinstance(entries, dict):
        return normalized
    for language in SUPPORTED_OVERRIDE_LANGUAGES:
        values = entries.get(language)
        if not isinstance(values, dict):
            continue
        normalized[language] = {
            str(key): str(text)
            for key, text in values.items()
            if isinstance(text, str) and text != ""
        }
    return normalized


def _render(template: str, params: Mapping[str, Any]) -> str:
    rendered = str(template or "")
    for name, value in params.items():
        rendered = rendered.replace("{" + str(name) + "}", str(value))
    return rendered
