# -*- coding: utf-8 -*-
"""全站爬虫运行配置。

配置优先级：显式构造参数 > 环境变量（``DSA_SITE_CRAWLER_*``）> 代码默认值。
所有参数都不要求外部配置即可运行，开启浏览器渲染或 LLM 只是增强能力。
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 DSA-SiteCrawler/1.0"
)
DEFAULT_OUTPUT_DIR_NAME = "crawler_runs"

_NAVIGATION_MODES = {"http", "browser"}
_LLM_MODES = {"off", "auto", "full"}


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(str(os.getenv(name) or "").strip())
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(str(os.getenv(name) or "").strip())
    except (TypeError, ValueError):
        return default


def _env_list(name: str) -> List[str]:
    raw = os.getenv(name) or ""
    return [item.strip() for item in raw.split(",") if item.strip()]


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


@dataclass
class CrawlConfig:
    """一次全站抓取的全部可调参数。"""

    start_url: str
    max_pages: int = 200
    max_depth: int = 4
    request_interval: float = 1.0
    request_jitter: float = 0.3
    timeout: float = 20.0
    max_retries: int = 3
    retry_backoff: float = 0.8
    respect_robots: bool = True
    follow_sitemaps: bool = True
    same_site_only: bool = True
    allow_subdomains: bool = True
    navigation_mode: str = "http"
    browser_scroll_steps: int = 3
    browser_max_clicks: int = 5
    max_pagination_pages: int = 20
    include_patterns: List[str] = field(default_factory=list)
    exclude_patterns: List[str] = field(default_factory=list)
    user_agent: str = DEFAULT_USER_AGENT
    llm_mode: str = "auto"
    llm_max_pages: int = 30
    llm_model: str = ""
    llm_timeout: float = 60.0
    inline_html: bool = True
    max_html_bytes: int = 5_000_000
    output_dir: str = ""

    def __post_init__(self) -> None:
        self.start_url = str(self.start_url or "").strip()
        self.navigation_mode = str(self.navigation_mode or "http").strip().lower()
        self.llm_mode = str(self.llm_mode or "auto").strip().lower()
        if self.navigation_mode not in _NAVIGATION_MODES:
            raise ValueError(f"navigation_mode 仅支持 {sorted(_NAVIGATION_MODES)}，收到 {self.navigation_mode!r}")
        if self.llm_mode not in _LLM_MODES:
            raise ValueError(f"llm_mode 仅支持 {sorted(_LLM_MODES)}，收到 {self.llm_mode!r}")
        if self.max_pages < 1:
            raise ValueError("max_pages 必须 >= 1")
        if self.max_depth < 0:
            raise ValueError("max_depth 必须 >= 0")
        if self.request_interval < 0 or self.request_jitter < 0:
            raise ValueError("request_interval / request_jitter 不能为负")
        if self.timeout <= 0:
            raise ValueError("timeout 必须 > 0")
        if self.max_retries < 0:
            raise ValueError("max_retries 不能为负")
        if self.max_pagination_pages < 1:
            raise ValueError("max_pagination_pages 必须 >= 1")

    @property
    def output_path(self) -> Path:
        if self.output_dir:
            return Path(self.output_dir)
        env_dir = os.getenv("DSA_SITE_CRAWLER_OUTPUT_DIR")
        if env_dir:
            return Path(env_dir)
        return _repo_root() / "data" / DEFAULT_OUTPUT_DIR_NAME

    def validate(self) -> None:
        """完成字段校验后，再校验启动 URL。"""
        from .urls import normalize_url

        normalized = normalize_url(self.start_url)
        if not normalized:
            raise ValueError(f"start_url 不是有效的 http(s) 地址: {self.start_url!r}")
        self.start_url = normalized

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["output_dir"] = str(self.output_path)
        return data

    @classmethod
    def from_env(cls, start_url: str, **overrides: Any) -> "CrawlConfig":
        """用环境变量构建配置，再叠加调用方显式覆盖值。"""
        values: Dict[str, Any] = {
            "start_url": start_url,
            "max_pages": _env_int("DSA_SITE_CRAWLER_MAX_PAGES", 200),
            "max_depth": _env_int("DSA_SITE_CRAWLER_MAX_DEPTH", 4),
            "request_interval": _env_float("DSA_SITE_CRAWLER_REQUEST_INTERVAL", 1.0),
            "request_jitter": _env_float("DSA_SITE_CRAWLER_REQUEST_JITTER", 0.3),
            "timeout": _env_float("DSA_SITE_CRAWLER_TIMEOUT", 20.0),
            "max_retries": _env_int("DSA_SITE_CRAWLER_MAX_RETRIES", 3),
            "retry_backoff": _env_float("DSA_SITE_CRAWLER_RETRY_BACKOFF", 0.8),
            "respect_robots": _env_bool("DSA_SITE_CRAWLER_RESPECT_ROBOTS", True),
            "follow_sitemaps": _env_bool("DSA_SITE_CRAWLER_FOLLOW_SITEMAPS", True),
            "same_site_only": _env_bool("DSA_SITE_CRAWLER_SAME_SITE_ONLY", True),
            "allow_subdomains": _env_bool("DSA_SITE_CRAWLER_ALLOW_SUBDOMAINS", True),
            "navigation_mode": os.getenv("DSA_SITE_CRAWLER_NAVIGATION_MODE", "http"),
            "browser_scroll_steps": _env_int("DSA_SITE_CRAWLER_BROWSER_SCROLL_STEPS", 3),
            "browser_max_clicks": _env_int("DSA_SITE_CRAWLER_BROWSER_MAX_CLICKS", 5),
            "max_pagination_pages": _env_int("DSA_SITE_CRAWLER_MAX_PAGINATION_PAGES", 20),
            "include_patterns": _env_list("DSA_SITE_CRAWLER_INCLUDE_PATTERNS"),
            "exclude_patterns": _env_list("DSA_SITE_CRAWLER_EXCLUDE_PATTERNS"),
            "user_agent": os.getenv("DSA_SITE_CRAWLER_USER_AGENT") or DEFAULT_USER_AGENT,
            "llm_mode": os.getenv("DSA_SITE_CRAWLER_LLM_MODE", "auto"),
            "llm_max_pages": _env_int("DSA_SITE_CRAWLER_LLM_MAX_PAGES", 30),
            "llm_model": os.getenv("DSA_SITE_CRAWLER_LLM_MODEL", ""),
            "llm_timeout": _env_float("DSA_SITE_CRAWLER_LLM_TIMEOUT", 60.0),
            "inline_html": _env_bool("DSA_SITE_CRAWLER_INLINE_HTML", True),
            "max_html_bytes": _env_int("DSA_SITE_CRAWLER_MAX_HTML_BYTES", 5_000_000),
            "output_dir": os.getenv("DSA_SITE_CRAWLER_OUTPUT_DIR", ""),
        }
        values.update({key: value for key, value in overrides.items() if value is not None})
        config = cls(**values)
        config.validate()
        return config


def build_config(
    start_url: str,
    *,
    config: Optional[CrawlConfig] = None,
    **overrides: Any,
) -> CrawlConfig:
    """从现有配置复制或从环境变量构建一份新配置。"""
    if config is not None:
        values = asdict(config)
        values.update({key: value for key, value in overrides.items() if value is not None})
        built = CrawlConfig(**values)
        built.validate()
        return built
    return CrawlConfig.from_env(start_url, **overrides)
