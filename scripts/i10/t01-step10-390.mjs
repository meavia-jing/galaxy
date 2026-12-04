/** T01 step 10: 390px overflow on 5 routes (Chrome). */
import { mkdirSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const frontendRequire = createRequire(resolve(HERE, '../../frontend/package.json'))
const { chromium } = frontendRequire('playwright')

const BASE = 'http://127.0.0.1:5173'
const WIDTH = 390
const OUT = resolve(HERE, '../../docs/testing/reports/t01-step10-390.json')

const USER_PAGES = [
  ['首页', '/'],
  ['商品列表', '/products'],
  ['购物车', '/cart'],
  ['我的会话', '/conversations'],
]

async function login(page, username, password) {
  await page.goto(`${BASE}/login`, { waitUntil: 'networkidle' })
  await page.fill(
    'input[name="username"], input#username, input[autocomplete="username"]',
    username,
  )
  await page.fill('input[type="password"]', password)
  await page.click('button[type="submit"]')
  await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 15000 })
}

async function measure(page) {
  return page.evaluate(() => {
    const d = document.documentElement
    return {
      scrollWidth: d.scrollWidth,
      clientWidth: d.clientWidth,
      overflow_px: Math.max(0, d.scrollWidth - d.clientWidth),
      ok: d.scrollWidth <= d.clientWidth,
    }
  })
}

const results = []
const browser = await chromium.launch({ channel: 'chrome' })

for (const [label, path] of USER_PAGES) {
  const ctx = await browser.newContext({ viewport: { width: WIDTH, height: 844 } })
  const page = await ctx.newPage()
  await login(page, 'demo', 'ShopDemo2026')
  await page.goto(`${BASE}${path}`, { waitUntil: 'networkidle' })
  results.push({ label, path, role: 'demo', ...(await measure(page)) })
  await ctx.close()
}

{
  const ctx = await browser.newContext({ viewport: { width: WIDTH, height: 844 } })
  const page = await ctx.newPage()
  await login(page, 'agent', 'ShopAgent2026')
  await page.goto(`${BASE}/support/workbench`, { waitUntil: 'networkidle' })
  results.push({
    label: '客服工作台',
    path: '/support/workbench',
    role: 'agent',
    ...(await measure(page)),
  })
  await ctx.close()
}

await browser.close()

mkdirSync(dirname(OUT), { recursive: true })
writeFileSync(
  OUT,
  JSON.stringify(
    {
      task: 'I10-T01 step 10',
      browser: 'chrome',
      width: WIDTH,
      at: new Date().toISOString(),
      results,
      all_ok: results.every((r) => r.ok),
    },
    null,
    2,
  ),
)

console.log(JSON.stringify(results, null, 2))
process.exit(results.every((r) => r.ok) ? 0 : 1)