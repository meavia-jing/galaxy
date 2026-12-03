#!/usr/bin/env node
/**
 * I09 证据包的浏览器侧：用真实 Chrome 补 §1-3 / §1-4 / §3-2 / §3-3 / §4-1 的截图，
 * 并把 §4-1 的「发送 → 用户页出现」实测延迟回填进 evidence-i09.html。
 *
 * 前置：`python scripts/evidence_i09.py` 已跑过（生成 ui/fixtures.json 与图册），
 * 且 5173（前端）、8000（后端）都在跑。
 *
 * 用法（仓库根目录）：
 *   node scripts/evidence_i09_ui.js
 */
const fs = require('fs')
const path = require('path')

const ROOT = path.join(__dirname, '..')
const { chromium } = require(require.resolve('playwright', { paths: [path.join(ROOT, 'frontend')] }))

const ASSETS = path.join(ROOT, 'docs', 'acceptance', 'I09', 'assets')
const UI = path.join(ASSETS, 'ui')
const HTML_FILE = path.join(ASSETS, 'evidence-i09.html')
const fx = JSON.parse(fs.readFileSync(path.join(UI, 'fixtures.json'), 'utf8'))
const API = 'http://127.0.0.1:8000/api/v1'

async function openAs(browser, username, viewport = { width: 1280, height: 900 }) {
  const context = await browser.newContext({ viewport, locale: 'zh-CN' })
  const page = await context.newPage()
  await page.goto(`${fx.base}/login`, { waitUntil: 'domcontentloaded' })
  await page.fill('input[placeholder="请输入用户名"]', username)
  await page.fill('input[placeholder="请输入密码"]', fx.password)
  await Promise.all([
    page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 20000 }),
    page.click('button[type="submit"]'),
  ])
  return { context, page }
}

async function settle(page) {
  await page.waitForLoadState('networkidle', { timeout: 15000 }).catch(() => {})
  await page.waitForTimeout(500)
}

async function shoot(page, name, note = {}) {
  await settle(page)
  await page.screenshot({ path: path.join(UI, name), fullPage: true })
  const body = await page.evaluate(() => document.body.innerText)
  return { name, url: page.url(), text: body.replace(/\s+/g, ' ').slice(0, 200), body, ...note }
}

async function apiLogin(username) {
  const res = await fetch(`${API}/auth/login/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password: fx.password }),
  })
  if (!res.ok) throw new Error(`API 登录失败 ${res.status}：${(await res.text()).slice(0, 200)}`)
  const payload = await res.json()
  return (payload.data || payload).access
}

async function shotStranger(browser) {
  const { context, page } = await openAs(browser, fx.stranger)
  await page.goto(`${fx.base}/conversations/${fx.conversations.for_stranger}`)
  const shot = await shoot(page, 'stranger-404.png')
  const composer = await page.locator('textarea').count()
  await context.close()
  return { ...shot, composer, ok: shot.body.includes('不存在') && composer === 0 }
}

async function shotAdmin(browser) {
  const { context, page } = await openAs(browser, fx.admin)
  await page.goto(`${fx.base}/conversations/${fx.conversations.for_stranger}`)
  const shot = await shoot(page, 'admin-readonly.png')
  const composer = await page.locator('textarea').count()
  await context.close()
  return { ...shot, composer, ok: shot.body.includes('只读') && composer === 0 }
}

async function shotClosed(browser) {
  const { context, page } = await openAs(browser, fx.owner)
  await page.goto(`${fx.base}/conversations/${fx.conversations.closed}`)
  const shot = await shoot(page, 'closed.png')
  const composer = await page.locator('textarea').count()
  await context.close()
  return { ...shot, composer, ok: shot.body.includes('已结束') && composer === 0 }
}

async function shotNotifications(browser) {
  const { context, page } = await openAs(browser, fx.owner)
  await page.goto(`${fx.base}/notifications`)
  const shot = await shoot(page, 'notifications.png')
  const hits = await page.getByText('客服回复').count()
  await context.close()
  return { ...shot, hits, ok: hits >= 1 }
}

async function measurePolling(browser) {
  const convId = fx.conversations.active_for_poll
  const { context, page } = await openAs(browser, fx.owner)
  await page.goto(`${fx.base}/conversations/${convId}`)
  await page.waitForSelector('textarea[placeholder^="请输入内容"]', { timeout: 20000 })
  await settle(page)

  const token = await apiLogin(fx.agent)
  const body = `证据轮询实测 ${Date.now()}`
  const started = Date.now()
  const res = await fetch(`${API}/conversations/${convId}/messages/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify({ client_message_id: `ev-${started}`, body }),
  })
  if (!res.ok) throw new Error(`客服发送失败 ${res.status}：${(await res.text()).slice(0, 200)}`)
  const sentAt = Date.now()
  await page.waitForFunction((text) => document.body.innerText.includes(text), body, {
    timeout: 20000,
    polling: 150,
  })
  const ms = Date.now() - started
  const shot = await shoot(page, 'poll-timing.png', { sentAt, ms })
  await context.close()
  return { ...shot, ms, ok: ms <= 10000 }
}

function patchHtml(poll) {
  let html = fs.readFileSync(HTML_FILE, 'utf8')
  if (poll.ok) {
    html = html.replace(
      '{{POLL_MEASURE}}',
      `发送完成 → 页面出现：${poll.ms} ms（阈值 10000 ms，轮询间隔 5000 ms）`,
    )
    html = html.replace(
      '{{POLL_ACTUAL}}',
      `实测 ${poll.ms} ms 内自动出现，全程未刷新页面，满足 ≤10 秒；截图见下（句尾即这条实测消息）。`,
    )
    html = html.replaceAll('badge--pending">待浏览器补测', 'badge--pass">浏览器实测通过')
  } else {
    html = html.replace('{{POLL_MEASURE}}', `实测失败：${poll.error || '未知'}`)
    html = html.replace('{{POLL_ACTUAL}}', `实测失败：${poll.error || '未知'}，需人工复核。`)
    html = html.replaceAll('badge--pending">待浏览器补测', 'badge--fail">浏览器实测失败')
  }
  const pass = (html.match(/class="badge badge--pass"/g) || []).length
  html = html.replace(/脚本实测通过 <b>\d+<\/b>/, `脚本实测通过 <b>${pass}</b>`)
  html = html.replace(/待浏览器补测 <b>\d+<\/b>/, `待浏览器补测 <b>${poll.ok ? 0 : 1}</b>`)
  fs.writeFileSync(HTML_FILE, html, 'utf8')
}

async function main() {
  const browser = await chromium.launch({ channel: 'chrome' })
  const results = []
  let poll
  try {
    for (const fn of [shotStranger, shotAdmin, shotClosed, shotNotifications]) {
      try {
        const r = await fn(browser)
        results.push(r)
        console.log(`[shot] ${r.name.padEnd(20)} ${r.ok ? 'OK' : '待核对'} ${r.url}`)
      } catch (err) {
        results.push({ name: fn.name, ok: false, error: String(err).slice(0, 300) })
        console.log(`[shot] ${fn.name} 失败：${String(err).slice(0, 300)}`)
      }
    }
    try {
      poll = await measurePolling(browser)
      console.log(`[poll] 实测 ${poll.ms} ms，${poll.ok ? '在阈值内' : '超阈值'}`)
    } catch (err) {
      poll = { ok: false, error: String(err).slice(0, 300) }
      console.log(`[poll] 失败：${poll.error}`)
    }
  } finally {
    await browser.close()
  }

  patchHtml(poll)
  fs.writeFileSync(
    path.join(UI, 'measurements.json'),
    JSON.stringify({ generated_at: new Date().toISOString(), poll, shots: results }, null, 2),
    'utf8',
  )
  console.log(`[done] 截图 ${results.length} 张；图册已回填 ${HTML_FILE}`)
  console.log(`       ${ASSETS}\\evidence-i09.html`)
  if (results.some((r) => !r.ok) || !poll.ok) process.exitCode = 1
}

main()

