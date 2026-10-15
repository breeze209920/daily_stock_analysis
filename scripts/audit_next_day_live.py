# -*- coding: utf-8 -*-
"""盘中巡检「实时动态」链路：延迟、时效、完整性，以及用不变量抓异常波动。

为什么要单独巡检（不是重复单测）
    单元测试只能证明「给定输入算得对」；而这条链路真正的问题都在**运行时**：
    行情源间歇性失败、缓存把旧值当新值、盘中运行高被回写变小（数据毛刺）、
    盘中接口变慢导致前端刷新跟不上。这些只能靠盘中真实采样发现。

检查项（每个采样点、每只标的）
    1. 取数延迟：单次 fetch_realtime_quote 的耗时；
    2. 时效：行情 updated_at 距今秒数（超阈值记 warn）；
    3. 完整性：price/high/low 是否齐全；high ≥ low、low ≤ price ≤ high；
    4. **不变量**（同一交易日内）：运行高只能单调不减、运行低只能单调不增——
       违反即数据毛刺/回写错误，这条最能在盘中抓到「异常波动」；
    5. 口径自洽：不可比时不得给出偏差数值；可比时必须有偏差。

用法::

    python scripts/audit_next_day_live.py --once --codes 000001,600664
    python scripts/audit_next_day_live.py --force --once          # 非交易时段自检
    python scripts/audit_next_day_live.py --watch --minutes 118 --interval 60

退出码：0 = 无异常；1 = 有 warn；2 = 有 error（供 cron/告警消费）。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

DEFAULT_CODES = ('000001', '600519', '600664')
REPORT_DIR = REPO / '.claude' / 'reviews' / 'daily'

#: 行情 updated_at 超过该秒数记 warn（实时接口自身 10s 缓存，留足余量）
STALE_WARN_SECONDS = 180
#: 单次取数超过该秒数记 warn（冷启动会略高，故只针对盘中热路径）
FETCH_WARN_SECONDS = 5.0


def _num(value: Any) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out or out <= 0:
        return None
    return out


def sample_once(codes: List[str], state: Dict[str, Dict[str, float]]) -> Dict[str, Any]:
    """采一轮：返回 {code: {...}}，并把运行高/低写进 state 供不变量检查。"""
    from src.services.kline_service import fetch_realtime_quote
    from src.services.next_day_live_monitor import build_live_monitor
    from src.services.quant.jiayi_composite_score import lookup_scores

    scores = lookup_scores(codes)
    out: Dict[str, Any] = {}
    for code in codes:
        started = time.time()
        quote = fetch_realtime_quote(code)
        elapsed = round(time.time() - started, 3)
        live = quote.model_dump() if hasattr(quote, 'model_dump') else {}
        pred = ((scores.get(code) or {}).get('prediction') or {})
        monitor = build_live_monitor(pred, live)
        issues: List[Dict[str, str]] = []

        high = _num(live.get('high'))
        low = _num(live.get('low'))
        price = _num(live.get('price'))
        prev_close = _num(live.get('prev_close'))
        trade_date = str(live.get('trade_date') or '')[:10] or None
        is_trading = bool(monitor.get('is_trading'))

        if not all(v is not None for v in (high, low, price)):
            issues.append({'level': 'error', 'code': 'incomplete_quote',
                           'text': f'{code} 行情缺字段: high={high} low={low} price={price}'})
        else:
            if high < low:
                issues.append({'level': 'error', 'code': 'high_below_low',
                               'text': f'{code} 最高 {high} < 最低 {low}'})
            if not (low * 0.999 <= price <= high * 1.001):
                issues.append({'level': 'error', 'code': 'price_out_of_range',
                               'text': f'{code} 最新价 {price} 不在 [{low}, {high}] 内'})

        stale = monitor['dynamic'].get('stale_seconds')
        if stale is not None and float(stale) > STALE_WARN_SECONDS:
            issues.append({'level': 'warn', 'code': 'stale_quote',
                           'text': f'{code} 行情距今 {int(float(stale))}s（阈值 {STALE_WARN_SECONDS}s）'})
        if is_trading and elapsed > FETCH_WARN_SECONDS:
            issues.append({'level': 'warn', 'code': 'slow_fetch',
                           'text': f'{code} 取数耗时 {elapsed}s（阈值 {FETCH_WARN_SECONDS}s）'})

        # 不变量：同一交易日里运行高只能不降、运行低只能不升
        prev_state = state.get(code)
        if prev_state and trade_date and prev_state.get('trade_date') == trade_date:
            if high is not None and prev_state.get('high') is not None and high < prev_state['high']:
                issues.append({'level': 'warn', 'code': 'running_high_decreased',
                               'text': f'{code} 运行高从 {prev_state["high"]} 回落到 {high}（毛刺或回写错误）'})
            if low is not None and prev_state.get('low') is not None and low > prev_state['low']:
                issues.append({'level': 'warn', 'code': 'running_low_increased',
                               'text': f'{code} 运行低从 {prev_state["low"]} 抬升到 {low}（毛刺或回写错误）'})
        if trade_date:
            state[code] = {'high': high, 'low': low, 'trade_date': trade_date}

        compare = monitor['compare']
        if not compare['comparable'] and any(
                compare.get(k) is not None for k in ('high_pct', 'low_pct', 'last_pct')):
            issues.append({'level': 'error', 'code': 'compare_leak',
                           'text': f'{code} 口径不可比却给出了偏差数值'})
        if compare['comparable'] and compare.get('last_pct') is None:
            issues.append({'level': 'warn', 'code': 'compare_missing',
                           'text': f'{code} 口径可比但未给出偏差'})

        out[code] = {
            'elapsed_s': elapsed,
            'stale_s': stale,
            'trade_date': trade_date,
            'session': monitor['session'],
            'is_trading': is_trading,
            'high': high, 'low': low, 'price': price, 'prev_close': prev_close,
            'comparable': compare['comparable'],
            'breached': compare.get('breached'),
            'warnings': [w['code'] for w in monitor['warnings']],
            'issues': issues,
        }
    return out


def summarize(samples: List[Dict[str, Any]]) -> Dict[str, Any]:
    issues = [i for s in samples for c in s.values() for i in c['issues']]
    latencies = [c['elapsed_s'] for s in samples for c in s.values()]
    stale = [float(c['stale_s']) for s in samples for c in s.values() if c['stale_s'] is not None]
    errors = [i for i in issues if i['level'] == 'error']
    warns = [i for i in issues if i['level'] == 'warn']
    return {
        'rounds': len(samples),
        'observations': sum(len(s) for s in samples),
        'errors': errors,
        'warnings': warns,
        'max_fetch_s': max(latencies) if latencies else None,
        'p95_fetch_s': (sorted(latencies)[int(len(latencies) * 0.95) - 1] if latencies else None),
        'max_stale_s': max(stale) if stale else None,
        'trading_rounds': sum(1 for s in samples if any(c['is_trading'] for c in s.values())),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description='实时动态链路巡检（延迟/时效/完整性/不变量）')
    parser.add_argument('--codes', default=','.join(DEFAULT_CODES))
    parser.add_argument('--once', action='store_true', help='只采一轮')
    parser.add_argument('--watch', action='store_true', help='按 minutes/interval 巡航')
    parser.add_argument('--minutes', type=float, default=118)
    parser.add_argument('--interval', type=float, default=60)
    parser.add_argument('--force', action='store_true', help='非交易时段也采样（自检用）')
    parser.add_argument('--no-write', action='store_true')
    args = parser.parse_args()

    codes = [c.strip().upper() for c in args.codes.split(',') if c.strip()]
    if not codes:
        print('codes 不能为空')
        return 3

    state: Dict[str, Dict[str, float]] = {}
    samples: List[Dict[str, Any]] = []
    started = datetime.now()
    deadline = time.monotonic() + (args.minutes * 60 if args.watch else 0)

    while True:
        try:
            snapshot = sample_once(codes, state)
        except Exception as exc:  # noqa: BLE001 - 巡检本身不能因一次失败而崩
            print('[巡检] 采样失败: %s' % exc)
            snapshot = {
                c: {'elapsed_s': 0.0, 'stale_s': None, 'trade_date': None,
                    'session': 'unknown', 'is_trading': False,
                    'high': None, 'low': None, 'price': None, 'prev_close': None,
                    'comparable': False, 'breached': None, 'warnings': [],
                    'issues': [{'level': 'error', 'code': 'sampling_failed', 'text': str(exc)}]}
                for c in codes
            }
        samples.append(snapshot)
        trading = any(c['is_trading'] for c in snapshot.values())
        stamp = datetime.now().strftime('%H:%M:%S')
        issues = [i for c in snapshot.values() for i in c['issues']]
        print('%s %s 采样 %d 只，问题 %d 条%s' % (
            stamp, '盘中' if trading else '非交易时段', len(snapshot), len(issues),
            '' if not issues else '：' + '; '.join(i['code'] for i in issues)))

        if args.once or not args.watch:
            break
        if not trading and not args.force:
            print('非交易时段且未指定 --force，提前结束巡航。')
            break
        if time.monotonic() >= deadline:
            break
        time.sleep(max(5.0, args.interval))

    summary = summarize(samples)
    print(json.dumps({k: v for k, v in summary.items() if k not in ('errors', 'warnings')},
                     ensure_ascii=False))
    if summary['errors']:
        print('错误: %s' % json.dumps(summary['errors'][:5], ensure_ascii=False))
    if summary['warnings']:
        print('告警: %s' % json.dumps(summary['warnings'][:5], ensure_ascii=False))

    if not args.no_write:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        path = REPORT_DIR / ('live-monitor-%s.md' % started.strftime('%Y%m%d-%H%M%S'))
        lines = [
            '# 实时动态链路巡检 %s' % started.strftime('%Y-%m-%d %H:%M:%S'),
            '',
            '- 轮次 %d / 观测 %d；盘中轮次 %d' % (
                summary['rounds'], summary['observations'], summary['trading_rounds']),
            '- 取数耗时：最大 %ss / p95 %ss（阈值 %ss）' % (
                summary['max_fetch_s'], summary['p95_fetch_s'], FETCH_WARN_SECONDS),
            '- 行情时效：最大 %ss（阈值 %ss）' % (summary['max_stale_s'], STALE_WARN_SECONDS),
            '- error %d 条 / warn %d 条' % (len(summary['errors']), len(summary['warnings'])),
            '',
            '## 明细',
            '',
            '```json',
            json.dumps({'summary': {k: v for k, v in summary.items()
                                    if k not in ('errors', 'warnings')},
                        'errors': summary['errors'], 'warnings': summary['warnings'],
                        'samples': samples}, ensure_ascii=False, indent=2)[:40000],
            '```',
        ]
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        print('报告已写入：%s' % path)

    if summary['errors']:
        return 2
    if summary['warnings']:
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
