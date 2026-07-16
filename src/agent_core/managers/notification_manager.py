"""
通知管理器 (Integrated with DSA src.notification)

负责:
- 发送策略预警消息
- 发送纯文本和 Markdown 消息
- 消息频率控制
"""

import asyncio
from typing import Optional, Dict, Any, List
from datetime import datetime

from src.agent_src.agent_core.base import BaseManager
from src.agent_src.agent_core.settings import settings
from src.agent_src.agent_core.protocols import StrategyAlert

from src.notification import get_notification_service

class NotificationManager(BaseManager):
    def __init__(self):
        super().__init__()
        self._config = settings.notification
        self._last_send_time: Dict[str, datetime] = {}
        self._lock = asyncio.Lock()
        
        # 懒加载 DSA 的 NotificationService
        self._dsa_notifier = None
    
    async def initialize(self) -> None:
        if self._initialized:
            return
            
        if not self._config.enabled:
            self.logger.warning("Notification disabled")
            self._initialized = True
            return
            
        self.logger.info("Initializing NotificationManager (DSA bridged)...")
        # Initialize the DSA notification service
        self._dsa_notifier = get_notification_service()
        self._initialized = True
        self.logger.info("NotificationManager initialized ✓")
    
    async def shutdown(self) -> None:
        self._initialized = False
        self._dsa_notifier = None
        self.logger.info("NotificationManager shutdown")
    
    async def health_check(self) -> bool:
        return self._initialized
    
    async def send_alert(self, alert: StrategyAlert) -> bool:
        self.logger.info(
            f"[NOTIFY] send_alert called: ts_code={alert.ts_code}, "
            f"strategy={alert.strategy_name}, reason={alert.trigger_reason[:30]}..."
        )
        
        if not self._config.enabled or not self._dsa_notifier:
            return False
            
        # 频率控制
        async with self._lock:
            last_time = self._last_send_time.get(alert.strategy_id)
            if last_time:
                elapsed = (datetime.utcnow() - last_time).total_seconds()
                if elapsed < self._config.min_interval:
                    self.logger.warning(
                        f"[NOTIFY] Rate limited: strategy={alert.strategy_id}, "
                        f"elapsed={elapsed:.1f}s < min_interval={self._config.min_interval}s"
                    )
                    return False
        
        text_content = self._build_alert_text(alert)
        success = await self.send_text(text_content)
        
        if success:
            async with self._lock:
                self._last_send_time[alert.strategy_id] = datetime.utcnow()
        
        return success
    
    async def send_markdown(
        self, 
        content: str, 
        mentioned_list: Optional[List[str]] = None,
        mentioned_mobile_list: Optional[List[str]] = None,
    ) -> bool:
        self._ensure_initialized()
        if not self._dsa_notifier:
            return False
            
        # DSA notification service handles its own routing
        def sync_send():
            return self._dsa_notifier.send(
                content=content,
                route_type="alert",
                severity="info"
            )
            
        try:
            return await asyncio.to_thread(sync_send)
        except Exception as e:
            self.logger.error(f"Error sending markdown via DSA: {e}")
            return False
    
    async def send_text(self, content: str, mentioned_list: Optional[List[str]] = None) -> bool:
        self._ensure_initialized()
        if not self._dsa_notifier:
            return False
            
        def sync_send():
            return self._dsa_notifier.send(
                content=content,
                route_type="alert",
                severity="info"
            )
            
        try:
            return await asyncio.to_thread(sync_send)
        except Exception as e:
            self.logger.error(f"Error sending text via DSA: {e}")
            return False
    
    def _build_alert_text(self, alert: StrategyAlert) -> str:
        limit_type = alert.extra_data.get("limit_type", "")
        if limit_type == "up":
            icon = "🔔"
            title = "涨停打开提醒"
        elif limit_type == "down":
            icon = "🔔"
            title = "跌停打开提醒"
        else:
            icon = "🔔"
            title = alert.strategy_name
        
        time_str = alert.triggered_at.strftime('%H:%M:%S')
        limit_price = alert.extra_data.get("up_limit") or alert.extra_data.get("down_limit", 0)
        limit_price_str = f"{limit_price:.2f}" if limit_price else "-"
        
        content = (
            f"{icon} {title}\n"
            f"股票: {alert.stock_name} ({alert.ts_code})\n"
            f"策略: {alert.strategy_name}\n"
            f"涨跌停价格: {limit_price_str}\n"
            f"当前价格: {alert.trigger_price:.2f}\n"
            f"触发原因: {alert.trigger_reason}\n"
            f"时间: {time_str}"
        )
        return content

notification_manager = NotificationManager()
