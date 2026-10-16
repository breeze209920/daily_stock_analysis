# 部署约定（共享服务器，多会话）

> 背景（2026-10-17）：这台服务器上**不止一个会话在部署**，而且大家共用同一份本地仓库
> `daily_stock_analysis_clean`。当天 01:57 发生过一次事故：另一个会话用它自己**较早的快照**
> 覆盖了我刚上线的 5 个文件 —— 语法检查正常、日志正常，但接口行为是旧的，
> 直到用 md5/标记比对才发现。

## 四条约定

1. **先拿锁，再动手**
   ```bash
   scripts/deploy_lock.sh run -- ./deploy_round10.sh     # 拿锁 → 执行 → 自动释放
   scripts/deploy_lock.sh status                          # 看谁在部署
   ```
   锁只约束愿意用的人，但能把"同时改同一批文件"变得可见（`/var/lock/dsa-deploy.lock.info`）。
   · **只有 `run` 模式真正持锁**：flock 的锁属于进程 fd，脚本退出即释放，所以没有
     `acquire`/`release` 那种分步用法（曾经那样实现过，实际拿不住）。要"先拿锁再干活"，
     就把整段命令交给 `run`。人工回合记得把 `DSA_DEPLOY_WHO` 写成能认出会话的名字。
   · **push 部署现在也参与同一把锁**（`scripts/deploy_hook_post_receive.sh`）：拿到锁才检出，
     并把自己的"谁/哪个提交"写进同一个 `.info`。它在等不到锁（默认 300s）时**仍会继续**，
     因为 refs 在钩子之前就已更新，退出会让这次改动永远不被检出——此时会在
     `/var/log/dsa-deploy.log` 留一条"违反约定"的记录，事后可查。

2. **快照要在部署那一刻取，不要用几小时前的包**
   事故的根因就是"包是旧的"。打 tar / 拷贝到 `/tmp` 前先 `date`，并确认要装的文件
   mtime 晚于你最后一次编辑。

3. **按文件装，装完立刻验标记**
   不要"整目录覆盖"。装完马上校验本轮特有的字符串，缺一个就失败退出，例如：
   ```bash
   grep -c -F 'record_writeback_failure' src/services/pool_analysis_cache.py   # 期望 ≥1
   ```
   重启之后再验一次（覆盖可能发生在"装完"和"重启"之间）。

   更强的做法是**按 blob 哈希比对**（整文件字节级，且顺带暴露"多出来的文件"）——
   已落成闸门脚本 `scripts/dsa_pre_deploy_gate.sh`（安装到 `/root/dsa_pre_deploy_gate.sh`）：
   钩子在**检出后**和**重启后**各调一次，人工回合（`scripts/deploy_workspace.py`）也会调它。
   它把本次部署改动的文件与 `main` 的 blob 硬比对（不一致 → 退出 1，钩子回滚且不重启），
   其余漂移只打印不拦（别人手工装的 WIP 是常态）：
   ```bash
   export GIT_DIR=/root/daily_stock_analysis.git GIT_WORK_TREE=/root/daily_stock_analysis
   DSA_GATE_CHANGED="src/storage.py api/v1/router.py" DSA_GATE_LABEL=manual \
     /root/dsa_pre_deploy_gate.sh          # 期望最后一行是「通过」
   ```

4. **改共享文件前先备份**
   `cp <file> /root/_refactor_backup-<主题>-$(date +%Y%m%d-%H%M)/` —— 这台机器的既有习惯，
   遇到互相覆盖时它就是唯一的退路。

## 共享文件名单（最容易互相踩到）

| 文件 | 谁在改 |
|---|---|
| `src/storage.py` | 公共池、平台数据层 |
| `src/config.py` / `src/core/config_registry.py` | 配置中心 |
| `api/v1/router.py` | 各端点注册 |
| `api/v1/endpoints/history.py` | 历史详情 / 个股栏 |
| `static/**` | 前端（**每次构建都会换哈希文件名**，别用什么"上一版"的包覆盖） |

## 万一还是被覆盖了

```bash
# 1) 看工作区与 main 的漂移（应用目录本身没有 .git，必须带 GIT_DIR/GIT_WORK_TREE）
export GIT_DIR=/root/daily_stock_analysis.git GIT_WORK_TREE=/root/daily_stock_analysis
git status --porcelain | grep '^ M' || echo '无被修改的跟踪文件'
# 2) 查自己那几个文件里的标记还在不在
scripts/check_pool_ledgers.py        # 里有 deployed markers 巡检，缺了会报 ERROR
# 3) 重新上线（脚本自带"装完验标记 + 重启后再验"）
```
