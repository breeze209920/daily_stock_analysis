from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field
from datetime import datetime

class ScreeningPromptBase(BaseModel):
    name: str = Field(..., description="提示词名称", max_length=50)
    category: str = Field("custom", description="分类：financial, technical, sentiment, custom 等")
    content: str = Field(..., description="提示词具体指令内容")
    is_active: bool = Field(True, description="是否启用")
    sort_order: int = Field(0, description="执行顺序（越小越靠前）")

class ScreeningPromptCreate(ScreeningPromptBase):
    pass

class ScreeningPromptUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=50)
    category: Optional[str] = None
    content: Optional[str] = None
    is_active: Optional[bool] = None
    sort_order: Optional[int] = None

class ScreeningPromptResponse(ScreeningPromptBase):
    id: str = Field(..., alias="_id")
    is_system: bool = Field(False, description="是否为系统预设（不可删除）")
    created_at: datetime
    updated_at: datetime
    
    class Config:
        populate_by_name = True

class ScreeningExecutionRequest(BaseModel):
    prompt_ids: Optional[List[str]] = Field(None, description="要执行的提示词ID列表，为空则执行所有激活的")
    model_type: Optional[str] = Field(None, description="模型类型，为空则读取系统配置的主模型")
    weather: Optional[Dict[str, Any]] = Field(None, description="大盘天气状态")
