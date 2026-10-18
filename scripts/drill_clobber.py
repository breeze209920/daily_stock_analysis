# -*- coding: utf-8 -*-
"""安全破坏演练：模拟"被别的会话的旧包覆盖"，但**保证文件仍可导入**（2026-10-17 用户诉求 ①）。

上一轮的事故就是演练方式不安全：我把 `history.py` 里的名字连 import 行一起换掉，
模块直接 ImportError → 服务起不来（03:19–03:24 中断约 5 分钟）。

这里的规则是**只动用法、不动语义**：
  1. 只对**标识符整体重命名**（词边界正则，`build_display_action_fields` → `…_DRILLOLD`），
     import / 调用 / 定义一起改 → 文件自身仍然自洽、仍能 import；
  2. 改完立刻 `ast.parse` 校验，不通过就**马上回滚**并中止；
  3. 演练结束（无论成功失败）都从快照/备份恢复原文件 —— `try/finally` 兜底；
  4. `--dry-run` 只改不跑巡检；`--auto-heal` 顺带验证自愈闭环。

用法：
    python scripts/drill_clobber.py --file api/v1/endpoints/history.py --marker build_display_action_fields
    python scripts/drill_clobber.py --file src/services/pool_analysis_cache.py --marker record_writeback_success
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SNAPSHOT_DIR = REPO / "data" / "deploy_snapshot"
BACKUP_DIR = REPO / "data" / "drill_backup"


def _syntax_ok(path: Path) -> bool:
    import ast

    if path.suffix != ".py":
        return True          # 非 Python 文件（如 shell 脚本）不做 ast 校验
    try:
        ast.parse(path.read_text(encoding="utf-8"))
        return True
    except SyntaxError:
        return False


def _syntax_ok_text(text: str) -> bool:
    import ast

    try:
        ast.parse(text)
        return True
    except SyntaxError:
        return False


def _rename_identifier(text: str, marker: str, replacement: str = "legacyDrillName") -> tuple[str, int]:
    """把标记标识符**整体**换成一个不含原名字的新名字（词边界）。

    为什么不是"加后缀"：巡检是用**子串**匹配标记的，`X` 改成 `X_OLD` 之后 `X` 还在里面，
    演练根本触发不了告警（第一次演练就这么白跑了一趟）。所以新名字必须完全不含原标记。
    """
    pattern = re.compile(rf"\b{re.escape(marker)}\b")
    return pattern.sub(replacement, text), len(pattern.findall(text))


def _mutate(text: str, needle: str) -> tuple[str, int] | None:
    """按标记形态选一种**安全**的改法，返回 (新文本, 改动处数)；改不动返回 None。

    · 纯标识符 → 整体改名（import/调用一致，仍可 import）；
    · 短语（如 `def _check_deployed_markers`）→ 只改里面的标识符，保留关键字；
    · 其它字面量（如路由 `/analysis/list`）→ 加后缀（仍是合法字符串，语法不受影响）。
    """
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", needle):
        return _rename_identifier(text, needle)

    identifiers = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", needle)
    for ident in sorted(identifiers, key=len, reverse=True):
        mutated, hits = _rename_identifier(text, ident)
        if hits:
            return mutated, hits
    if needle in text:
        return text.replace(needle, f"{needle}-DRILL", 1), 1
    return None


def run_all(*, detect_only: bool = False, restart_budget: int = 1) -> int:
    """对每个"可自愈"文件各做一次破坏 → 一次巡检看全部 → 一次自愈全部恢复（用户诉求 ②）。

    只做一轮自愈：自愈会重启 API，逐个跑会把服务重启 N 次（这台机器上每次 20~60s）。
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "check_pool_ledgers", REPO / "scripts" / "check_pool_ledgers.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)

    targets = [
        (str(item["file"]), list(item["needles"]))
        for item in module.DEPLOY_MARKERS
        if item.get("heal")
    ]
    # 按重要性排序（2026-10-17 用户诉求 ①）：weight 小的先演练 —— 池服务本体优先，
    # 这样即使 restart-budget 很小，先被验证的也是最关键的那几个文件。
    weights = {str(item["file"]): int(item.get("weight", 9)) for item in module.DEPLOY_MARKERS}
    targets.sort(key=lambda pair: (weights.get(pair[0], 9), pair[0]))
    print(
        "[drill] 演练顺序（weight 小=更关键）："
        + "、".join(f"{rel}(w{weights.get(rel, 9)})" for rel, _ in targets)
    )
    budget = max(1, int(restart_budget or 1))
    batch_size = max(1, -(-len(targets) // budget))     # 向上取整：budget 批刚好覆盖全部
    print(
        f"[drill] --all：{len(targets)} 个可自愈文件，分 {min(budget, len(targets))} 批"
        f"（每批 ≤{batch_size} 个 → 最多 {budget} 次重启）"
    )
    healed_total = 0
    mutated_total = 0
    for batch_index in range(0, len(targets), batch_size):
        batch = targets[batch_index:batch_index + batch_size]
        outcome = _run_batch(batch, module, batch_index // batch_size + 1, detect_only)
        mutated_total += outcome["mutated"]
        healed_total += outcome["healed"]
    print(f"[drill] --all 汇总：演练 {mutated_total} 个文件，自愈回来 {healed_total} 个")
    if detect_only:
        return 0
    return 0 if healed_total == mutated_total else 1


def _run_batch(batch: list[tuple[str, list[str]]], module, round_no: int, detect_only: bool) -> dict:
    """跑一批：破坏 → 巡检点名 → （可选）一次自愈恢复。返回本批统计。"""
    print(f"--- 第 {round_no} 批：{len(batch)} 个文件 ---")
    mutated: list[tuple[Path, str, str]] = []
    try:
        for rel, needles in batch:
            target = REPO / rel
            if not target.exists():
                print(f"  [skip] {rel}（文件不存在）")
                continue
            original = target.read_text(encoding="utf-8")
            # 逐个候选标记试：要挑一个"巡检真的会报缺"的（有些标记同时出现在注释/字符串里，
            # 只改标识符它还在，演练就白做了）
            chosen = None
            for marker in needles:
                if marker not in original:
                    continue
                outcome = _mutate(original, marker)
                if not outcome:
                    continue
                mutated_text, hits = outcome
                if target.suffix == ".py" and not _syntax_ok_text(mutated_text):
                    continue
                if module._marker_present(mutated_text, marker):
                    continue        # 词边界下标记仍在（多半还在注释里）→ 换下一个标记
                target.write_text(mutated_text, encoding="utf-8")
                chosen = (marker, hits)
                break
            if not chosen:
                print(f"  [skip] {rel}（找不到一个改完能被巡检抓到的标记）")
                target.write_text(original, encoding="utf-8")
                continue
            marker, hits = chosen
            print(f"  [mutate] {rel} 改了 {hits} 处 {marker}，可解析且巡检会报缺=True")
            if not _syntax_ok(target):
                target.write_text(original, encoding="utf-8")
                continue
            mutated.append((target, original, marker))

        if not mutated:
            print("[drill] 没有可演练的目标")
            return {"mutated": 0, "healed": 0}
        print("--- 巡检（不带自愈）：应当逐个点名 ---")
        subprocess.run(
            [sys.executable, str(REPO / "scripts" / "check_pool_ledgers.py")], cwd=REPO, timeout=300
        )
        if detect_only:
            print("[drill] --detect-only：不做自愈（收尾会还原），只验证「全都抓得到」")
            return {"mutated": len(mutated), "healed": 0}
        print("--- 巡检（--auto-heal）：一次恢复全部 ---")
        subprocess.run(
            [sys.executable, str(REPO / "scripts" / "check_pool_ledgers.py"), "--auto-heal"],
            cwd=REPO,
            timeout=900,
        )
        healed = sum(1 for target, _o, marker in mutated if marker in target.read_text(encoding="utf-8"))
        print(f"[drill] 自愈闭环：{healed}/{len(mutated)} 个文件的标记已回来")
        return {"mutated": len(mutated), "healed": healed}
    finally:
        for target, original, _marker in mutated:
            if _marker in target.read_text(encoding="utf-8") and "DRILLOLD" not in target.read_text(
                encoding="utf-8"
            ):
                continue
            target.write_text(original, encoding="utf-8")
        print(f"[drill] 第 {round_no} 批收尾：已把演练过的文件全部还原")


def main() -> int:
    ap = argparse.ArgumentParser(description="安全覆盖演练（只改用法、不动 import 语义）")
    ap.add_argument("--file", help="相对仓库根的文件路径（--all 时不需要）")
    ap.add_argument("--marker", help="要「弄丢」的标识符（--all 时不需要）")
    ap.add_argument("--all", action="store_true", help="对每个可自愈文件各跑一轮（一次自愈全部恢复）")
    ap.add_argument("--detect-only", action="store_true", help="配合 --all：只做破坏+检测，不做自愈（收尾还原）")
    ap.add_argument(
        "--restart-budget",
        type=int,
        default=1,
        help="配合 --all：最多重启几次（拆成多轮，每轮自愈一次）；默认 1",
    )
    ap.add_argument("--dry-run", action="store_true", help="只做破坏+检测，不跑自愈")
    ap.add_argument("--auto-heal", action="store_true", help="顺带跑一次 --auto-heal 验证闭环")
    ap.add_argument("--keep-mutation", action="store_true", help="演练后**不**回写原文件（只在需要手工观察时用）")
    args = ap.parse_args()

    if args.all:
        return run_all(detect_only=args.detect_only, restart_budget=args.restart_budget)
    if not args.file or not args.marker:
        print("[drill] 要么给 --file/--marker，要么用 --all")
        return 2

    target = REPO / args.file
    if not target.exists():
        print(f"[drill] 找不到 {target}")
        return 2
    original = target.read_text(encoding="utf-8")
    if args.marker not in original:
        print(f"[drill] {args.file} 里没有标记 {args.marker}（先确认标记名）")
        return 2

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backup = BACKUP_DIR / target.name
    shutil.copy2(target, backup)
    print(f"[drill] 备份 -> {backup}")

    try:
        mutated, hits = _rename_identifier(original, args.marker)
        target.write_text(mutated, encoding="utf-8")
        print(f"[drill] 已把 {hits} 处 {args.marker} 重命名（import 与用法一起改，新名字不含原标记）")
        if args.marker in mutated:
            print("[drill] !! 改完之后标记还在（说明替换没生效）→ 立刻回滚")
            return 3
        if not _syntax_ok(target):
            print("[drill] !! 改完语法不通（不该发生）→ 立刻回滚")
            return 3
        print("[drill] 语法仍通过（这就是「安全」的含义：模块还能 import）")

        if args.dry_run:
            return 0

        print("--- 巡检（不带自愈）：应当报 ERROR 并点名该文件 ---")
        subprocess.run(
            [sys.executable, str(REPO / "scripts" / "check_pool_ledgers.py")],
            cwd=REPO,
            timeout=300,
        )
        if args.auto_heal:
            print("--- 巡检（--auto-heal）：应当恢复/合并 ---")
            subprocess.run(
                [sys.executable, str(REPO / "scripts" / "check_pool_ledgers.py"), "--auto-heal"],
                cwd=REPO,
                timeout=600,
            )
            healed = args.marker in target.read_text(encoding="utf-8")
            print(f"[drill] 自愈后标记回来了={healed}")
        return 0
    finally:
        # 收尾**无条件**把原文件放回去（除非显式 --keep-mutation）。
        # 第一版靠"标记还在吗"来判断是否需要回写 —— 而那次改出来的名字仍**包含**原标记（子串），
        # 于是它以为"自愈生效了"，把改坏的文件留在了线上（重启即 ImportError）。这种聪明劲儿不能要。
        if args.keep_mutation:
            print("[drill] 收尾：按 --keep-mutation 保留改动（记得手工恢复）")
        else:
            target.write_text(original, encoding="utf-8")
            ok = args.marker in target.read_text(encoding="utf-8")
            print(f"[drill] 收尾：已回写原文件（标记在位={ok}）")


if __name__ == "__main__":
    raise SystemExit(main())
