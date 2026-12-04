/**
 * I10-T03 三浏览器 + 四断点布局矩阵（Playwright，无新依赖）。
 *
 * 做三件事，全部只读、不改数据：
 *   1. 逐个启动 Chrome / Edge / Firefox，打印真实浏览器版本（UA + browser.version()）；
 *   2. 1280 / 1024 / 768 / 390 四个宽度遍历 8 个页面，断言
 *      documentElement.scrollWidth <= clientWidth（无横向溢出）；
 *   3. 收集 console error 与 pageerror，任何一条都算失败（白屏/脚本崩溃会被抓到）。
 *
 * Firefox 用的是 `npx playwright install firefox` 安装的 Playwright 构建；
 * 若本机另有系统 Firefox，UA 里会带 "Firefox/NNN"。
 *
 * 用法（仓库根目录，需先 start-dev.ps1 起 8000 + 5173）：
 *   node scripts/i10/15-browser-matrix.mjs
 *   node scripts/i10/15-browser-matrix.mjs --base http://127.0.0.1:5173 --out docs/testing/reports/browser-matrix.json
 *   node scripts/i10/15-browser-matrix.mjs --only chrome
 *
 * 退出码：0 全部通过；1 有失败项（缺少某类浏览器也算失败）。
 */
import { mkdirSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

// 脚本放在 scripts/i10 下，但 Playwright 装在 frontend/node_modules：
// 显式以 frontend/package.json 为基准解析，避免在不同 cwd 下找不到模块。
const HERE = dirname(fileURLToPath(import.meta.url))
const frontendRequire = createRequire(resolve(HERE, '../../frontend/package.json'))
const { chromium, firefox } = frontendRequire('playwright')

const args = process.argv.slice(2)
const argOf = (name, fallback) => {
  const hit = args.indexOf(name)
  return hit >= 0 && args[hit + 1] ? args[hit + 1] : fallback
}

const BASE = argOf('--base', 'http://127.0.0.1:5173')
const OUT = argOf('--out', 'docs/testing/reports/browser-matrix.json')
const ONLY = argOf('--only', '')
const USER = { username: 'demo', password: 'ShopDemo2026' }

const WIDTHS = [1280, 1024, 768, 390]
const PAGES = [
  ['首页', '/'],
  ['商品列表', '/products'],
  ['购物车', '/cart'],
  ['领券中心', '/coupons'],
  ['订单列表', '/orders'],
  ['通知中心', '/notifications'],
  ['我的会话', '/conversations'],
  ['个人资料', '/account'],
]

const BROWSERS = [
  { key: 'chrome', label: 'Chrome', launch: () => chromium.launch({ channel: 'chrome' }) },
  { key: 'edge', label: 'Edge', launch: () => chromium.launch({ channel: 'msedge' }) },
  { key: 'firefox', label: 'Firefox', launch: () => firefox.launch() },
]

const results = []
let failures = 0

function note(line) {
  console.log(line)
}

async function login(page) {
  await page.goto(`${BASE}/login`, { waitUntil: 'networkidle' })
  await page.fill('input[name="username"], input#username, input[autocomplete="username"]', USER.username)
  await page.fill('input[name="password"], input#password, input[type="password"]', USER.password)
  await page.click('button[type="submit"]')
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 15000 })
}

for (const spec of BROWSERS) {
  if (ONLY && ONLY !== spec.key) continue
  let browser
  try {
    browser = await spec.launch()
  } catch (error) {
    note(`[FAIL] ${spec.label} 启动失败：${error.message.split('\n')[0]}`)
    results.push({ browser: spec.label, version: null, ok: false, error: 'launch failed' })
    failures += 1
    continue
  }

  const version = browser.version()
  note(`\n== ${spec.label} ${version} ==`)
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, locale: 'zh-CN' })
  const page = await context.newPage()
  const consoleErrors = []
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text().slice(0, 200))
  })
  page.on('pageerror', (err) => consoleErrors.push(`pageerror: ${err.message.slice(0, 200)}`))

  const ua = await page.evaluate(() => navigator.userAgent)
  const rows = []
  try {
    await login(page)
    for (const width of WIDTHS) {
      await page.setViewportSize({ width, height: 900 })
      for (const [label, path] of PAGES) {
        const before = consoleErrors.length
        const response = await page.goto(`${BASE}${path}`, { waitUntil: 'networkidle' })
        const status = response ? response.status() : 0
        const metrics = await page.evaluate(() => ({
          scrollWidth: document.documentElement.scrollWidth,
          clientWidth: document.documentElement.clientWidth,
          title: document.title,
          bodyLen: (document.body.innerText || '').trim().length,
        }))
        const overflow = metrics.scrollWidth - metrics.clientWidth
        const newErrors = consoleErrors.slice(before)
        // 304 = 协商缓存命中（Vite 会回 ETag），页面内容仍然可用。
        const okStatus = status === 200 || status === 304
        const ok = okStatus && overflow <= 1 && metrics.bodyLen > 0 && newErrors.length === 0
        if (!ok) failures += 1
        rows.push({ width, label, path, status, overflow, bodyLen: metrics.bodyLen, errors: newErrors, ok })
        note(
          `  ${ok ? '[PASS]' : '[FAIL]'} ${String(width).padStart(4)}px ${label.padEnd(6, '　')} ` +
            `http=${status} 溢出=${overflow}px 正文=${metrics.bodyLen}字` +
            (newErrors.length ? ` 错误=${newErrors.join(' | ')}` : ''),
        )
      }
    }
  } catch (error) {
    failures += 1
    rows.push({ error: error.message.split('\n')[0], ok: false })
    note(`  [FAIL] ${spec.label} 执行中断：${error.message.split('\n')[0]}`)
  } finally {
    await context.close()
    await browser.close()
  }

  results.push({
    browser: spec.label,
    version,
    userAgent: ua,
    pages: rows,
    ok: rows.length > 0 && rows.every((row) => row.ok),
  })
}

mkdirSync(dirname(resolve(OUT)), { recursive: true })
const report = {
  generated_at: new Date().toISOString(),
  base: BASE,
  widths: WIDTHS,
  pages: PAGES.map(([label, path]) => ({ label, path })),
  results,
  failures,
}
writeFileSync(OUT, `${JSON.stringify(report, null, 2)}\n`, 'utf8')
note(`\n产物：${OUT}`)
note(failures === 0 ? '[PASS] 三浏览器 × 四断点全部通过' : `[FAIL] 共 ${failures} 项未通过`)
process.exit(failures === 0 ? 0 : 1)
