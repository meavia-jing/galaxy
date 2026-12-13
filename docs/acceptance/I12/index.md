# I12 验收索引（公网上线安全加固）

迭代：I12｜编制：2026-12-12｜状态：**I12-T01~T06 AI 已交付；人工验收 6/6 通过；BL-015 已登记，`baseline-015` 已于 2026-12-13 18:23 打标签并推送（落点 `30bfb0e`）**｜计划：[`docs/plans/I12.md`](../../plans/I12.md)

> 判定规则：AI 只登记“AI 已交付”与可复核证据，不预填人工结论；项目所有者判定后由 AI 原样转录。
> 证据分级：E1 自动化可复现 / E2 实测（含机器与版本）/ E3 截图观察 / E4 文字声明（不得单独支撑验收）。

## 1 任务状态

| 任务 | 内容 | AI 交付 | 人工审核 | 记录 |
| --- | --- | --- | --- | --- |
| I12-T01 | API 浏览器直访拦截与友好拒绝页 | ✅ 2026-12-12（新增 20 条用例；全量后端 475 条通过；`manage.py check` 0 issues） | **通过**（2026-12-13） | [I12-T01](I12-T01.md) |
| I12-T02 | 文档与后台入口收口 | ✅ 2026-12-12（员工鉴权 + Nginx 白名单/登录限速；9 条用例；`nginx -t` 通过；全量后端 484 条通过；G-10 实机待复跑） | **通过**（2026-12-13） | [I12-T02](I12-T02.md) |
| I12-T03 | 默认权限基线与后台权限修正 | ✅ 2026-12-12（默认 `IsAuthenticated`、审计日志仅管理员；4+4 条测试；全量后端 492 条、冒烟 14/14、契约 0/0） | **通过**（2026-12-13） | [I12-T03](I12-T03.md) |
| I12-T04 | 全接口权限矩阵与越权回归 | ✅ 2026-12-12（43 路由 / 30 私有 / 13 公开；20 条矩阵用例；全量后端 512 条通过；矩阵文档已建立） | **通过**（2026-12-13） | [I12-T04](I12-T04.md) |
| I12-T05 | 安全响应头与 CSP | ✅ 2026-12-13（按路径 CSP + 7 个公共头；Nginx TLS/指纹收口；21 条用例；`nginx -t` 通过；全量后端 533 条通过；G-10 实机待复跑） | **通过**（2026-12-13） | [I12-T05](I12-T05.md) |
| I12-T06 | 安全验证与交付登记 | ✅ 2026-12-13（`test-all -Full` 10/10、退出码 0，406.8s；pytest 533 / 91.1%、E2E 16、Vitest、typecheck、契约 0/0、迁移无变更、构建成功；S1~S10 结论与权限矩阵归档；六份登记 + 证据摘录；长 E2E 用例超时 40s→120s） | **通过**（2026-12-13） | [I12-T06](I12-T06.md) |

## 2 一键复核

```powershell
cd D:\myProject\backend
..\.venv\Scripts\python.exe -m pytest tests\unit\test_browser_api_guard.py --no-cov -q
..\.venv\Scripts\python.exe -m pytest tests\integration\test_docs_access.py --no-cov -q
..\.venv\Scripts\python.exe -m pytest tests\unit\test_route_permissions.py tests\integration\test_audit_admin_access.py --no-cov -q
..\.venv\Scripts\python.exe -m pytest tests\integration\test_permission_matrix.py --no-cov -q
..\.venv\Scripts\python.exe -m pytest tests\unit\test_security_headers.py --no-cov -q
..\.venv\Scripts\python.exe -m pytest --no-cov -q
..\.venv\Scripts\python.exe manage.py check

cd D:\myProject
.\.venv\Scripts\python.exe scripts\count-progress.py --check
```

## 3 结论

- 迭代状态：**6/6 任务 AI 侧交付 + 人工验收 6/6 通过**（I12-T01~T06，2026-12-13 项目所有者确认全部通过，无退回）；本迭代证据摘录见 [`证据.md`](证据.md)。
- 基线：**BL-015 已登记**（`docs/基线管理.md` §3.1），`baseline-015` 已于 2026-12-13 18:23 打标签并推送（落点 `30bfb0e`）。
- 本迭代不新增业务功能，不改已冻结业务契约；I12-T01~T06 均无数据库迁移。
- 已知缺口：G-06~G-09（全站限速、Banner/上传校验、CSRF/请求体/媒体扩展名、依赖扫描）按计划 §3.3 留待后续迭代；G-10（Nginx 白名单/限速目标机复跑）待上线前执行。
