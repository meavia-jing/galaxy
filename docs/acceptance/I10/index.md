# I10 验收索引（全量验证与交付审核）

迭代：I10｜开工：2026-12-03 18:55｜计划：[`docs/plans/I10.md`](../../plans/I10.md)｜交接：待创建（收尾时）

> 判定规则：AI 只登记「AI 已交付」与可复核证据，**不预填人工结论**；项目所有者判定后由 AI 原样转录到本表与任务记录。
> 证据分级：E1 自动化可复现 / E2 实测（含机器与版本）/ E3 截图观察 / E4 文字声明（不得单独支撑验收）。

## 1 任务状态

| 任务 | 内容 | AI 交付 | 人工审核 | 记录 |
| --- | --- | --- | --- | --- |
| I10-T01 | 需求追踪和端到端回归 | ✅ 2026-12-03（14 行追踪表 + trace-check + 交易分支补测 + 16 条 E2E） | 🚧 **人工 6/10**（2026-12-04：步骤 1~6 已记证据，订单 `20261204041945DB2FAE` 已 completed、评价 `id=134` pending；7~10 待执行，见 [端到端回归](端到端回归.md) §2.2/§4） | [需求追踪表](需求追踪表.md)、[端到端回归](端到端回归.md) |
| I10-T02 | 性能与并发验证 | ✅ 2026-12-04（320.6 req/s、读 P95 387.1ms、写 P95 405.5ms、错误率 0、并发 54 passed；3→9 workers 调优后达标） | ✅ 2026-12-04 通过（5 项判定见 [性能报告 §8](../../testing/性能报告.md#8-人工判定2026-12-04项目所有者)，项目所有者原话「全部通过」） | [性能报告](../../testing/性能报告.md) |
| I10-T03 | 安全、浏览器和数据库兼容 | ✅ 2026-12-04（安全自查 28/28；MariaDB 10.11.14 与 MySQL 8.0.46 各 50 迁移/35 表/423 passed、结构差异 0；Chrome 158.0.8127.89 / Edge 158.0.4370.45 / Firefox 132.0；布局 3×4×8 = 96/96） | ✅ 2026-12-04 通过（13 条边界全部接受，3 条带上线前条件：限流接 Redis、真机抽查 iOS/Android、MySQL 8 驱动按部署文档改；另补 43/43 视图权限静态兜底） | [安全自查](安全自查.md)、[兼容性报告](兼容性报告.md) |
| I10-T04 | 全新部署、升级回滚与恢复演练 | ✅ 2026-12-03（WSL2 用户态等价环境：冷安装 117.2s、升级迁移 1.33s、切链 1.18~1.31s、回滚 1.34s、重启恢复 1.27s、RPO 0.11s / RTO 1.12s、15/15 断言；修复 DB 重启后 ready 503） | ✅ 2026-12-04 通过（等价环境接受但**上线前须真机重跑**；1.2~1.3s 切换窗口接受为当前策略、明示非零停机；RTO 本次不重测、列入上线清单） | [部署演练](部署演练.md) |
| I10-T05 | 文档、运维及最终人工审核 | 🚧 **文档侧已交付** 2026-12-04（告警手册 11 条 Runbook、文档清单 + 45/45 登记核对、`accept-i10.py` 18/19；唯一 WARN=人工签署未完成） | 🚧 2026-12-04 **通过（文档侧）**（5 类未演练事故接受、上线前预发逐条演练回填；生产监控接受、上线前接探针+5xx；**最终结论与 handoff 冻结待 T01 签完**） | [告警与故障处置](../../ops/告警与故障处置.md)、[文档清单](文档清单.md) |

## 2 一键复核

```powershell
cd D:\myProject
python scripts\trace-check.py                  # 14 行结构 + 路径
pwsh -File scripts\test-all.ps1 -Full          # 冒烟/pytest/Vitest/E2E/契约/迁移/行数
```

T01 最近一次执行：2026-12-04 11:33，`test-all -Full` **10/10**（253.3s）、pytest **423**、Vitest **192**、E2E **16**、冒烟 **14/14**；`trace-check.py` 14 行 / 99 路径全存在。
原始报告：`docs/testing/reports/test-all-20261204-113337-full.json`、`docs/testing/reports/smoke-20261204-113342-full.json`。

T04 复核（WSL Ubuntu 24.04.4，2026-12-04 09:44~09:48）：

```bash
bash scripts/i10/05-verify.sh          # 15/15
bash scripts/i10/07-backup-restore.sh  # RPO 0.11s / RTO 0.69s（含校验 1.12s）
bash scripts/i10/08-upgrade-drill.sh r0 r2up
```

T03 复核（2026-12-04 11:00~11:20）：

```powershell
.venv\Scripts\python.exe scripts\i10\14-security-check.py        # 28/28
pwsh -File scripts\i10\13-dual-db.ps1 -Target mariadb            # 423 passed
pwsh -File scripts\i10\13-dual-db.ps1 -Target mysql              # 423 passed
.venv\Scripts\python.exe scripts\i10\16-schema-diff.py           # 35/35 表，差异 0
node scripts\i10\15-browser-matrix.mjs                           # 96/96
```

原始产物：`compat-mariadb-20261204-111049.json`、`compat-mysql-20261204-110907.json`、`schema-diff.json`、`browser-matrix.json`（均在 `docs/testing/reports/`）。

T03 发版门禁复核（2026-12-04 11:33，`test-all -Full` 10/10）：两条 E2E（`E2E-14`/`E2E-16`）与安全自查当时的失败均为**环境假红**——
会话里残留双库演练的 `DB_*` 覆盖，导致 E2E 的 `manage.py` 子进程连的是排练库而页面写的是演示库。
清掉覆盖后两条 E2E **2 passed / 57.0s**、`14-security-check.py` 重跑 **28/28**；门禁脚本已内置清除并告警（复盘见
`docs/testing/测试计划.md` §13.16）。为守住 400 行上限，自查脚本已拆为 CLI（87 行）+ `scripts/i10/security_checks.py`（370 行）。

T05 复核（2026-12-04 11:40）：

```powershell
python scripts\accept-i10.py            # 18/19，唯一 WARN=人工签署未完成
python scripts\accept-i10.py --strict   # 签署前应以退出码 1 拦下发布门禁
```

## 3 结论

- 迭代状态：**5 个任务 AI 交付完毕；人工签署 4/5 任务行 + T01 人工 10 步中 6/10**——T02/T03/T04 全通过、T05 文档侧通过（2026-12-04）；**T01 人机回归进行中**（步骤 1~6 已记，见 `端到端回归.md` §4）；T05 第 4 条「最终结论」与 handoff 冻结**须等 T01 十步齐备**；
- 未登记基线、未打标签；收尾条件见 `docs/plans/I10.md` §8（待人工签署 + `docs/handoffs/I10.md` 归档 + `baseline-013` 登记）。
