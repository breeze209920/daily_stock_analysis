# 多工具代码同步与版本一致性规范

## 目标

同一份业务代码可能在 Codex、其他 AI 工具、本地终端和服务器部署任务之间流转。
为了避免各工具分别上传文件造成代码断层，本项目以 Git 提交作为唯一代码版本，
以部署清单作为运行环境校验凭据。

## 单一版本源

1. 本地 `main` 分支是开发版本源。所有功能、配置模板和依赖清单先提交到 Git。
2. 服务器 `/root/daily_stock_analysis` 是部署目录，不作为人工编辑目录。
3. `/root/daily_stock_analysis.git` 是服务器裸库，`post-receive` 钩子负责检出和重启。
4. 前端 `static/` 和运行时 `.env`、`data/`、`logs/`、`.venv/` 不纳入 Git。
5. 每次发布必须记录 Git SHA 与代码树 SHA256；存在未提交文件时必须标记为 `dirty`。

## 环境隔离

- `.env.example` 纳入版本控制并随代码同步。
- 真实 `.env` 只保留环境差异和敏感值，不覆盖、不打印、不提交。
- 校验器只比较 `.env` 的变量名集合；变量值允许本地、预发、生产不同。
- `data/`、`logs/`、`reports/`、`static/`、`.venv/`、`node_modules/` 不参与代码对齐。

## 标准发布流程

```bash
git status
git add <files>
git commit -m "feat: describe the release"
python scripts/deploy.py --frontend
```

`scripts/deploy.py` 会依次执行：

1. 推送后端提交到服务器裸库。
2. 等待服务器钩子检出并完成健康检查。
3. 构建并原子发布前端静态资源。
4. 校验本地与服务器的代码树、前端入口是否一致。

紧急情况下才可使用文件同步：

```bash
python scripts/deploy_workspace.py
python scripts/deploy_frontend.py --skip-build
python scripts/check_code_alignment.py --check-frontend --check-env-keys
```

文件同步必须带远端备份和自动回滚，并在完成后提交同一批文件到 Git。

## 一致性检查

```bash
python scripts/check_code_alignment.py --check-frontend
python scripts/check_code_alignment.py --write-manifest release-manifest.json
```

检查内容：

- 本地与服务器的 Python、API、前端源码哈希；
- `requirements*.txt`、`.env.example` 和部署脚本哈希；
- 前端活动入口 `index-*.js`；
- 可选检查 `.env` 变量名结构。

任何 `missing`、`extra` 或 `content differs` 都表示存在版本断层，不允许继续发布。

## 多工具协作规范

1. 开始工作前执行 `git fetch`、`git status`，确认当前分支和未提交文件。
2. 不直接在服务器修改代码；服务器只接受 Git 检出或带清单的原子发布。
3. 不同工具之间通过 Git 提交交接，不通过手工压缩包交接。
4. 每次部署前使用同一份依赖清单；依赖变化必须提交 `requirements*.txt` 并重装远端虚拟环境。
5. 发布完成后保留最新两个前端备份和最近五个运行时备份，其余旧包定期清理。
6. 出现断层时先运行对齐检查，再按 `missing`、`differs` 文件做最小恢复，不整仓覆盖数据目录。

## 服务器目录约定

| 路径 | 是否版本化 | 说明 |
| --- | --- | --- |
| `/root/daily_stock_analysis` | Git 检出 | 应用运行目录 |
| `/root/daily_stock_analysis.git` | Git 裸库 | 后端 deploy remote |
| `/root/daily_stock_analysis/.env` | 否 | 生产环境敏感配置 |
| `/root/daily_stock_analysis/static` | 构建产物 | 由前端部署脚本原子替换 |
| `/root/dsa_static_backup` | 回滚产物 | 保留最近前端备份 |
| `/root/dsa_workspace_backups` | 回滚产物 | 保留最近运行时备份 |
