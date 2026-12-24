"""Offline walk-forward audit of the three-session high barrier classifier, not trading P&L."""
import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

# 允许直接以 `python scripts/bench_ml_prediction.py` 运行（与 scripts/eval_baseline.py 同惯例）
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.quant_lab.data import load_bars
from src.services.quant.local_ml_engine import LocalMLEngine, model_fingerprint


def evaluate(directory, window=180, stride=6):
    if window < 60 or stride < 3:
        raise ValueError('Need >=60 bars and non-overlapping 3-session targets')
    rows, times, files, seen = {}, [], {}, set()
    for path in sorted(directory.glob('*.csv')):
        frame = load_bars(path)
        files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
        for end in range(window, len(frame) - 2, stride):
            history = frame.iloc[end-window:end]
            key = f"{path.stem}:{str(history.date.iloc[-1])[:10]}"
            if key in rows:
                raise ValueError(f'Duplicate key {key}')
            start = time.perf_counter()
            model = LocalMLEngine()
            prob = None
            # Regression/calibration must see only information available at the cutoff.
            hist = history.copy()
            if model_fingerprint(hist) in seen:
                raise ValueError('Fingerprint collision')
            seen.add(model_fingerprint(hist))
            if model.train_on_history(history):
                score, details = model.predict_future_trend(history)
                if 'error' not in details and 0 <= score <= 100:
                    prob = score / 100
            times.append(1000 * (time.perf_counter() - start))
            # Independent oracle: only now read the three future sessions.
            target = int(frame.high.iloc[end:end+3].max() > history.close.iloc[-1] * 1.02)
            rows[key] = [target, prob]
    if not rows:
        raise ValueError('No evaluation windows')
    return {'window': window, 'stride': stride, 'files': files, 'rows': rows,
            'fit_predict_ms_p50_p95': np.percentile(times, [50, 95]).round(3).tolist()}


def metrics(rows, keys):
    values = np.asarray([rows[k] for k in keys if rows[k][1] is not None])
    if not len(values):
        raise ValueError('No valid predictions')
    y, p = values.T
    return {'n': len(y), 'brier': float(np.mean((p-y)**2)),
            'accuracy': float(np.mean((p >= .5) == y)), 'prevalence': float(y.mean())}


def compare(old, new):
    if any(old[k] != new[k] for k in ('window', 'stride', 'files')) or old['rows'].keys() != new['rows'].keys():
        raise ValueError('Different evaluation cohort')
    a, b = old['rows'], new['rows']
    if any(a[k][0] != b[k][0] for k in a):
        raise ValueError('Different labels')
    keys = [k for k in a if a[k][1] is not None and b[k][1] is not None]
    before, after = metrics(a, keys), metrics(b, keys)
    return {'before': before, 'after': after,
            'brier_delta': after['brier'] - before['brier'],
            'accuracy_delta_pp': (after['accuracy'] - before['accuracy']) * 100,
            'coverage': [metrics(x, x)['n'] / len(x) for x in (a, b)]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=Path('data/quant_lab/bars'))
    parser.add_argument('--out', type=Path)
    parser.add_argument('--compare', type=Path)
    args = parser.parse_args()
    snapshot = evaluate(args.directory)
    rows = snapshot['rows']
    print(len(rows), metrics(rows, rows), snapshot['fit_predict_ms_p50_p95'])
    if args.compare:
        print(json.dumps(compare(json.loads(args.compare.read_text(encoding='utf-8')), snapshot)))
    if args.out:
        args.out.write_text(json.dumps(snapshot, allow_nan=False), encoding='utf-8')


if __name__ == '__main__':
    main()
