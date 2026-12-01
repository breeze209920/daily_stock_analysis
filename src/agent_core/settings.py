"""
全局配置管理（agent_core 子系统配置，审计 M19d 边界说明）

所有 Manager 在初始化时必须从此处读取配置。
使用 Pydantic Settings 实现环境变量自动绑定。

边界（M19d）：
- 本模块是 **agent_core 子系统**（多节点进程：web/data_sync/inference/listener/mcp）
  的环境绑定配置，服务对象是各 Manager/Node。
- 应用全局配置读取走 `src.config.get_config()`（主通道，141 处引用）；
  两者不宜混用：全局业务开关/阈值在主通道，子系统连接与节点参数在此。
- 子配置经 lru_cache 缓存（`_get_*_settings`）；`.env` 热重载后必须调用
  `reset_settings_cache()` 失效缓存，否则 Manager 读到旧值（M19b）。
- 结构化调优参数（collector/report 等深层配置）走
  `src.agent_core.legacy_config.config_manager`（YAML: agent_config/*.yaml），
  与本模块无缓存联动（YAML 非热重载对象）。

环境变量命名规则:
  - Redis: REDIS_HOST, REDIS_PORT, REDIS_PASSWORD, ...
  - MongoDB: MONGO_HOST, MONGO_PORT, MONGO_USERNAME, ...
  - Milvus: MILVUS_HOST, MILVUS_PORT, ...
  - Tushare: TUSHARE_TOKEN, TUSHARE_RATE_LIMIT, ...
  - LLM: LLM_PROVIDER, LLM_API_KEY, LLM_MODEL_NAME, ...
  - Node: NODE_TYPE, NODE_ID, ...
  - 通用: DEBUG, JWT_SECRET, ...

使用方式:
  from src.agent_core.settings import settings
  
  redis_url = settings.redis.url
  mongo_db = settings.mongo.database
"""

from functools import lru_cache
from typing import Literal, Optional

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.agent_core.jwt_secret import (
    jwt_secret_problem,
    load_or_create_jwt_secret,
)

# ==================== 子配置类 ====================
# 每个子配置类独立读取对应前缀的环境变量


class RedisSettings(BaseSettings):
    """Redis 配置
    
    环境变量: REDIS_HOST, REDIS_PORT, REDIS_PASSWORD, REDIS_DB, ...
    """
    model_config = SettingsConfigDict(
        env_prefix="REDIS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "sex-mall-redis"
    port: int = 6379
    password: Optional[SecretStr] = None
    db: int = 0
    max_connections: int = 100  # 连接池大小

    # 队列名称
    task_queue: str = "agent:tasks"
    result_channel_prefix: str = "agent:results"
    node_registry_prefix: str = "agent:nodes"

    @property
    def url(self) -> str:
        pwd = self.password.get_secret_value() if self.password else None
        auth = f":{pwd}@" if pwd else ""
        return f"redis://{auth}{self.host}:{self.port}/{self.db}"


class MongoSettings(BaseSettings):
    """MongoDB 配置
    
    环境变量: MONGO_HOST, MONGO_PORT, MONGO_USERNAME, MONGO_PASSWORD, ...
    """
    model_config = SettingsConfigDict(
        env_prefix="MONGO_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "dsa-mongo"
    port: int = 27017
    username: Optional[str] = None
    password: Optional[SecretStr] = None
    database: str = "stock_agent"
    auth_source: str = "admin"
    max_pool_size: int = 50
    # Mongo 不可用时应快速失败并走降级路径；默认 30s 会让每个读请求级联等待。
    server_selection_timeout_ms: int = 3000

    @property
    def url(self) -> str:
        if self.username and self.password:
            pwd = self.password.get_secret_value()
            return f"mongodb://{self.username}:{pwd}@{self.host}:{self.port}/{self.database}?authSource={self.auth_source}"
        return f"mongodb://{self.host}:{self.port}/{self.database}"


class MilvusSettings(BaseSettings):
    """Milvus 向量数据库配置
    
    环境变量: MILVUS_HOST, MILVUS_PORT, MILVUS_USER, MILVUS_PASSWORD, ...
    """
    model_config = SettingsConfigDict(
        env_prefix="MILVUS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "localhost"
    port: int = 19530
    user: Optional[str] = None
    password: Optional[SecretStr] = None

    # Collections
    research_reports_collection: str = "research_reports"
    market_snippets_collection: str = "market_snippets"

    # 向量维度 (与 embedding model 对应)
    embedding_dim: int = 1024


class TushareSettings(BaseSettings):
    """Tushare 数据源配置
    
    环境变量: TUSHARE_TOKEN, TUSHARE_RATE_LIMIT, TUSHARE_BATCH_SIZE
    """
    model_config = SettingsConfigDict(
        env_prefix="TUSHARE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Token (必须配置)
    token: SecretStr = Field(
        default=SecretStr(""),
        description="Tushare Pro API Token"
    )

    # 频率限制 (每分钟请求数)
    rate_limit: int = 200
    # 批量请求大小
    batch_size: int = 100

    @property
    def is_configured(self) -> bool:
        """检查是否已配置 Token"""
        return bool(self.token.get_secret_value())


class LLMSettings(BaseSettings):
    """LLM 模型配置
    
    环境变量: LLM_PROVIDER, LLM_API_KEY, LLM_API_BASE, LLM_MODEL_NAME, ...
    
    模型路由:
    - fast_model: 简单任务 (分类、提取)
    - balanced_model: 一般任务 (摘要、问答)
    - quality_model: 复杂任务 (分析、报告)
    """
    model_config = SettingsConfigDict(
        env_prefix="LLM_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 主模型提供商: openai, deepseek, zhipu, ollama（dashscope 仅保留为可选兼容）
    provider: Literal["openai", "dashscope", "zhipu", "ollama", "deepseek"] = "deepseek"

    # API 配置
    api_key: Optional[SecretStr] = None
    api_base: Optional[str] = None

    # 主模型名称
    model_name: str = "deepseek-chat"
    embedding_model: str = "text-embedding-3-small"

    # 模型路由 (可选，不配置则使用主模型)
    fast_model: Optional[str] = None       # 简单任务用的模型
    balanced_model: Optional[str] = None   # 一般任务用的模型
    quality_model: Optional[str] = None    # 复杂任务用的模型

    # Embedding 单独配置 (可选，如果 provider 不支持 embedding)
    embedding_provider: Optional[Literal["openai", "dashscope", "zhipu", "ollama"]] = None
    embedding_api_key: Optional[SecretStr] = None
    embedding_api_base: Optional[str] = None

    # 备用 Provider 配置 (用于多模型路由)
    openai_api_key: Optional[SecretStr] = None
    openai_api_base: Optional[str] = None
    zhipu_api_key: Optional[SecretStr] = None
    dashscope_api_key: Optional[SecretStr] = None
    ollama_api_base: Optional[str] = None
    ollama_model: Optional[str] = None

    # 模型参数
    temperature: float = 0.7
    max_tokens: int = 4096

    # 并发限制
    max_concurrent_requests: int = 10

    # 缓存配置
    cache_enabled: bool = True
    cache_use_redis: bool = False
    cache_chat_ttl: int = 3600       # Chat 缓存 TTL (秒)
    cache_embedding_ttl: int = 86400  # Embedding 缓存 TTL (秒)

    @property
    def is_configured(self) -> bool:
        """检查是否已配置 API Key"""
        return self.api_key is not None and bool(self.api_key.get_secret_value())


class ObservabilitySettings(BaseSettings):
    """可观测性配置
    
    环境变量: OBS_LOKI_URL, OBS_LOKI_ENABLED, OBS_PHOENIX_ENABLED, ...
    """
    model_config = SettingsConfigDict(
        env_prefix="OBS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Loki 日志
    loki_url: Optional[str] = None
    loki_enabled: bool = False

    # Arize Phoenix 追踪
    phoenix_enabled: bool = False
    phoenix_project: str = "stock-agent"

    # 日志级别
    log_level: str = "INFO"

    # 日志文件配置
    log_to_file: bool = True  # 是否输出到文件
    log_dir: str = "logs"  # 日志目录
    log_max_size_mb: int = 50  # 单个日志文件最大大小 (MB)
    log_backup_count: int = 10  # 保留的日志文件数量


class NodeSettings(BaseSettings):
    """节点配置
    
    环境变量: NODE_TYPE, NODE_ID, NODE_HEARTBEAT_INTERVAL, NODE_TTL
    """
    model_config = SettingsConfigDict(
        env_prefix="NODE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 节点类型: web, data_sync, mcp, inference, listener
    node_type: Literal["web", "data_sync", "mcp", "inference", "listener"] = "web"

    # 节点 ID (自动生成或指定)
    node_id: Optional[str] = None

    # 心跳间隔 (秒)
    heartbeat_interval: int = 10

    # 节点过期时间 (秒)
    node_ttl: int = 30


class RPCSettings(BaseSettings):
    """RPC 配置
    
    环境变量: RPC_WEB_PORT, RPC_INFERENCE_PORT, RPC_LISTENER_PORT, RPC_DATA_SYNC_PORT
    """
    model_config = SettingsConfigDict(
        env_prefix="RPC_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 各节点 RPC 端口
    web_port: int = 50051
    inference_port: int = 50052
    listener_port: int = 50053
    data_sync_port: int = 50054
    mcp_port: int = 50055
    backtest_port: int = 50056

    # RPC 超时 (秒)
    timeout: float = 10.0

    # 重试次数
    max_retries: int = 3


class DataSyncSettings(BaseSettings):
    """数据同步配置
    
    环境变量: SYNC_STOCK_BASIC_SCHEDULE, SYNC_STOCK_DAILY_SCHEDULE, 
             SYNC_INDEX_BASIC_SCHEDULE, SYNC_INDEX_DAILY_SCHEDULE, 
             SYNC_REVIEW_DATA_SCHEDULE, SYNC_THS_SECTOR_SCHEDULE,
             SYNC_NEWS_SCHEDULE, SYNC_MULTI_SOURCE_NEWS_SCHEDULE
    
    使用 cron 表达式格式: 分 时 日 月 周
    示例:
      - "0 9 * * 1-5"   每个工作日 9:00
      - "30 15 * * 1-5" 每个工作日 15:30
      - "0 */2 * * *"   每 2 小时
      - "*/10 * * * *"  每 10 分钟
    """
    model_config = SettingsConfigDict(
        env_prefix="SYNC_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 股票基础信息采集时间 (默认: 每个交易日 9:00)
    stock_basic_schedule: Optional[str] = None

    # 股票日线数据采集时间 (默认: 每个交易日 15:30)
    stock_daily_schedule: Optional[str] = None
    # 注意：这两个字段此前缺失 —— `DailyBasicCollector.schedule` /
    # `FinaIndicatorCollector.schedule` 用 getattr(settings.data_sync, 'daily_basic_schedule', None)
    # 读取，字段不存在时恒为 None，导致 SYNC_DAILY_BASIC_SCHEDULE / SYNC_FINA_INDICATOR_SCHEDULE
    # 这两个写在文档与 .env.example 里的环境变量**从未生效**。
    daily_basic_schedule: Optional[str] = None
    fina_indicator_schedule: Optional[str] = None

    # 指数基础信息采集时间 (默认: 每个交易日 9:00)
    index_basic_schedule: Optional[str] = None

    # 指数日线数据采集时间 (默认: 每个交易日 15:35)
    index_daily_schedule: Optional[str] = None

    # 行业资金流向采集时间 (默认: 每个交易日 16:00)
    moneyflow_industry_schedule: Optional[str] = None

    # 概念板块资金流向采集时间 (默认: 每个交易日 16:05)
    moneyflow_concept_schedule: Optional[str] = None

    # 涨跌停数据采集时间 (默认: 每个交易日 16:10)
    limit_list_schedule: Optional[str] = None

    # 每日统计数据计算时间 (默认: 每个交易日 18:10)
    daily_stats_schedule: Optional[str] = None

    # 每日复盘数据采集时间 (默认: 每个交易日 18:05)
    review_data_schedule: Optional[str] = None

    # 同花顺板块数据采集时间 (默认: 每周六凌晨 2:00)
    ths_sector_schedule: Optional[str] = None

    # 新闻采集时间 (默认: 每 2 小时)
    news_schedule: Optional[str] = None

    # 多源新闻采集检查时间 (默认: 每分钟检查，内部按分组差异化调度)
    multi_source_news_schedule: Optional[str] = None

    # 事件聚类时间 (默认: 每 30 分钟，LLM 深度去重)
    event_clustering_schedule: Optional[str] = None

    # 数据生命周期管理时间 (默认: 每天凌晨 3:00)
    news_lifecycle_schedule: Optional[str] = None


class WebSettings(BaseSettings):
    """Web 服务配置
    
    环境变量: WEB_HOST, WEB_PORT, WEB_WORKERS
    """
    model_config = SettingsConfigDict(
        env_prefix="WEB_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "0.0.0.0"
    port: int = 8000
    workers: int = 1
    reload: bool = False


class ListenerSettings(BaseSettings):
    """Listener 节点配置
    
    环境变量: LISTENER_POLL_INTERVAL, LISTENER_LIMIT_FETCH_TIME, ...
    """
    model_config = SettingsConfigDict(
        env_prefix="LISTENER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 轮询间隔 (秒)
    poll_interval: int = 60

    # 每日涨跌停数据获取时间 (格式: HH:MM)
    limit_fetch_time: str = "09:15"

    # 交易时间配置 (格式: HH:MM-HH:MM)
    morning_session: str = "09:30-11:30"
    afternoon_session: str = "13:00-15:00"

    # 是否在非交易时间静默
    silent_outside_trading: bool = True


class NotificationSettings(BaseSettings):
    """通知配置
    
    环境变量: NOTIFY_WECOM_WEBHOOK, NOTIFY_ENABLED, ...
    """
    model_config = SettingsConfigDict(
        env_prefix="NOTIFY_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 企业微信 Webhook URL
    wecom_webhook: Optional[str] = None

    # 是否启用通知
    enabled: bool = True

    # 消息发送间隔 (秒，防止刷屏)
    min_interval: int = 10

    @property
    def is_configured(self) -> bool:
        """检查是否已配置 Webhook"""
        return bool(self.wecom_webhook)


# ==================== 主配置类 ====================


class Settings(BaseSettings):
    """
    主配置类
    
    从 .env 文件或环境变量读取配置。
    
    使用示例:
        from src.agent_core.settings import settings
        
        # 访问配置
        debug = settings.debug
        redis_host = settings.redis.host
        tushare_token = settings.tushare.token.get_secret_value()
    """
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 应用基础配置
    app_name: str = "StockAgent"
    debug: bool = Field(default=False, alias="DEBUG")

    @field_validator("jwt_secret", mode="after")
    @classmethod
    def _reject_unsafe_jwt_secret(cls, value: SecretStr) -> SecretStr:
        """Refuse to start with a placeholder or trivially guessable signing key."""
        problem = jwt_secret_problem(value.get_secret_value())
        if problem:
            raise ValueError(problem)
        return value

    # JWT 配置
    jwt_secret: SecretStr = Field(
        default_factory=lambda: SecretStr(load_or_create_jwt_secret()),
        alias="JWT_SECRET"
    )
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_expire_minutes: int = Field(default=60 * 24, alias="JWT_EXPIRE_MINUTES")  # 24 小时

    # 子配置 - 每个子配置独立从环境变量读取
    @property
    def redis(self) -> RedisSettings:
        return _get_redis_settings()

    @property
    def mongo(self) -> MongoSettings:
        return _get_mongo_settings()

    @property
    def milvus(self) -> MilvusSettings:
        return _get_milvus_settings()

    @property
    def tushare(self) -> TushareSettings:
        return _get_tushare_settings()

    @property
    def llm(self) -> LLMSettings:
        return _get_llm_settings()

    @property
    def observability(self) -> ObservabilitySettings:
        return _get_obs_settings()

    @property
    def node(self) -> NodeSettings:
        return _get_node_settings()

    @property
    def web(self) -> WebSettings:
        return _get_web_settings()

    @property
    def data_sync(self) -> DataSyncSettings:
        return _get_data_sync_settings()

    @property
    def listener(self) -> ListenerSettings:
        return _get_listener_settings()

    @property
    def notification(self) -> NotificationSettings:
        return _get_notification_settings()

    @property
    def rpc(self) -> RPCSettings:
        return _get_rpc_settings()


# ==================== 缓存的子配置获取函数 ====================


@lru_cache()
def _get_redis_settings() -> RedisSettings:
    return RedisSettings()


@lru_cache()
def _get_mongo_settings() -> MongoSettings:
    return MongoSettings()


@lru_cache()
def _get_milvus_settings() -> MilvusSettings:
    return MilvusSettings()


@lru_cache()
def _get_tushare_settings() -> TushareSettings:
    return TushareSettings()


@lru_cache()
def _get_llm_settings() -> LLMSettings:
    return LLMSettings()


@lru_cache()
def _get_obs_settings() -> ObservabilitySettings:
    return ObservabilitySettings()


@lru_cache()
def _get_node_settings() -> NodeSettings:
    return NodeSettings()


@lru_cache()
def _get_web_settings() -> WebSettings:
    return WebSettings()


@lru_cache()
def _get_data_sync_settings() -> DataSyncSettings:
    return DataSyncSettings()


@lru_cache()
def _get_listener_settings() -> ListenerSettings:
    return ListenerSettings()


@lru_cache()
def _get_notification_settings() -> NotificationSettings:
    return NotificationSettings()


@lru_cache()
def _get_rpc_settings() -> RPCSettings:
    return RPCSettings()


@lru_cache()
def get_settings() -> Settings:
    """获取全局配置单例"""
    return Settings()


# 参与热重载失效的全部 lru_cache 子配置获取函数。
# system_config_service / main._reload_runtime_config 重载 .env 后必须调用
# reset_settings_cache()，否则 agent_core 各 Manager 读取的仍是旧值。
_SETTINGS_CACHE_FUNCS = (
    _get_redis_settings,
    _get_mongo_settings,
    _get_milvus_settings,
    _get_tushare_settings,
    _get_llm_settings,
    _get_obs_settings,
    _get_node_settings,
    _get_web_settings,
    _get_data_sync_settings,
    _get_listener_settings,
    _get_notification_settings,
    _get_rpc_settings,
    get_settings,
)


def reset_settings_cache() -> None:
    """Invalidate every cached sub-settings instance (audit M19b).

    Called by the authoritative config-reload entry points after `.env`
    changes; the next attribute access on `settings` rebinds from the
    current environment.
    """
    for fn in _SETTINGS_CACHE_FUNCS:
        fn.cache_clear()


# ==================== 全局配置实例 ====================

settings = get_settings()
