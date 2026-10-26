# -*- coding: utf-8 -*-
"""部署快照刷新的回归测试。

背景（2026-10-26）：``data/deploy_snapshot`` 停在 2026-10-17，而
``check_pool_ledgers.py --auto-heal``（cron 每 30 分钟）把它当恢复源，
于是线上代码会被静默回退到快照那天，且回退后巡检显示 ``missing=0``、问题隐形。
"""

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

import check_pool_ledgers as cpl  # noqa: E402


def _seed(tmp_path: Path) -> Path:
    """造一个最小仓库：一个线上文件 + 一份落后快照。"""
    live = tmp_path / "src" / "services" / "pool_analysis_cache.py"
    live.parent.mkdir(parents=True)
    live.write_text("queue_warmup_snapshot = 1\nrecord_writeback_failure = 1\n", encoding="utf-8")

    snapshot_dir = tmp_path / "data" / "deploy_snapshot"
    stale = snapshot_dir / "src" / "services" / "pool_analysis_cache.py"
    stale.parent.mkdir(parents=True)
    stale.write_text("legacy = True\n", encoding="utf-8")
    (snapshot_dir / "src" / "services" / "pool_analysis_cache.py.drift-diff").write_text(
        "+ some drift\n", encoding="utf-8"
    )
    (snapshot_dir / "MANIFEST.json").write_text(
        json.dumps({"src/services/pool_analysis_cache.py": "0" * 64}), encoding="utf-8"
    )
    return snapshot_dir


def test_refresh_snapshot_replaces_stale_copy(tmp_path, monkeypatch):
    snapshot_dir = _seed(tmp_path)
    monkeypatch.setattr(cpl, "REPO", tmp_path)

    outcome = cpl._refresh_snapshot()

    rel = "src/services/pool_analysis_cache.py"
    snapshot = snapshot_dir / rel
    live = tmp_path / rel
    assert outcome["status"] == "ok"
    assert rel in outcome["refreshed"]
    # 快照内容 == 线上内容，不再是被覆盖的旧版
    assert snapshot.read_bytes() == live.read_bytes()
    # 旧快照留成 ancestor，供共用文件三方合并当 base
    assert (snapshot_dir / f"{rel}.ancestor").read_text(encoding="utf-8") == "legacy = True\n"
    # 清单按实际内容重算
    manifest = json.loads((snapshot_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    assert manifest[rel] == hashlib.sha256(live.read_bytes()).hexdigest()
    # 旧漂移记录作废，避免巡检继续报"被人改过"
    assert (snapshot_dir / f"{rel}.drift-diff").read_text(encoding="utf-8") == ""


def test_refresh_snapshot_survives_corrupted_manifest(tmp_path, monkeypatch):
    snapshot_dir = _seed(tmp_path)
    (snapshot_dir / "MANIFEST.json").write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(cpl, "REPO", tmp_path)

    outcome = cpl._refresh_snapshot()

    assert outcome["status"] == "ok"
    manifest = json.loads((snapshot_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    assert "src/services/pool_analysis_cache.py" in manifest
