# -*- coding: utf-8 -*-
"""跟随候选预热的一次性执行入口（systemd timer 用）。

背景：这批预热会触发批量 Kronos 推理（单轮约 24~46 秒），原先挂在 API 进程内的
`sim-follow-candidate-prewarm` 线程里。为了让接口进程只做接口服务，改由独立 unit
按固定间隔跑，API 侧用 `SIM_FOLLOW_PREWARM_ENABLED=false` 关掉进程内预热。

预热只读缓存、不落库；失败返回非零退出码给 systemd 记录，不影响 API。
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.sim_trading.follow_plans import prewarm_follow_candidates  # noqa: E402


def main() -> int:
    result = prewarm_follow_candidates()
    print(json.dumps(result, ensure_ascii=False, default=str))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
