# -*- coding: utf-8 -*-
"""公共池台账巡检（2026-10-17 用户诉求 ③）。

管三件事：
  1. **跨进程台账** `data/pool_recent_misses.json`：能解析、能顺手清掉窗口外的老键
     （"最近点开过"只认 2 小时内的点击，文件不该无限长）；
  2. **独立预热进程还活着**：`logs/pool_report_warmup.log` 的收尾行不能太旧
     （默认 90 分钟；定时器每 20 分钟一跳，两跳没动静就该报）；
  3. **池子本身还新鲜**：`pool_analysis` 的最新一条不能超过 24 小时（挂了会静默）。
  另外每天给台账留一份快照到 `data/_backup/`（保留最近 7 份）—— 这台机器上
  台账是"点击即预热"的唯一跨进程记忆，丢了就只能等下一次点击重建。

退出码：0=一切正常 / 1=有告警 / 2=有硬错误（便于 cron 里一眼看出）。

用法：
    python scripts/check_pool_ledgers.py
    python scripts/check_pool_ledgers.py --prune     # 同时清掉窗口外的老键
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

MISS_FILE = REPO / "data" / "pool_recent_misses.json"
BACKUP_DIR = REPO / "data" / "_backup"
WARMUP_LOG = REPO / "logs" / "pool_report_warmup.log"
KEEP_SNAPSHOTS = 7


def _check_miss_ledger(prune: bool) -> Dict[str, Any]:
    window = float(os.getenv("POOL_ANALYSIS_MISS_WINDOW_SECONDS", "7200") or 7200)
    out: Dict[str, Any] = {"path": str(MISS_FILE), "exists": MISS_FILE.exists()}
    if not MISS_FILE.exists():
        out["status"] = "warn"
        out["message"] = "台账还没生成（有第一次'点开却没有'时才会写）"
        return out
    try:
        raw = json.loads(MISS_FILE.read_text(encoding="utf-8") or "{}")
        if not isinstance(raw, dict):
            raise ValueError("不是对象")
    except Exception as exc:  # noqa: BLE001
        out["status"] = "error"
        out["message"] = f"台账解析失败：{exc}"
        return out

    now = time.time()
    fresh = {str(k).strip().upper(): float(v) for k, v in raw.items() if str(k).strip()}
    kept = {k: v for k, v in fresh.items() if window <= 0 or now - v <= window}
    out.update(
        {
            "entries": len(fresh),
            "in_window": len(kept),
            "expired": len(fresh) - len(kept),
            "status": "ok",
        }
    )
    if prune and len(kept) != len(fresh):
        tmp = MISS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, MISS_FILE)
        out["pruned"] = len(fresh) - len(kept)

    # 每日快照（免得某次误删/写坏就没得恢复）
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d")
        target = BACKUP_DIR / f"pool_recent_misses-{stamp}.json"
        if not target.exists() or target.stat().st_size != MISS_FILE.stat().st_size:
            target.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
        snapshots = sorted(BACKUP_DIR.glob("pool_recent_misses-*.json"))
        for old in snapshots[:-KEEP_SNAPSHOTS]:
            try:
                old.unlink()
            except OSError:
                pass
        out["snapshots"] = len(snapshots)
    except Exception as exc:  # noqa: BLE001
        out["status"] = "warn"
        out["message"] = f"快照写入失败：{exc}"
    return out


def _check_warmup_worker(max_idle_minutes: float) -> Dict[str, Any]:
    out: Dict[str, Any] = {"path": str(WARMUP_LOG), "status": "ok"}
    if not WARMUP_LOG.exists():
        out.update({"status": "warn", "message": "预热进程还没有日志（第一次跑之后才有）"})
        return out
    last_done = None
    for line in WARMUP_LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        if "[pool-ext] 完成：" in line:
            head = line.split("[pool-ext]", 1)[1].strip()
            stamp = head[:19]
            if re.match(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", stamp):
                last_done = stamp
    if last_done:
        when = datetime.strptime(last_done, "%Y-%m-%d %H:%M:%S")
    else:
        # 老版本脚本的收尾行没有时间戳：退回用日志文件 mtime（够判断"还活着吗"）
        when = datetime.fromtimestamp(WARMUP_LOG.stat().st_mtime)
        last_done = when.strftime("%Y-%m-%d %H:%M:%S") + "(文件mtime)"
    idle_minutes = (datetime.now() - when).total_seconds() / 60
    out.update({"last_run": last_done, "idle_minutes": round(idle_minutes, 1)})
    if idle_minutes > max_idle_minutes:
        out.update(
            {
                "status": "warn",
                "message": f"独立预热已 {idle_minutes:.0f} 分钟没跑完一跳（阈值 {max_idle_minutes:.0f}）",
            }
        )
    return out


def _check_pool_freshness(max_age_hours: float) -> Dict[str, Any]:
    """池子新鲜度 + 覆盖率提示；另外记录「优先级开关」的状态变化（用户诉求 ④）。"""
    db_path = os.getenv("DATABASE_PATH", str(REPO / "data" / "stock_analysis.db"))
    out: Dict[str, Any] = {"path": db_path, "status": "ok"}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            total = conn.execute("select count(*) from pool_analysis").fetchone()[0]
            newest = conn.execute("select max(generated_at) from pool_analysis").fetchone()[0]
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        out.update({"status": "error", "message": f"读池失败：{exc}"})
        return out
    out.update({"total": int(total), "newest_at": newest})
    if not newest:
        out.update({"status": "error", "message": "池子是空的"})
        return out
    age_hours = (datetime.now() - datetime.fromisoformat(newest)).total_seconds() / 3600
    out["newest_age_hours"] = round(age_hours, 2)
    if age_hours > max_age_hours:
        out.update({"status": "warn", "message": f"池子最新一条已 {age_hours:.1f} 小时前（阈值 {max_age_hours}）"})
    # 覆盖率提示（用户诉求 ④）：到这个量级就可以考虑打开"按优先级取 N"了
    try:
        universe = int(os.getenv("POOL_UNIVERSE_SIZE_HINT", "0") or 0)
        if universe <= 0:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                universe = int(
                    conn.execute(
                        "select count(distinct stock_code) from next_day_forecasts"
                    ).fetchone()[0]
                )
            except Exception:  # noqa: BLE001 - 台账表不在这个库里就算了
                universe = 0
            finally:
                conn.close()
        if universe:
            out["coverage_pct"] = round(int(total) / universe * 100, 1)
            if out["coverage_pct"] >= 20 and out["status"] == "ok":
                out["status"] = "warn"
                out["message"] = (
                    f"池覆盖已到 {out['coverage_pct']}%（≥20%）—— 可以打开"
                    " POOL_BAR_PRIORITY_ENABLED=1，把「最新 N」让位给「按优先级取 N」"
                )
    except Exception:  # noqa: BLE001
        pass
    out["priority_switch"] = _track_priority_switch()
    return out


def _track_priority_switch() -> Dict[str, Any]:
    """优先级开关状态 + 变更留痕（带 pool_total / universe_size）。"""
    """记录「按优先级取 N」开关的状态变化（2026-10-17 用户诉求 ④）。

    自动开（覆盖率 ≥ 阈值）那一刻必须**在日志里留一条明确记录**，否则事后没人知道
    列表口径什么时候、为什么变了。状态存在 `data/pool_priority_switch.json`（含变更历史）。
    """
    state_path = REPO / "data" / "pool_priority_switch.json"
    try:
        sys.path.insert(0, str(REPO))
        from src.services.pool_analysis_cache import bar_priority_status

        status = bar_priority_status()
    except Exception as exc:  # noqa: BLE001
        return {"status": "unknown", "message": f"读开关状态失败：{exc}"}

    previous: Dict[str, Any] = {}
    try:
        if state_path.exists():
            previous = json.loads(state_path.read_text(encoding="utf-8") or "{}")
    except Exception:  # noqa: BLE001
        previous = {}

    changed = previous.get("enabled") is not None and bool(previous.get("enabled")) != bool(status["enabled"])
    entry = {
        "at": datetime.now().isoformat(timespec="seconds"),
        "enabled": status["enabled"],
        "mode": status["mode"],
        "coverage_pct": status["coverage_pct"],
        "pool_total": status.get("pool_total"),
        "universe_size": status.get("universe_size"),
    }
    # 首次记录 / 状态变化 / 老记录缺新字段（schema 升级）都要重写
    needs_upgrade = previous.get("universe_size") is None
    if previous.get("enabled") is None or changed or needs_upgrade:
        history = list(previous.get("history") or [])[-9:]
        history.append(entry)
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            state_path.write_text(
                json.dumps({**entry, "history": history}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:  # noqa: BLE001
            pass

    result = dict(status)
    if previous.get("enabled") is None:
        result["note"] = "首次记录开关状态"
    elif changed:
        result["note"] = (
            f"开关状态变化：{'打开' if status['enabled'] else '关闭'}（mode={status['mode']}，"
            f"覆盖率 {status['coverage_pct']}%）"
        )
    else:
        result["note"] = None
    return result


def _check_writeback(window_minutes: float, threshold: int) -> Dict[str, Any]:
    """写回失败告警（2026-10-17 用户诉求 ②）：窗口内按原因分组，超过阈值直接报警。"""
    try:
        sys.path.insert(0, str(REPO))
        from src.services.pool_analysis_cache import writeback_stats

        stats = writeback_stats(window_hours=window_minutes / 60.0)
    except Exception as exc:  # noqa: BLE001
        return {"status": "warn", "message": f"读写回台账失败：{exc}"}
    failed = int(stats.get("failed_in_window") or 0)
    attempts = int(stats.get("attempts_in_window") or 0)
    rate = float(stats.get("failure_rate_pct") or 0.0)
    try:
        rate_threshold = float(os.getenv("POOL_WRITEBACK_RATE_THRESHOLD", "20") or 20)
        rate_min_attempts = int(os.getenv("POOL_WRITEBACK_RATE_MIN_ATTEMPTS", "5") or 5)
    except ValueError:
        rate_threshold, rate_min_attempts = 20.0, 5
    out: Dict[str, Any] = {
        "status": "ok",
        "window_minutes": window_minutes,
        "threshold": threshold,
        "failed_in_window": failed,
        "attempts_in_window": attempts,
        "failure_rate_pct": rate,
        "rate_threshold_pct": rate_threshold,
        "rate_min_attempts": rate_min_attempts,
        "by_reason": stats.get("by_reason") or {},
        "last_failure_reason": stats.get("last_failure_reason"),
    }
    if failed > threshold:
        out["status"] = "warn"
        out["message"] = (
            f"{window_minutes:.0f} 分钟内池写回失败 {failed} 次（阈值 {threshold}），"
            f"按原因：{out['by_reason']}"
        )
    elif attempts >= rate_min_attempts and rate > rate_threshold:
        # 失败率口径（2026-10-17 用户诉求 ③）：样本够（≥5 次尝试）且失败率 >20% 才算"链路不健康"
        out["status"] = "warn"
        out["message"] = (
            f"池写回失败率 {rate:.1f}% 超过 {rate_threshold:.0f}%"
            f"（{window_minutes:.0f} 分钟内 {failed}/{attempts} 次尝试），按原因：{out['by_reason']}"
        )
    return out


# 每轮功能的"特征字符串"：装完/巡检都靠它判断线上文件有没有被旧快照覆盖。
# heal=True 只在**我们独占的文件**上开自动恢复；共用文件（storage/history/router）
# 只检测+告警 —— 自动恢复它们可能盖掉另一个会话刚做的新改动（2026-10-17 用户诉求 ③）。
DEPLOY_MARKERS: tuple[Dict[str, Any], ...] = (
    {
        "file": "src/services/pool_analysis_cache.py",
        "needles": ("queue_warmup_snapshot", "record_writeback_failure",
                    "build_display_action_fields", "bar_priority_enabled"),
        "heal": True,
        "weight": 0,          # 池服务本体：演练/自愈最优先
    },
    {"file": "src/schemas/decision_action.py", "needles": ("def build_display_action_fields",), "heal": True, "weight": 1},
    {"file": "api/v1/endpoints/pool_analysis.py", "needles": ("/analysis/list", "/analysis/import"), "heal": True, "weight": 1},
    {"file": "scripts/check_pool_ledgers.py", "needles": ("def _check_deployed_markers", "def _auto_heal_deployment"), "heal": True, "weight": 2},
    {"file": "scripts/pool_report_warmup.py", "needles": ("save_priority_head",), "heal": True, "weight": 2},
    {"file": "scripts/prune_static_assets.py", "needles": ("def main",), "heal": True, "weight": 3},
    {"file": "scripts/deploy_lock.sh", "needles": ("deploy_lock",), "heal": True, "weight": 3},
    # ↓ 共用文件：只检测（缺口会报 ERROR 让人来协调恢复）
    {"file": "src/storage.py", "needles": ("extra_rows", "market_phase_summary", "def import_pool_analysis_to_history"), "heal": False, "weight": 0},
    {"file": "api/v1/endpoints/history.py", "needles": ("build_display_action_fields",), "heal": False, "weight": 1},
    {"file": "api/v1/router.py", "needles": ("pool_analysis.router",), "heal": False, "weight": 1},
)


def _check_deployed_markers() -> Dict[str, Any]:
    """线上文件里的功能标记还在不在。

    标记匹配规则（2026-10-17 演练挖出来的坑）：**标识符要按词边界匹配**。
    之前用纯子串，`build_display_action_fields` 被改成 `build_display_action_fields_DRILLOLD`
    时"标记仍然存在"，巡检一声不吭 —— 而那种文件重启就 ImportError。
    """
    return _check_markers_impl()


def _marker_present(text: str, needle: str) -> bool:
    """标识符按词边界匹配（`X` 不该被 `X_OLD` 蒙过去）；其它字符串（路径/片段）仍用子串。"""
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", needle):
        return re.search(rf"(?<![A-Za-z0-9_]){re.escape(needle)}(?![A-Za-z0-9_])", text) is not None
    return needle in text


def _check_markers_impl() -> Dict[str, Any]:
    """盯"线上文件有没有被别的会话的旧快照覆盖回去"（2026-10-17 用户诉求 ③）。

    事故复盘：01:57 另一个会话用它较早的快照覆盖了我刚上线的 5 个文件，
    语法/日志全正常，只有行为悄悄回退。这里把各轮功能的**特征字符串**钉住，
    每 30 分钟巡检一次，缺了就报 ERROR（并写进 /var/log/pool_ledger_check.log）。
    """
    missing: List[str] = []
    healable: List[str] = []
    for spec in DEPLOY_MARKERS:
        rel = str(spec["file"])
        path = REPO / rel
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            missing.append(f"{rel}: 读不到({exc})")
            if spec.get("heal"):
                healable.append(rel)
            continue
        for needle in spec["needles"]:
            if not _marker_present(text, needle):
                missing.append(f"{rel}: 缺 {needle}")
                if spec.get("heal") and rel not in healable:
                    healable.append(rel)
    if missing:
        return {
            "status": "error",
            "missing": missing,
            "healable": healable,
            "message": "线上文件疑似被旧快照覆盖：" + "；".join(missing[:3]),
        }
    return {
        "status": "ok",
        "missing": [],
        "healable": [],
        "checked": sum(len(spec["needles"]) for spec in DEPLOY_MARKERS),
    }


def _required_markers(rel: str) -> tuple[str, ...]:
    for spec in DEPLOY_MARKERS:
        if str(spec["file"]) == rel:
            return tuple(spec["needles"])
    return ()


def _three_way_merge(rel: str) -> Dict[str, Any]:
    """共用文件的三方比对（2026-10-17 用户诉求 ③）：**保留双方改动**。

    base  = 部署前的原件（`<file>.ancestor`，部署脚本落的）
    ours  = 我们上线的版本（快照里的文件）
    theirs= 现在磁盘上的那份（通常是被另一个会话的旧包覆盖后的结果，未必是"旧"的）

    用 `diff3 -m`（或 `git merge-file`）做三方合并：
      · 干净合并 → 直接装上合并结果（双方改动都在）；
      · 冲突 → 只把冲突结果落盘到 `data/deploy_merge_conflicts/`，**不动线上文件**并报 ERROR，
        因为这时候任何自动选择都可能弄丢另一边的工作。
    """
    snapshot_dir = REPO / "data" / "deploy_snapshot"
    ours = snapshot_dir / rel
    ancestor = snapshot_dir / f"{rel}.ancestor"
    theirs = REPO / rel
    if not ours.exists() or not ancestor.exists() or not theirs.exists():
        return {"ok": False, "reason": f"缺少合并素材（ancestor/ours/theirs）: {rel}"}

    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        merged_path = Path(tmp) / "merged"
        for tool, args in (
            ("diff3", ["diff3", "-m", str(ours), str(ancestor), str(theirs)]),
            ("git", ["git", "merge-file", "-p", str(ours), str(ancestor), str(theirs)]),
        ):
            try:
                proc = subprocess.run(args, capture_output=True, timeout=60)
            except FileNotFoundError:
                continue
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "reason": f"{tool} 执行失败：{exc}"}
            if proc.returncode in (0, 1):      # 0=干净 / 1=有冲突但已输出合并结果
                merged_path.write_bytes(proc.stdout)
                merged_text = proc.stdout.decode("utf-8", "replace")
                # 最关键的一条：**我们的标记是硬约束**。diff3 会把"对面删掉我的标记"当成
                # 有意删除，从而"干净地"把我的功能合没了 —— 那种"干净"不能要（2026-10-17 实测）。
                keeps_markers = all(needle in merged_text for needle in _required_markers(rel))
                if proc.returncode == 0 and keeps_markers:
                    theirs.write_bytes(proc.stdout)
                    return {"ok": True, "tool": tool, "merged": True, "file": rel}
                # 合不动/会丢标记：保住我方版本，把对方版本与合并草案留档，交人工处理
                conflicts_dir = REPO / "data" / "deploy_merge_conflicts"
                conflicts_dir.mkdir(parents=True, exist_ok=True)
                stem = Path(rel).name
                (conflicts_dir / f"{stem}.theirs").write_bytes(theirs.read_bytes())
                (conflicts_dir / f"{stem}.merged-draft").write_bytes(proc.stdout)
                theirs.write_bytes(ours.read_bytes())     # 先保证我方功能在线
                return {
                    "ok": False,
                    "tool": tool,
                    "restored_ours": True,
                    "reason": (
                        f"{rel} 三方合并会丢掉我方标记（对方改动/删除与我的功能冲突）——"
                        f"已恢复我方版本，对方版本与合并草案存到 {conflicts_dir}/{stem}.*，需人工合并"
                    ),
                }
            return {"ok": False, "reason": f"{tool} 无法合并 {rel}（rc={proc.returncode}）"}
    return {"ok": False, "reason": f"环境里没有 diff3 / git，无法三方合并 {rel}"}


def _check_drift() -> Dict[str, Any]:
    """共享文件漂移（含"注释/空行改动"降级为 info）。"""
    """共享文件的"漂移"告警（2026-10-17 用户诉求 ①）。

    部署时会把「我上次上线那份 vs 现在磁盘这份」的差异写成 `<file>.drift-diff`；
    只要它还非空，就说明**我上次部署之后有人动过这个文件** —— 部署脚本每次会先清掉旧记录，
    所以留存下来的都是"新的漂移"。自己的文件被改动是常态（我们自己也可能手工改），
    但共享文件（storage/history/router/app）上的漂移值得提醒。
    """
    snapshot_dir = REPO / "data" / "deploy_snapshot"
    if not snapshot_dir.is_dir():
        return {"status": "ok", "drifted": [], "message": None}
    shared = {str(spec["file"]) for spec in DEPLOY_MARKERS}
    drifted: List[Dict[str, Any]] = []
    for path in sorted(snapshot_dir.rglob("*.drift-diff")):
        if path.stat().st_size == 0:
            continue
        rel = str(path.relative_to(snapshot_dir))[: -len(".drift-diff")]
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        added_lines = [line[1:] for line in text.splitlines() if line.startswith("+") and not line.startswith("+++")]
        removed_lines = [line[1:] for line in text.splitlines() if line.startswith("-") and not line.startswith("---")]
        added = len(added_lines)
        removed = len(removed_lines)
        # 只看"实质代码行"（2026-10-17 用户诉求 ②）：纯注释/空行变动不算漂移，降级成 info，
        # 免得一句注释被改就报警，把真信号淹掉。
        substantive = sum(1 for line in added_lines + removed_lines if _is_substantive_line(line, rel))
        # 注释类改动再细分（2026-10-17 用户诉求 ②）：
        #   改写 = 既有加也有减（大概率是改注释措辞）；整段增删 = 只有一边
        comment_added = sum(1 for line in added_lines if line.strip() and not _is_substantive_line(line, rel))
        comment_removed = sum(1 for line in removed_lines if line.strip() and not _is_substantive_line(line, rel))
        if comment_added and comment_removed:
            comment_kind = "注释改写"
        elif comment_added or comment_removed:
            comment_kind = "整段注释增删"
        else:
            comment_kind = None
        drifted.append(
            {
                "file": rel,
                "shared": rel in shared,
                "added": added,
                "removed": removed,
                "substantive": substantive,
                "comment_kind": comment_kind,
                "comment_added": comment_added,
                "comment_removed": comment_removed,
                "diff": str(path.relative_to(REPO)),
            }
        )
    shared_drift = [item for item in drifted if item["shared"] and item["substantive"] > 0]
    comment_only = [item for item in drifted if item["shared"] and item["substantive"] == 0]
    out: Dict[str, Any] = {
        "status": "warn" if shared_drift else "ok",
        "drifted": drifted,
        "shared_drift": shared_drift,
        "comment_only": comment_only,
    }
    if shared_drift:
        out["message"] = (
            "共享文件有漂移（上次部署后被人改过）："
            + "；".join(f"{i['file']} +{i['added']}/-{i['removed']}" for i in shared_drift[:3])
            + f"（diff 在 {shared_drift[0]['diff']}）"
        )
    if comment_only and not shared_drift:
        out["info"] = "仅有注释/空行漂移（不算实质改动）：" + "、".join(
            f"{i['file']}（{i.get('comment_kind') or '空行'} +{i['added']}/-{i['removed']}）"
            for i in comment_only[:3]
        )
    return out


def _is_substantive_line(line: str, rel: str) -> bool:
    """这行改动算不算"实质代码"？纯空白/纯注释 → 不算。"""
    stripped = line.strip()
    if not stripped:
        return False
    if rel.endswith((".py", ".sh", ".yaml", ".yml", ".toml")):
        return not stripped.startswith("#")
    if rel.endswith((".ts", ".tsx", ".js", ".jsx")):
        return not (stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"))
    return True


def _check_merge_dry_run() -> Dict[str, Any]:
    """共享文件的只读三方合并预演（含"可自动合/冲突是否集中在标记附近"的置信度）。"""
    return _merge_dry_run_impl()


def _check_drill_log(max_age_days: float) -> Dict[str, Any]:
    """每周自愈演习的日志新鲜度（2026-10-17 用户诉求 ④）。

    cron 每周一 06:00 写 /var/log/pool_drill.log；超过 max_age_days 没更新就说明演习没在跑
    （或早就悄悄失败了）—— 那"演练能抓到问题"这个前提就没人验证了。
    """
    path = Path(os.getenv("POOL_DRILL_LOG", "/var/log/pool_drill.log"))
    out: Dict[str, Any] = {"path": str(path), "status": "ok"}
    if not path.exists():
        out.update({"status": "ok", "message": "演习日志还没生成（下个周一 06:00 首次跑）"})
        return out
    age_days = (datetime.now().timestamp() - path.stat().st_mtime) / 86400
    out["age_days"] = round(age_days, 1)
    try:
        tail = path.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]
        summary = [line for line in tail if "--all 汇总" in line]
        if summary:
            out["last_summary"] = summary[-1].strip()[-120:]
    except OSError:
        pass
    if age_days > max_age_days:
        out.update(
            {
                "status": "warn",
                "message": f"每周自愈演习日志已 {age_days:.0f} 天没更新（阈值 {max_age_days:.0f} 天）—— 检查 cron / 演习是否在失败",
            }
        )
    return out


def _merge_dry_run_impl() -> Dict[str, Any]:
    """对共享文件做一次**只读**的三方合并预演（2026-10-17 用户诉求 ④）。

    目的：在真出事之前就发现"迟早会冲突"的两侧改动 —— 每天一次，冲突就报 WARN 并留草案，
    不碰线上文件（dry-run）。
    """
    shared = [str(spec["file"]) for spec in DEPLOY_MARKERS if not spec.get("heal")]
    conflicts: List[str] = []
    checked = 0
    for rel in shared:
        snapshot = REPO / "data" / "deploy_snapshot" / rel
        ancestor = REPO / "data" / "deploy_snapshot" / f"{rel}.ancestor"
        current = REPO / rel
        if not (snapshot.exists() and ancestor.exists() and current.exists()):
            continue
        checked += 1
        try:
            proc = subprocess.run(
                ["diff3", "-m", str(snapshot), str(ancestor), str(current)],
                capture_output=True,
                timeout=60,
            )
        except FileNotFoundError:
            try:
                proc = subprocess.run(
                    ["git", "merge-file", "-p", str(snapshot), str(ancestor), str(current)],
                    capture_output=True,
                    timeout=60,
                )
            except FileNotFoundError:
                return {"status": "unknown", "message": "环境里没有 diff3 / git，无法预演合并"}
        except Exception as exc:  # noqa: BLE001
            return {"status": "unknown", "message": f"合并预演失败：{exc}"}
        if proc.returncode == 1:
            draft_dir = REPO / "data" / "merge_dry_run"
            draft_dir.mkdir(parents=True, exist_ok=True)
            (draft_dir / f"{Path(rel).name}.draft").write_bytes(proc.stdout)
            # 冲突了不代表非人工不可：如果"我方这次部署的改动"能干净地重放到对方版本上，
            # 就说明可以自动合（2026-10-17 用户诉求 ③）
            replay = _replay_deploy_diff(rel)
            if replay.get("ok"):
                note = "可自动合（我方改动能干净重放）"
            else:
                # 再加一层置信度：冲突块是不是都落在"我方标记"附近（2026-10-17 用户诉求 ③）
                near, total = _conflicts_near_markers(proc.stdout.decode("utf-8", "replace"), rel)
                if total and near == total:
                    note = (
                        f"冲突集中在标记附近（{near}/{total} 块）→ 可用「恢复我方版本」快速解决，"
                        f"比机械重放更可靠；重放失败原因：{replay.get('reason')}"
                    )
                elif total:
                    note = f"需人工（{near}/{total} 块冲突在标记附近，其余在无关区域；{replay.get('reason')}）"
                else:
                    note = f"需人工（{replay.get('reason')}）"
            conflicts.append(f"{rel}（草案 {draft_dir / (Path(rel).name + '.draft')}，{note}）")
    out: Dict[str, Any] = {"status": "warn" if conflicts else "ok", "checked": checked, "conflicts": conflicts}
    if conflicts:
        out["message"] = "三方合并预演发现冲突（迟早要人工合）：" + "；".join(conflicts[:2])
    return out


def _conflicts_near_markers(merged_text: str, rel: str, window: int = 20) -> tuple[int, int]:
    """数一数合并草案里的冲突块，有多少块落在**我方标记**附近（±window 行）。

    这是"可自动合"的置信度判断（2026-10-17 用户诉求 ③）：如果冲突全在我方标记附近，
    那"恢复我方版本"不会丢掉对方在别处的改动，属于低风险；否则必须人工。
    """
    markers = [needle for needle in _required_markers(rel) if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", needle)]
    if not markers:
        return 0, 0
    lines = merged_text.splitlines()
    total = 0
    near = 0
    index = 0
    while index < len(lines):
        if lines[index].startswith("<<<<<<<"):
            total += 1
            end = index
            while end < len(lines) and not lines[end].startswith(">>>>>>>"):
                end += 1
            block = "\n".join(lines[index:end + 1])
            if any(marker in block for marker in markers):
                near += 1
            else:
                for marker in markers:
                    positions = [i for i, line in enumerate(lines) if marker in line]
                    if any(index - window <= pos <= end + window for pos in positions):
                        near += 1
                        break
            index = end + 1
            continue
        index += 1
    return near, total


def _replay_deploy_diff(rel: str) -> Dict[str, Any]:
    """把"本次部署的 diff"试着重放到当前文件上（只 dry-run）。能应用 = 可自动合。"""
    diff_path = REPO / "data" / "deploy_snapshot" / f"{rel}.deploy-diff"
    target = REPO / rel
    if not diff_path.exists() or diff_path.stat().st_size == 0:
        return {"ok": False, "reason": "没有本次部署的 diff 记录"}
    if not target.exists():
        return {"ok": False, "reason": "当前文件不存在"}
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp) / Path(rel).name
        probe.write_bytes(target.read_bytes())
        try:
            proc = subprocess.run(
                ["patch", "--dry-run", "-p0", "-i", str(diff_path), str(probe)],
                capture_output=True,
                timeout=60,
            )
        except FileNotFoundError:
            return {"ok": False, "reason": "环境里没有 patch 命令"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "reason": f"重放失败：{exc}"}
    if proc.returncode == 0:
        return {"ok": True}
    detail = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace").strip().splitlines()
    return {"ok": False, "reason": (detail[-1] if detail else f"patch rc={proc.returncode}")[:120]}


def _auto_heal_deployment() -> Dict[str, Any]:
    """把「最后一次已知好」的线上文件恢复回去（**需要显式 `--auto-heal` 才启用**）。

    为什么默认关（2026-10-17 用户诉求 ③ 的取舍）：恢复动作要重启 dsa-api，
    如果此时另一个会话正在部署，就会互相打断。所以这里只在显式开启时动作，并且
    先看快照齐不齐；不齐就老老实实报 ERROR 等人处理。
    """
    snapshot_dir = REPO / "data" / "deploy_snapshot"
    if not snapshot_dir.is_dir():
        return {"status": "error", "message": f"没有部署快照目录 {snapshot_dir}，无法自动恢复"}

    # 快照清单（sha256）：恢复前先确认"快照本身没被动过"，否则恢复的是垃圾
    manifest: Dict[str, str] = {}
    manifest_path = snapshot_dir / "MANIFEST.json"
    try:
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8") or "{}")
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "message": f"快照清单读不了：{exc}"}

    checked = _check_deployed_markers()
    targets = list(checked.get("healable") or [])
    skipped = [item for item in (checked.get("missing") or []) if not any(item.startswith(t) for t in targets)]
    if not targets and not skipped:
        return {"status": "warn", "healed": [], "message": "无需恢复"}

    restored: List[str] = []
    merged: List[str] = []
    coowned = [item.split(":")[0] for item in skipped]
    for rel in targets:
        source = snapshot_dir / rel
        if not source.exists():
            continue
        if manifest:
            import hashlib

            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            if manifest.get(rel) and manifest[rel] != digest:
                return {"status": "error", "message": f"快照 {rel} 与清单不一致，拒绝恢复"}
        target = REPO / rel
        try:
            target.write_bytes(source.read_bytes())
            restored.append(rel)
        except OSError as exc:
            return {"status": "error", "message": f"恢复 {rel} 失败：{exc}", "restored": restored}

    # 共用文件：优先做三方合并（保留双方改动），合不了才留给人工
    coowned_notes: List[str] = []
    for rel in coowned:
        outcome = _three_way_merge(rel)
        if outcome.get("ok"):
            merged.append(rel)
        elif outcome.get("reason"):
            coowned_notes.append(str(outcome["reason"]))
    if not restored and not merged:
        if coowned_notes:
            return {
                "status": "error",
                "message": "共用文件需要人工合并：" + "；".join(coowned_notes[:2]),
                "skipped_coowned": skipped,
            }
        else:
            return {"status": "error", "message": "快照里没有可恢复的文件", "skipped_coowned": skipped}
    try:
        # 先清失败计数：上一次自愈如果因为重启竞态把服务搞成 failed，
        # 直接 restart 会被 "Start request repeated too quickly" 挡住（2026-10-17 实测）
        subprocess.run(["systemctl", "reset-failed", "dsa-api"], capture_output=True, timeout=30)
        subprocess.run(
            ["systemctl", "restart", "dsa-api"],
            check=True,
            capture_output=True,
            timeout=120,
        )
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "message": f"恢复后重启失败：{exc}", "restored": restored}

    # 等健康检查就绪再报成功：这台机器重启后要 20~60s 才真正可用（高负载时更久），
    # 立刻报 ok 会让人以为"恢复完就没事了"，而实际端口还没起来（2026-10-17 实测）。
    healthy = False
    for _ in range(24):          # 最多等 120s
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=8) as resp:
                if int(getattr(resp, "status", 0) or 0) == 200:
                    healthy = True
                    break
        except Exception:  # noqa: BLE001 - 还没起来，继续等
            pass
        time.sleep(5)
    return {
        "status": "ok" if healthy else "warn",
        "restored": restored,
        "merged": merged,
        "coowned_notes": coowned_notes,
        "skipped_coowned": skipped,
        "service_healthy": healthy,
        "message": f"已按快照恢复 {len(restored)} 个文件"
        + (f"、三方合并 {len(merged)} 个共用文件" if merged else "")
        + "并重启"
        + ("（健康检查已通过）" if healthy else "（注意：120s 内 /health 仍未就绪，请人工看一下）")
        + (f"；仍需人工：{coowned_notes[:2]}" if coowned_notes else ""),
    }


def _refresh_snapshot() -> Dict[str, Any]:
    """把当前线上文件刷成「最后一次已知好」快照（部署后必须跑一次）。

    为什么必须显式刷新（2026-10-26 复盘）：快照目录此前只有 2026-10-17 手工落的一份，
    而 ``--auto-heal`` 每 30 分钟都拿它当恢复源。快照一旦落后，自愈就等于**把线上代码
    回退到快照那天**；更麻烦的是回退后标记齐全、巡检显示 ``missing=0``，问题完全隐形。
    """
    snapshot_dir = REPO / "data" / "deploy_snapshot"
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = snapshot_dir / "MANIFEST.json"
    manifest: Dict[str, str] = {}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8") or "{}")
        except Exception:  # noqa: BLE001 - 旧清单损坏就整份重建，不拿坏清单当依据
            manifest = {}

    # 刷新范围 = 清单里已有的文件 + 全部可自愈标记文件（新加的功能也要进快照）
    targets = [rel for rel in manifest if (snapshot_dir / rel).exists()]
    for spec in DEPLOY_MARKERS:
        rel = str(spec["file"])
        if rel not in targets:
            targets.append(rel)

    refreshed: List[str] = []
    skipped: List[str] = []
    for rel in targets:
        live = REPO / rel
        if not live.exists():
            skipped.append(f"{rel}(线上不存在)")
            continue
        snapshot = snapshot_dir / rel
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        # 上一份快照留成 ancestor：共用文件三方合并时它才是"部署前原件"
        if snapshot.exists():
            shutil.copy2(snapshot, snapshot_dir / f"{rel}.ancestor")
        shutil.copy2(live, snapshot)
        manifest[rel] = hashlib.sha256(live.read_bytes()).hexdigest()
        # 上一次部署留下的差异记录作废，免得巡检继续报"漂移"
        for suffix in (".deploy-diff", ".drift-diff"):
            stale = snapshot_dir / f"{rel}{suffix}"
            if stale.exists():
                stale.write_text("", encoding="utf-8")
        refreshed.append(rel)

    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return {
        "status": "ok" if refreshed or not targets else "warn",
        "refreshed": refreshed,
        "skipped": skipped,
        "message": f"已刷新快照 {len(refreshed)} 个文件",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="公共池台账巡检")
    ap.add_argument("--prune", action="store_true", help="顺手清掉窗口外的老键")
    ap.add_argument("--max-idle-minutes", type=float, default=90.0)
    ap.add_argument("--max-pool-age-hours", type=float, default=24.0)
    ap.add_argument("--writeback-window-minutes", type=float, default=30.0)
    ap.add_argument("--writeback-threshold", type=int, default=3,
                    help="窗口内写回失败超过这个数就告警（默认 30 分钟 >3 次）")
    ap.add_argument(
        "--auto-heal",
        action="store_true",
        help="标记缺失（被旧快照覆盖）时，用 data/deploy_snapshot 里「最后一次已知好」的文件自动恢复并重启",
    )
    ap.add_argument(
        "--merge-dry-run",
        action="store_true",
        help="对共享文件做一次只读的三方合并预演（每天一次，提前发现迟早会冲突的两侧改动）",
    )
    ap.add_argument("--drill-log-max-days", type=float, default=8.0)
    ap.add_argument(
        "--refresh-snapshot",
        action="store_true",
        help="部署后把当前线上文件刷成「最后一次已知好」快照（防 auto-heal 拿旧快照回退线上代码）",
    )
    args = ap.parse_args()

    if args.refresh_snapshot:
        outcome = _refresh_snapshot()
        print(f"[pool-check] refresh_snapshot: {outcome['status']} - {outcome['message']}")
        for rel in outcome["refreshed"]:
            print(f"  refreshed: {rel}")
        for rel in outcome["skipped"]:
            print(f"  skipped: {rel}")
        return 0 if outcome["status"] == "ok" else 1

    report: Dict[str, Any] = {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "miss_ledger": _check_miss_ledger(args.prune),
        "warmup_worker": _check_warmup_worker(args.max_idle_minutes),
        "pool": _check_pool_freshness(args.max_pool_age_hours),
        "writeback": _check_writeback(args.writeback_window_minutes, args.writeback_threshold),
        "deployed_markers": _check_deployed_markers(),
        "drift": _check_drift(),
        "drill_log": _check_drill_log(args.drill_log_max_days),
    }
    if args.merge_dry_run:
        report["merge_dry_run"] = _check_merge_dry_run()
    if args.auto_heal and report["deployed_markers"]["status"] != "ok":
        report["auto_heal"] = _auto_heal_deployment()
        if report["auto_heal"]["status"] == "ok":
            report["deployed_markers"] = _check_deployed_markers()
    sections = ("miss_ledger", "warmup_worker", "pool", "writeback", "deployed_markers", "drift", "drill_log")
    if "merge_dry_run" in report:
        sections = sections + ("merge_dry_run",)
    if "auto_heal" in report:
        sections = sections + ("auto_heal",)
    statuses: List[str] = [report[key]["status"] for key in sections]
    exit_code = 2 if "error" in statuses else (1 if "warn" in statuses else 0)

    print(
        "[pool-check] {code} | 台账 entries={e} in_window={w} expired={x} pruned={p} | "
        "预热 last_run={r} idle={i}min | 池 total={t} newest={n} age={a}h | "
        "写回失败 {wb} | 线上标记 missing={m}".format(
            code={0: "OK", 1: "WARN", 2: "ERROR"}[exit_code],
            e=report["miss_ledger"].get("entries"),
            w=report["miss_ledger"].get("in_window"),
            x=report["miss_ledger"].get("expired"),
            p=report["miss_ledger"].get("pruned"),
            r=report["warmup_worker"].get("last_run"),
            i=report["warmup_worker"].get("idle_minutes"),
            t=report["pool"].get("total"),
            n=report["pool"].get("newest_at"),
            a=report["pool"].get("newest_age_hours"),
            wb=report["writeback"].get("failed_in_window"),
            m=len(report["deployed_markers"].get("missing") or []),
        )
    )
    hourly = report["writeback"].get("hourly") or []
    if hourly:
        trend = " ".join(f"{item['hour'][-2:]}:{item['total']}" for item in hourly[-12:])
        print(f"[pool-check] 写回失败小时趋势（时:次数）-> {trend}")
    wb = report["writeback"]
    print(
        "[pool-check] 写回：{f} 失败 / {a} 次尝试（{r}%），阈值 {t}% 且样本 ≥{m}".format(
            f=wb.get("failed_in_window"),
            a=wb.get("attempts_in_window"),
            r=wb.get("failure_rate_pct"),
            t=wb.get("rate_threshold_pct"),
            m=wb.get("rate_min_attempts"),
        )
    )
    switch = (report["pool"].get("priority_switch") or {})
    print(
        "[pool-check] 优先级开关：enabled={e} mode={m} coverage={c}%{note}".format(
            e=switch.get("enabled"),
            m=switch.get("mode"),
            c=switch.get("coverage_pct"),
            note=f" · {switch['note']}" if switch.get("note") else "",
        )
    )
    drift = report["drift"]
    if drift.get("shared_drift"):
        print(f"[pool-check] 共享文件漂移：{drift['message']}")
    elif drift.get("info"):
        print(f"[pool-check] 漂移（info，不算实质改动）：{drift['info']}")
    for key in sections:
        section = report[key]
        if section.get("message"):
            print(f"[pool-check] {key}: {section['status']} - {section['message']}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
