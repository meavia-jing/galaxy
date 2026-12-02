import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import path from 'node:path'

/**
 * E2E 全局收尾：把本轮用例在演示库留下的账号与业务数据清干净。
 *
 * 为什么需要：每个用例都自建用户并真下单，跑一轮会留下用户 / 地址 / 购物车行 /
 * 券 / 订单，券还会把演示模板的 `issued_count` 永久加一。不清的话，重复跑会让
 * 「人工验收看到的演示数据」混着 E2E 痕迹，配额也会被慢慢耗光。
 *
 * 清理逻辑在 `manage.py purge_e2e_data`（按前缀删、并还原库存与券发放量）；
 * 这里只负责调用，失败不抛——测试结果不该因为收尾失败变成红色。
 */
const here = path.dirname(fileURLToPath(import.meta.url))
const backendDir = path.resolve(here, '..', '..', 'backend')
const python = path.resolve(here, '..', '..', '.venv', 'Scripts', 'python.exe')

export default function globalTeardown(): void {
  try {
    const output = execFileSync(python, ['manage.py', 'purge_e2e_data', '--confirm'], {
      cwd: backendDir,
      encoding: 'utf8',
      stdio: 'pipe',
      timeout: 120_000,
    }).toString()
    console.log('[e2e] 清理结果：', output.trim().split('\n').pop())
  } catch (error) {
    // 收尾失败只告警：断言结果已经在报告里，不因清理问题掩盖真实结论。
    console.warn('[e2e] 清理 E2E 数据失败，演示库可能残留账号：', (error as Error).message)
  }
}
