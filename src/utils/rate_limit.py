"""通用异步令牌桶限流器。

两套数据源栈（agent_core / agent_src）共用同一实现，避免双轨分叉。
"""
import asyncio
import time


class TokenBucket:
    """
    令牌桶算法实现

    用于控制 API 调用频率。
    """

    def __init__(self, rate: float, capacity: int):
        """
        Args:
            rate: 每秒产生的令牌数
            capacity: 令牌桶最大容量
        """
        self.rate = rate
        self.capacity = capacity
        self.tokens = capacity
        self.last_time = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, tokens: int = 1) -> float:
        """
        获取令牌

        Args:
            tokens: 需要的令牌数

        Returns:
            等待时间 (秒)
        """
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self.last_time

            # 补充令牌
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
            self.last_time = now

            if self.tokens >= tokens:
                self.tokens -= tokens
                return 0.0

            # 计算需要等待的时间
            wait_time = (tokens - self.tokens) / self.rate
            return wait_time

    async def wait_and_acquire(self, tokens: int = 1) -> None:
        """等待并获取令牌"""
        wait_time = await self.acquire(tokens)
        if wait_time > 0:
            await asyncio.sleep(wait_time)
            await self.acquire(tokens)
