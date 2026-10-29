# -*- coding: utf-8 -*-
"""
===================================
LLM Prompt / 报告模板覆盖值 Pydantic 模型
===================================
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class PromptFreshness(BaseModel):
    """覆盖值的时效性状态；仅对配置了时效性策略的条目有实际含义。"""

    policy: bool = Field(False, description="该条目是否启用时效性校验")
    max_age_days: Optional[int] = Field(None, description="内嵌日期之后的最长有效期（天）")
    time_bound: bool = Field(False, description="内容是否内嵌绝对日期")
    date_tokens: List[str] = Field(default_factory=list, description="内容中识别到的日期字面量")
    latest_date: Optional[str] = Field(None, description="内容中最新的绝对日期")
    expires_at: Optional[str] = Field(None, description="按最新日期推算的失效日期")
    is_stale: bool = Field(False, description="已过期；运行时将回退默认动态内容")


class PromptCatalogItem(BaseModel):
    """单条 prompt / 模板的元数据、默认内容与当前覆盖值。"""

    id: str = Field(..., description="稳定 id，如 prompt.agent.system / template.report.markdown")
    kind: Literal["prompt", "template"] = Field(..., description="prompt 或 report template")
    group: str = Field(..., description="分类：agent / vision / market / report")
    title: str = Field(..., description="展示标题")
    description: str = Field(..., description="用途说明")
    source_path: str = Field(..., description="默认真源文件 / 常量位置")
    variables: List[str] = Field(default_factory=list, description="必须出现的变量名")
    default_content: str = Field(..., description="代码 / 模板文件提供的默认内容")
    override_content: Optional[str] = Field(None, description="当前覆盖值；未覆盖时为 null")
    updated_at: Optional[str] = Field(None, description="覆盖值最近写入时间")
    updated_by: Optional[str] = Field(None, description="覆盖值最近操作人")
    freshness: PromptFreshness = Field(
        default_factory=PromptFreshness,
        description="时效性状态；未启用策略的条目 policy=false",
    )


class PromptCatalogResponse(BaseModel):
    """prompt / 模板目录响应。"""

    items: List[PromptCatalogItem] = Field(default_factory=list, description="全部可编辑 prompt / 模板")


class SavePromptRequest(BaseModel):
    """保存单条 prompt 覆盖值。"""

    content: str = Field(..., description="覆盖内容；空字符串表示重置为默认")


class PromptWriteResponse(BaseModel):
    """prompt 写操作结果。"""

    version: int = Field(..., description="本次写入生成的版本号")
    warnings: List[str] = Field(default_factory=list, description="非阻断提示")


class PromptResetResponse(BaseModel):
    """prompt 重置结果。"""

    version: int = Field(..., description="本次重置生成的版本号")


class PromptPreviewRequest(BaseModel):
    """预渲染请求。"""

    content: str = Field(..., description="待预渲染的内容")


class PromptPreviewResponse(BaseModel):
    """预渲染结果；模板使用内置样例上下文渲染。"""

    rendered: str = Field("", description="渲染结果；有错误时为空字符串")
    errors: List[str] = Field(default_factory=list, description="阻断错误")
    warnings: List[str] = Field(default_factory=list, description="非阻断提示")


class PromptVersionItem(BaseModel):
    """版本列表条目（不含快照正文）。"""

    id: int = Field(..., description="版本号")
    created_at: Optional[str] = Field(None, description="创建时间")
    operator: Optional[str] = Field(None, description="操作人")
    summary: Optional[str] = Field(None, description="操作说明")
    action: Literal["save", "reset", "restore", "prune"] = Field(..., description="写操作类型")
    changed: bool = Field(False, description="该版本内容是否与默认文本不同")


class PromptVersionListResponse(BaseModel):
    """版本列表响应。"""

    items: List[PromptVersionItem] = Field(default_factory=list, description="版本记录，新版本在前")


class PromptRestoreResponse(BaseModel):
    """版本回滚结果。"""

    version: int = Field(..., description="本次回滚生成的版本号")
