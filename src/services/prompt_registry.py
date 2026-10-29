# -*- coding: utf-8 -*-
"""LLM prompt 与报告模板的注册表 / 覆盖值 / 版本历史。

默认内容永远来自代码常量或 ``templates/`` 下的事实源文件，本模块只保存后台
改写的 override，避免「提示词文本两份真源」漂移。读取覆盖值时进程内最多每
5 秒探测一次数据库；任何读库异常都会回退默认内容，不影响主流程。
"""

from __future__ import annotations

import calendar
import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy import delete, select

from src.storage import DatabaseManager, PromptOverride, PromptVersion

logger = logging.getLogger(__name__)

MAX_CONTENT_LENGTH = 40000
MAX_VERSIONS_PER_PROMPT = 50
CACHE_TTL_SECONDS = 5.0

#: 市场阶段段落覆盖值的最长有效期（天）。默认段落由代码按时段动态生成，覆盖值
#: 一旦内嵌日期超过该值，继续注入会把过期时段当成当前时段。
MARKET_PHASE_MAX_AGE_DAYS = 7

#: 覆盖内容里的绝对日期字面量。只识别年份在前的写法（`2026-10-29` / `2026/10/29`
#: / `2026.10.29` / `2026年10月29日` / `2026年10月29号` / `20261029` / 月份级 `2026.10`），
#: 避免 `10/1/2026` 这类日 / 月顺序歧义被解析成错误日期；`29/10/2026` 等日 / 月在前的
#: 写法只做识别提示，不参与过期计算。8 位纯数字必须自身是合法 `YYYYMMDD` 且不与
#: 其它数字相邻，避免把成交量、随机编号当成日期。月份级只接受 `YYYY.M` 点号写法，
#: 并按该月最后一天判断时效，避免月初写入就立刻过期。
_ABSOLUTE_DATE_PATTERN = re.compile(
    r"\d{4}-\d{2}-\d{2}"
    r"|\d{4}/\d{1,2}/\d{1,2}"
    r"|\d{4}\.\d{1,2}\.\d{1,2}"
    r"|\d{4}年\d{1,2}月\d{1,2}[日号]"
    r"|\d{1,2}/\d{1,2}/\d{4}"
    r"|(?<!\d)\d{8}(?!\d)"
    r"|(?<![\d.])\d{4}\.(?:0?[1-9]|1[0-2])(?![\d.])"
)
_DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y年%m月%d日", "%Y年%m月%d号", "%Y%m%d")
_MONTH_TOKEN_PATTERN = re.compile(r"(\d{4})\.(\d{1,2})")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

_OVERRIDE_CACHE: Dict[str, Tuple[float, Optional[Tuple[str, Optional[str]]]]] = {}
_CACHE_LOCK = threading.RLock()
# 写操作串行化：「读取当前 override → 写版本快照」需要同一临界区。
_WRITE_LOCK = threading.RLock()


class PromptValidationError(ValueError):
    """Raised when prompt content fails validation."""

    def __init__(self, errors: List[str], warnings: Optional[List[str]] = None):
        super().__init__("; ".join(errors) or "prompt content is invalid")
        self.errors = list(errors)
        self.warnings = list(warnings or [])


class PromptVersionNotFoundError(LookupError):
    """Raised when a prompt version id does not exist."""


@dataclass(frozen=True)
class PromptDefinition:
    """One editable prompt or report template."""

    id: str
    kind: str  # "prompt" | "template"
    group: str
    title: str
    description: str
    source_path: str
    variables: Tuple[str, ...]
    default_loader: Callable[[], str]


@dataclass(frozen=True)
class FreshnessPolicy:
    """时效性策略：覆盖内容内嵌绝对日期，超过 ``max_age_days`` 后自动失效。"""

    max_age_days: int


#: 只有内容会随行情 / 时段变化的 id 才需要时效性校验；其余 prompt 与模板不参与。
FRESHNESS_POLICIES: Dict[str, FreshnessPolicy] = {
    "prompt.market.phase": FreshnessPolicy(max_age_days=MARKET_PHASE_MAX_AGE_DAYS),
}


# ----------------------------------------------------------------------------
# 默认内容来源
# ----------------------------------------------------------------------------
def _read_template_source(relative_path: str) -> str:
    """Read one report template from disk; missing file yields empty content."""
    path = _PROJECT_ROOT / relative_path
    try:
        return path.read_text(encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - 模板缺失时由调用方回退
        logger.warning("读取报告模板失败 %s: %s", relative_path, exc)
        return ""


def _agent_system_prompt() -> str:
    from src.agent.executor import AGENT_SYSTEM_PROMPT

    return AGENT_SYSTEM_PROMPT


def _chat_system_prompt() -> str:
    from src.agent.executor import CHAT_SYSTEM_PROMPT

    return CHAT_SYSTEM_PROMPT


def _chat_summary_prompt() -> str:
    from src.agent.chat_context import SUMMARY_SYSTEM_PROMPT

    return SUMMARY_SYSTEM_PROMPT


def _image_extract_prompt() -> str:
    from src.services.image_stock_extractor import EXTRACT_PROMPT

    return EXTRACT_PROMPT


def _news_ocr_prompt() -> str:
    from src.stock_platform.news_capture import OCR_PROMPT

    return OCR_PROMPT


def _market_phase_prompt() -> str:
    """市场阶段段落默认由代码按语言 / 阶段动态生成，这里给出可编辑的示例默认值。"""
    from src.market_phase_prompt import format_market_phase_prompt_section

    return format_market_phase_prompt_section(
        {
            "phase": "intraday",
            "market": "A股",
            "market_local_time": "2026-01-01 10:30",
            "effective_daily_bar_date": "2025-12-31",
            "is_partial_bar": True,
        },
        report_language="zh",
    )


PROMPT_DEFINITIONS: Dict[str, PromptDefinition] = {
    "prompt.agent.system": PromptDefinition(
        id="prompt.agent.system",
        kind="prompt",
        group="agent",
        title="Agent 分析系统提示词",
        description="执行股票分析任务时的系统提示词模板，支持 {market_role} 等变量。",
        source_path="src/agent/executor.py::AGENT_SYSTEM_PROMPT",
        variables=(
            "market_role",
            "market_guidelines",
            "default_skill_policy_section",
            "skills_section",
            "language_section",
        ),
        default_loader=_agent_system_prompt,
    ),
    "prompt.chat.system": PromptDefinition(
        id="prompt.chat.system",
        kind="prompt",
        group="agent",
        title="Agent 问答系统提示词",
        description="自由问答（chat）场景的系统提示词模板，支持 {market_role} 等变量。",
        source_path="src/agent/executor.py::CHAT_SYSTEM_PROMPT",
        variables=(
            "market_role",
            "market_guidelines",
            "default_skill_policy_section",
            "skills_section",
            "language_section",
        ),
        default_loader=_chat_system_prompt,
    ),
    "prompt.chat.summary": PromptDefinition(
        id="prompt.chat.summary",
        kind="prompt",
        group="agent",
        title="会话摘要系统提示词",
        description="长对话压缩摘要的系统提示词，不含模板变量。",
        source_path="src/agent/chat_context.py::SUMMARY_SYSTEM_PROMPT",
        variables=(),
        default_loader=_chat_summary_prompt,
    ),
    "prompt.image.extract": PromptDefinition(
        id="prompt.image.extract",
        kind="prompt",
        group="vision",
        title="截图股票提取提示词",
        description="视觉模型从股票截图提取代码 / 名称的提示词，不含模板变量。",
        source_path="src/services/image_stock_extractor.py::EXTRACT_PROMPT",
        variables=(),
        default_loader=_image_extract_prompt,
    ),
    "prompt.news.ocr": PromptDefinition(
        id="prompt.news.ocr",
        kind="prompt",
        group="vision",
        title="资讯截图 OCR 提示词",
        description="资讯截图转文字时给视觉模型的提示词，不含模板变量。",
        source_path="src/stock_platform/news_capture.py::OCR_PROMPT",
        variables=(),
        default_loader=_news_ocr_prompt,
    ),
    "prompt.market.phase": PromptDefinition(
        id="prompt.market.phase",
        kind="prompt",
        group="market",
        title="市场阶段上下文段落",
        description="注入分析提示词的市场阶段段落；覆盖后整段替换默认动态生成内容。",
        source_path="src/market_phase_prompt.py::format_market_phase_prompt_section",
        variables=(),
        default_loader=_market_phase_prompt,
    ),
    "template.report.markdown": PromptDefinition(
        id="template.report.markdown",
        kind="template",
        group="report",
        title="Markdown 报告模板",
        description="完整版 Markdown 报告模板（report_markdown.j2）。",
        source_path="templates/report_markdown.j2",
        variables=(
            "report_date",
            "results",
            "enriched",
            "labels",
            "summary_only",
            "buy_count",
            "sell_count",
            "hold_count",
        ),
        default_loader=lambda: _read_template_source("templates/report_markdown.j2"),
    ),
    "template.report.brief": PromptDefinition(
        id="template.report.brief",
        kind="template",
        group="report",
        title="决策简报模板",
        description="简短版决策简报模板（report_brief.j2）。",
        source_path="templates/report_brief.j2",
        variables=(
            "report_date",
            "results",
            "enriched",
            "labels",
            "buy_count",
            "sell_count",
            "hold_count",
        ),
        default_loader=lambda: _read_template_source("templates/report_brief.j2"),
    ),
    "template.report.wechat": PromptDefinition(
        id="template.report.wechat",
        kind="template",
        group="report",
        title="企业微信报告模板",
        description="推送企业微信的紧凑版报告模板（report_wechat.j2）。",
        source_path="templates/report_wechat.j2",
        variables=(
            "report_date",
            "results",
            "enriched",
            "labels",
            "summary_only",
            "buy_count",
            "sell_count",
            "hold_count",
        ),
        default_loader=lambda: _read_template_source("templates/report_wechat.j2"),
    ),
}

#: 报告模板 id 与模板文件名的对应关系，供报告渲染器使用。
REPORT_TEMPLATE_IDS: Dict[str, str] = {
    "markdown": "template.report.markdown",
    "brief": "template.report.brief",
    "wechat": "template.report.wechat",
}

_SAMPLE_CONTEXT: Dict[str, Any] = {
    "report_date": "2026-01-01",
    "report_timestamp": "2026-01-01 15:00:00",
    "results": [],
    "enriched": [],
    "summary_only": False,
    "buy_count": 0,
    "sell_count": 0,
    "hold_count": 0,
    "labels": {},
    "report_language": "zh",
    "models_used": [],
    "show_llm_model": False,
    "market_status_line": "",
    "escape_md": lambda text: text,
    "clean_sniper": lambda value: value,
    "failed_checks": lambda checklist: [],
    "phase_pack_excerpt": lambda result: "",
    "decision_signal_excerpt": lambda result: "",
    "history_by_code": {},
    "get_chip_unavailable_reason": lambda *args: "",
    "is_chip_structure_unavailable": lambda *args: False,
    "localize_operation_advice": lambda *args: "",
    "localize_trend_prediction": lambda *args: "",
    "localize_chip_health": lambda *args: "",
    "signal_attribution_has_content": lambda *args: False,
    "signal_attribution_weight_items": lambda *args: [],
}


# ----------------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------------
def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


# ----------------------------------------------------------------------------
# 时效性校验
# ----------------------------------------------------------------------------
def _today_local() -> date:
    """Use the process-local date: 「今天」对使用者是自然日，不是 UTC 日界。"""
    return datetime.now().date()


def _parse_month_date(token: str) -> Optional[date]:
    """把月份级 `YYYY.M` 解析为该月最后一天。"""
    match = _MONTH_TOKEN_PATTERN.fullmatch(token)
    if match is None:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        return None
    return date(year, month, calendar.monthrange(year, month)[1])


def _parse_absolute_date(token: str) -> Optional[date]:
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(token, fmt).date()
        except ValueError:
            continue
    return _parse_month_date(token)


def extract_date_tokens(content: str, limit: int = 5) -> List[str]:
    """Return deduped absolute date literals embedded in ``content``.

    8 位纯数字只有在自身是合法 ``YYYYMMDD`` 时才计入；成交量、随机编号等无法
    解析成合法日期的数字按普通文本忽略，不产生时效性提示。
    """
    if not content:
        return []
    tokens: List[str] = []
    for match in _ABSOLUTE_DATE_PATTERN.finditer(content):
        token = match.group(0)
        if token in tokens:
            continue
        if len(token) == 8 and token.isdigit() and _parse_absolute_date(token) is None:
            continue
        tokens.append(token)
        if len(tokens) >= limit:
            break
    return tokens


def evaluate_freshness(prompt_id: str, content: str) -> Dict[str, Any]:
    """Return the freshness state of one override payload.

    未配置时效性策略的 id 返回 ``{"policy": False}``。配置过的 id 以内容中最新的
    绝对日期判断是否过期：不含日期的通用表述视为长期有效，含日期则只在该日期
    之后 ``max_age_days`` 天内有效。
    """
    policy = FRESHNESS_POLICIES.get(str(prompt_id or "").strip())
    if policy is None:
        return {"policy": False}

    tokens = extract_date_tokens(content)
    parsed = [value for value in (_parse_absolute_date(token) for token in tokens) if value is not None]
    latest = max(parsed) if parsed else None
    expires_at = latest + timedelta(days=policy.max_age_days) if latest else None
    is_stale = latest is not None and (_today_local() - latest).days > policy.max_age_days
    return {
        "policy": True,
        "max_age_days": policy.max_age_days,
        "time_bound": bool(tokens),
        "date_tokens": tokens,
        "latest_date": latest.isoformat() if latest else None,
        "expires_at": expires_at.isoformat() if expires_at else None,
        "is_stale": is_stale,
    }


def _require_definition(prompt_id: str) -> PromptDefinition:
    definition = PROMPT_DEFINITIONS.get(str(prompt_id or "").strip())
    if definition is None:
        raise KeyError(f"Unknown prompt id: {prompt_id}")
    return definition


def _load_default(definition: PromptDefinition) -> str:
    try:
        return definition.default_loader() or ""
    except Exception as exc:  # noqa: BLE001 - 默认真源异常不应阻断主流程
        logger.warning("读取 prompt 默认内容失败 %s: %s", definition.id, exc)
        return ""


def _templates_dir() -> Path:
    from src.config import get_config

    configured = Path(get_config().report_templates_dir)
    if configured.is_absolute():
        return configured
    return _PROJECT_ROOT / configured


def _active_db_manager() -> Optional[DatabaseManager]:
    """Return the already-initialized DB manager without creating one.

    import 期或纯离线单测不应因为读取覆盖值而新建数据库；数据库一旦初始化，
    下一次 5 秒窗口内就能读到覆盖值。
    """
    manager = getattr(DatabaseManager, "_instance", None)
    if manager is None or not getattr(manager, "_initialized", False):
        return None
    return manager


def reset_prompt_cache() -> None:
    """Drop the process-local override cache (tests / after bulk imports)."""
    with _CACHE_LOCK:
        _OVERRIDE_CACHE.clear()


# ----------------------------------------------------------------------------
# 读取
# ----------------------------------------------------------------------------
def _read_override_from_db(prompt_id: str) -> Optional[Tuple[str, Optional[str]]]:
    manager = _active_db_manager()
    if manager is None:
        return None
    try:
        with manager.get_session() as session:
            row = session.execute(
                select(PromptOverride).where(PromptOverride.prompt_id == prompt_id)
            ).scalar_one_or_none()
            if row is None:
                return None
            return row.content, row.updated_at
    except Exception as exc:  # noqa: BLE001 - 读库异常一律回退默认
        logger.warning("读取 prompt 覆盖值失败 %s: %s", prompt_id, exc)
        return None


def get_override_content(prompt_id: str) -> Optional[str]:
    """Return the effective DB override (``None`` when unset or expired).

    命中时效性策略的 id（目前只有 ``prompt.market.phase``）在内容最新日期超过
    ``max_age_days`` 后返回 ``None``，调用方据此回退动态生成的默认内容。
    """
    _require_definition(prompt_id)
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _OVERRIDE_CACHE.get(prompt_id)
        cached_fresh = cached is not None and now - cached[0] < CACHE_TTL_SECONDS
        record = cached[1] if cached_fresh else None
    if not cached_fresh:
        record = _read_override_from_db(prompt_id)
        with _CACHE_LOCK:
            _OVERRIDE_CACHE[prompt_id] = (now, record)
    if record is None:
        return None

    content = record[0]
    freshness = evaluate_freshness(prompt_id, content)
    if freshness.get("is_stale"):
        logger.warning(
            "prompt 覆盖值已过期，回退默认内容: id=%s latest_date=%s max_age_days=%s",
            prompt_id,
            freshness.get("latest_date"),
            freshness.get("max_age_days"),
        )
        return None
    return content


def resolve_prompt(prompt_id: str) -> str:
    """Return the effective prompt / template content.

    Raises ``KeyError`` only for unknown ids; DB errors fall back to defaults.
    """
    definition = _require_definition(prompt_id)
    override = get_override_content(prompt_id)
    if override is not None:
        return override
    return _load_default(definition)


def _read_overrides_snapshot() -> Dict[str, Dict[str, Any]]:
    manager = _active_db_manager()
    if manager is None:
        return {}
    try:
        with manager.get_session() as session:
            rows = session.execute(select(PromptOverride)).scalars().all()
            return {
                row.prompt_id: {
                    "content": row.content,
                    "updated_at": row.updated_at,
                    "updated_by": row.updated_by,
                }
                for row in rows
            }
    except Exception as exc:  # noqa: BLE001 - 目录读取失败时只展示默认内容
        logger.warning("读取 prompt 覆盖目录失败: %s", exc)
        return {}


def _catalog_item(definition: PromptDefinition, override: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    override_content = (override or {}).get("content")
    return {
        "id": definition.id,
        "kind": definition.kind,
        "group": definition.group,
        "title": definition.title,
        "description": definition.description,
        "source_path": definition.source_path,
        "variables": list(definition.variables),
        "default_content": _load_default(definition),
        "override_content": override_content,
        "updated_at": (override or {}).get("updated_at"),
        "updated_by": (override or {}).get("updated_by"),
        "freshness": evaluate_freshness(definition.id, override_content or ""),
    }


def get_catalog() -> List[Dict[str, Any]]:
    """Return metadata, defaults and current overrides for every prompt id."""
    overrides = _read_overrides_snapshot()
    return [
        _catalog_item(definition, overrides.get(definition.id))
        for definition in PROMPT_DEFINITIONS.values()
    ]


def get_prompt(prompt_id: str) -> Dict[str, Any]:
    """Return one catalog item."""
    definition = _require_definition(prompt_id)
    override = _read_overrides_snapshot().get(definition.id)
    return _catalog_item(definition, override)


# ----------------------------------------------------------------------------
# 校验 / 预览
# ----------------------------------------------------------------------------
def _jinja_environment(content_map: Dict[str, str]):
    from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader

    templates_dir = _templates_dir()
    loaders = [DictLoader(content_map)]
    if templates_dir.exists():
        loaders.append(FileSystemLoader(str(templates_dir)))
    return Environment(loader=ChoiceLoader(loaders), autoescape=False)


def validate_content(
    definition: PromptDefinition,
    content: str,
) -> Tuple[bool, List[str], List[str]]:
    """Validate one prompt / template payload -> (ok, errors, warnings)."""
    errors: List[str] = []
    warnings: List[str] = []

    if not isinstance(content, str) or not content.strip():
        return False, ["内容不能为空"], warnings
    if len(content) > MAX_CONTENT_LENGTH:
        errors.append(f"内容长度超过上限 {MAX_CONTENT_LENGTH} 字符")

    if definition.kind == "template":
        try:
            from jinja2 import Environment

            Environment().parse(content)
        except Exception as exc:  # noqa: BLE001 - 语法错误转成可读错误项
            errors.append(f"Jinja2 语法错误: {exc}")

    for variable in definition.variables:
        if variable not in content:
            errors.append(f"缺少必需变量: {variable}")

    if definition.kind == "prompt" and definition.variables:
        sample = {variable: "" for variable in definition.variables}
        try:
            content.format(**sample)
        except Exception as exc:  # noqa: BLE001 - 花括号不成对会让运行时格式化失败
            errors.append(f"格式化失败（字面花括号需写成 {{{{ }}}}）: {exc}")

    default = _load_default(definition)
    if default and _content_hash(content) == _content_hash(default):
        warnings.append("内容与默认文本一致，无需覆盖")

    freshness = evaluate_freshness(definition.id, content)
    if freshness.get("policy"):
        if freshness.get("is_stale"):
            errors.append(
                f"内容最新日期 {freshness.get('latest_date')} 已超过 {freshness['max_age_days']} 天，"
                "保存后会被判定为过期并回退默认动态段落；请改用不含日期的通用表述，或填入当前最新数据"
            )
        elif freshness.get("time_bound"):
            tokens = freshness.get("date_tokens") or []
            if freshness.get("latest_date"):
                warnings.append(
                    f"内容包含具体日期（{'、'.join(tokens)}）；最多保留 {freshness['max_age_days']} 天，"
                    f"超期后运行时会自动回退默认动态段落（{freshness.get('expires_at')}）"
                )
            else:
                warnings.append(
                    f"识别到日期（{'、'.join(tokens)}）但无法判断时效，请改用 "
                    "YYYY-MM-DD / YYYY.MM.DD / YYYY年M月D日 等年份在前的写法"
                )

    return not errors, errors, warnings


def preview(prompt_id: str, content: str) -> Dict[str, Any]:
    """Validate and (for templates) render one candidate payload."""
    definition = _require_definition(prompt_id)
    ok, errors, warnings = validate_content(definition, content)
    rendered = content if ok else ""
    if definition.kind == "template" and ok:
        try:
            env = _jinja_environment({f"report_{definition.id.rsplit('.', 1)[-1]}.j2": content})
            template = env.from_string(content)
            rendered = template.render(**_SAMPLE_CONTEXT)
        except Exception as exc:  # noqa: BLE001 - 渲染异常作为 errors 返回
            errors.append(f"渲染失败: {exc}")
            rendered = ""
    return {"rendered": rendered, "errors": errors, "warnings": warnings}


# ----------------------------------------------------------------------------
# 写入
# ----------------------------------------------------------------------------
def _record_version(
    session,
    prompt_id: str,
    content: str,
    content_hash: str,
    *,
    operator: Optional[str],
    summary: Optional[str],
    action: str,
) -> int:
    session.flush()
    row = PromptVersion(
        prompt_id=prompt_id,
        content=content,
        content_hash=content_hash,
        created_at=_utc_now_iso(),
        operator=operator,
        summary=summary,
        action=action,
    )
    session.add(row)
    session.flush()

    keep_ids = session.execute(
        select(PromptVersion.id)
        .where(PromptVersion.prompt_id == prompt_id)
        .order_by(PromptVersion.id.desc())
        .limit(MAX_VERSIONS_PER_PROMPT)
    ).scalars().all()
    if keep_ids:
        session.execute(
            delete(PromptVersion).where(
                PromptVersion.prompt_id == prompt_id,
                PromptVersion.id.notin_(list(keep_ids)),
            )
        )
    return int(row.id)


def _upsert_override(session, prompt_id: str, content: str, operator: Optional[str], now: str) -> None:
    row = session.execute(
        select(PromptOverride).where(PromptOverride.prompt_id == prompt_id)
    ).scalar_one_or_none()
    content_hash = _content_hash(content)
    if row is None:
        session.add(
            PromptOverride(
                prompt_id=prompt_id,
                content=content,
                content_hash=content_hash,
                updated_at=now,
                updated_by=operator,
            )
        )
    else:
        row.content = content
        row.content_hash = content_hash
        row.updated_at = now
        row.updated_by = operator


def save_override(
    prompt_id: str,
    content: str,
    operator: Optional[str] = None,
) -> Dict[str, Any]:
    """Save one override; an empty ``content`` resets back to the default."""
    definition = _require_definition(prompt_id)
    if not isinstance(content, str):
        raise PromptValidationError(["content must be a string"])
    if content.strip() == "":
        return reset_override(prompt_id, operator=operator)

    ok, errors, warnings = validate_content(definition, content)
    if not ok:
        raise PromptValidationError(errors, warnings)

    manager = _active_db_manager()
    if manager is None:
        manager = DatabaseManager.get_instance()

    with _WRITE_LOCK:
        with manager.session_scope() as session:
            now = _utc_now_iso()
            _upsert_override(session, definition.id, content, operator, now)
            version = _record_version(
                session,
                definition.id,
                content,
                _content_hash(content),
                operator=operator,
                summary=f"Save {definition.id}",
                action="save",
            )
    reset_prompt_cache()
    return {"version": version, "warnings": warnings}


def reset_override(prompt_id: str, operator: Optional[str] = None) -> Dict[str, Any]:
    """Delete one override and record a reset snapshot."""
    definition = _require_definition(prompt_id)
    manager = _active_db_manager()
    if manager is None:
        manager = DatabaseManager.get_instance()

    default = _load_default(definition)
    with _WRITE_LOCK:
        with manager.session_scope() as session:
            session.execute(delete(PromptOverride).where(PromptOverride.prompt_id == definition.id))
            version = _record_version(
                session,
                definition.id,
                default,
                _content_hash(default),
                operator=operator,
                summary=f"Reset {definition.id}",
                action="reset",
            )
    reset_prompt_cache()
    return {"version": version}


def restore_version(
    prompt_id: str,
    version_id: int,
    operator: Optional[str] = None,
) -> Dict[str, Any]:
    """Restore one snapshot; content equal to the default clears the override."""
    definition = _require_definition(prompt_id)
    manager = _active_db_manager()
    if manager is None:
        manager = DatabaseManager.get_instance()

    default_hash = _content_hash(_load_default(definition))
    with _WRITE_LOCK:
        with manager.session_scope() as session:
            source = session.get(PromptVersion, int(version_id))
            if source is None or source.prompt_id != definition.id:
                raise PromptVersionNotFoundError(str(version_id))
            now = _utc_now_iso()
            if _content_hash(source.content) == default_hash:
                session.execute(
                    delete(PromptOverride).where(PromptOverride.prompt_id == definition.id)
                )
                content = _load_default(definition)
            else:
                _upsert_override(session, definition.id, source.content, operator, now)
                content = source.content
            version = _record_version(
                session,
                definition.id,
                content,
                _content_hash(content),
                operator=operator,
                summary=f"Restore from version {int(version_id)}",
                action="restore",
            )
    reset_prompt_cache()
    return {"version": version, "source_version": int(version_id)}


def list_versions(prompt_id: str) -> List[Dict[str, Any]]:
    """Return recent snapshots for one prompt, newest first."""
    definition = _require_definition(prompt_id)
    manager = _active_db_manager()
    if manager is None:
        return []

    default_hash = _content_hash(_load_default(definition))
    try:
        with manager.get_session() as session:
            rows = session.execute(
                select(PromptVersion)
                .where(PromptVersion.prompt_id == definition.id)
                .order_by(PromptVersion.id.desc())
                .limit(MAX_VERSIONS_PER_PROMPT)
            ).scalars().all()
            return [
                {
                    "id": int(row.id),
                    "created_at": row.created_at,
                    "operator": row.operator,
                    "summary": row.summary,
                    "action": row.action,
                    "changed": (row.content_hash or _content_hash(row.content)) != default_hash,
                }
                for row in rows
            ]
    except Exception as exc:  # noqa: BLE001 - 版本列表读取失败时返回空列表
        logger.warning("读取 prompt 版本列表失败 %s: %s", prompt_id, exc)
        return []
