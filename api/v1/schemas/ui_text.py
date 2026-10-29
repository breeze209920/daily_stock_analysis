# -*- coding: utf-8 -*-
"""
===================================
界面文案覆盖值 Pydantic 模型
===================================
"""

from __future__ import annotations

from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field

UITextLanguage = Literal["zh", "en"]


class UITextBundleResponse(BaseModel):
    """当前生效的文案覆盖值与版本标记。"""

    version: int = Field(0, description="最新版本号；无版本记录时为 0")
    updated_at: Optional[str] = Field(None, description="最近一次写入时间")
    entries: Dict[str, Dict[str, str]] = Field(
        default_factory=dict,
        description="按语言分组的覆盖值，未覆盖的键不出现在结果中",
    )


class UITextCatalogOverride(BaseModel):
    """后端文案键的覆盖值（未覆盖的语言为空字符串）。"""

    zh: str = Field("", description="中文覆盖值")
    en: str = Field("", description="英文覆盖值")


class UITextCatalogItem(BaseModel):
    """后端通知 / 机器人回复文案键。"""

    key: str = Field(..., description="文案键，如 backend.bot.help.title")
    group: str = Field(..., description="分类，由键前缀推导：notify / bot")
    default_text: str = Field(..., description="代码内置默认文案")
    override: UITextCatalogOverride = Field(
        default_factory=UITextCatalogOverride,
        description="当前后台覆盖值",
    )


class UITextCatalogResponse(BaseModel):
    """后端文案键目录响应。"""

    items: List[UITextCatalogItem] = Field(default_factory=list, description="按 key 排序的文案键")


class UITextVersionItem(BaseModel):
    """版本列表条目（不含快照正文）。"""

    id: int = Field(..., description="版本号")
    created_at: Optional[str] = Field(None, description="创建时间")
    operator: Optional[str] = Field(None, description="操作人")
    summary: Optional[str] = Field(None, description="操作说明")
    changed_keys_count: int = Field(0, description="该快照包含的覆盖键总数")


class UITextVersionListResponse(BaseModel):
    """版本列表响应。"""

    items: List[UITextVersionItem] = Field(default_factory=list, description="版本记录")
    total: int = Field(0, description="版本记录总数")


class UITextVersionDetailResponse(UITextVersionItem):
    """单个版本的完整快照。"""

    snapshot: Dict[str, Dict[str, str]] = Field(
        default_factory=dict,
        description="该版本的全量覆盖值快照",
    )


class UITextEntryItem(BaseModel):
    """单条文案覆盖值。"""

    key: str = Field(..., min_length=1, description="文案键，如 settings.pageTitle")
    language: UITextLanguage = Field(..., description="语言：zh / en")
    text: str = Field(..., description="覆盖文案；空字符串表示重置该键")


class SaveUITextEntriesRequest(BaseModel):
    """批量保存文案覆盖值。"""

    items: List[UITextEntryItem] = Field(default_factory=list, description="待保存的覆盖值")
    summary: Optional[str] = Field(None, description="操作说明")


class ResetUITextEntriesRequest(BaseModel):
    """重置文案覆盖值。"""

    keys: List[str] = Field(default_factory=list, description="待重置的文案键")
    summary: Optional[str] = Field(None, description="操作说明")


class UITextWriteResponse(BaseModel):
    """文案写操作结果。"""

    version: int = Field(..., description="本次写入生成的版本号")
    updated_at: Optional[str] = Field(None, description="本次写入时间")


class UITextRestoreResponse(UITextWriteResponse):
    """文案版本回滚结果。"""

    source_version: int = Field(..., description="被回滚到的版本号")
