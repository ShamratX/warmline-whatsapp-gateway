'use strict'

// ---------- helpers ----------
const $ = (sel, root = document) => root.querySelector(sel)
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)]
const view = $('#view')
const COUNTRIES = ['AU', 'UK', 'CA', 'US', 'NL', 'IE', 'DK', 'SE', 'BE', 'FI', 'SG']
const DAYS = t('day_names').split(',')

function esc(v) {
  return String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c])
}

async function api(method, path, body, isForm = false) {
  const opts = { method, headers: { 'X-Requested-With': 'wa' } }
  if (body !== undefined) {
    if (isForm) opts.body = body
    else {
      opts.headers['content-type'] = 'application/json'
      opts.body = JSON.stringify(body)
    }
  }
  const res = await fetch(path, opts)
  if (res.status === 401) {
    location.href = '/login'
    throw new Error(t('err_login_again'))
  }
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.error || t('err_request_failed', { status: res.status }))
  return data
}

function toast(text, bad = false) {
  const el = document.createElement('div')
  el.className = 'toast' + (bad ? ' bad' : '')
  el.textContent = text
  $('#toasts').append(el)
  setTimeout(() => el.remove(), 4000)
}

// Run an action from a button: disables it, shows errors as a toast.
async function act(btn, fn, okText) {
  if (btn) btn.disabled = true
  try {
    const out = await fn()
    if (okText) toast(okText)
    return out
  } catch (err) {
    toast(err.message, true)
    return undefined
  } finally {
    if (btn) btn.disabled = false
  }
}

function modal(html, onMount) {
  const bg = document.createElement('div')
  bg.className = 'modal-bg'
  bg.innerHTML = `<div class="modal" role="dialog" aria-modal="true">${html}</div>`
  const close = () => {
    bg.remove()
    document.removeEventListener('keydown', onKey)
    bg.dispatchEvent(new Event('closed'))
  }
  const onKey = (e) => e.key === 'Escape' && close()
  bg.addEventListener('click', (e) => e.target === bg && close())
  document.addEventListener('keydown', onKey)
  document.body.append(bg)
  $$('[data-close]', bg).forEach((b) => b.addEventListener('click', close))
  onMount?.(bg, close)
  const first = $('input, textarea, select', bg)
  first?.focus()
  return { el: bg, close }
}

function confirmBox(title, text, okLabel = t('btn_confirm'), danger = false) {
  return new Promise((resolve) => {
    let answered = false
    const m = modal(`<h2>${esc(title)}</h2><p class="muted">${text}</p>
      <div class="actions"><button class="btn" data-close>${th('btn_cancel')}</button>
      <button class="btn ${danger ? 'danger solid' : 'primary'}" id="ok">${esc(okLabel)}</button></div>`,
    (el, close) => $('#ok', el).addEventListener('click', () => { answered = true; resolve(true); close() }))
    m.el.addEventListener('closed', () => !answered && resolve(false))
  })
}

// WhatsApp text formatting: *bold* _italic_ ~strike~ `code` ```monospace```.
// Like WhatsApp, a marker only counts at a word edge and never next to a space inside,
// so "2*3*4" or "a * b" stay as typed. Text is escaped first: no HTML can get in.
const WA_EDGE_BEFORE = '(^|[\\s([{.,!?;:>\'"-])'
const WA_EDGE_AFTER = '(?=$|[\\s)\\]}.,!?;:<&\'"-])' // & = start of an escaped quote (&quot; &#39;)
const WA_MARKS = [['\\*', 'strong'], ['_', 'em'], ['~', 's'], ['`', 'code']]
function waFormat(text) {
  let html = esc(text)
  const blocks = []
  html = html.replace(/```([\s\S]+?)```/g, (_, code) => { blocks.push(code); return `\u0000${blocks.length - 1}\u0000` })
  // Links (https://…, www.…) are kept aside first, so *bold* or _italic_ marks never break them and phone numbers in
  // them are not picked up; only http and https are ever made clickable.
  const links = []
  html = html.replace(/\b((?:https?:\/\/|www\.)[^\s<]+)/gi, (url) => {
    const trail = url.match(/(?:[.,!?:;'")\]]|&quot;|&#39;)+$/)?.[0] || ''
    const clean = trail ? url.slice(0, -trail.length) : url
    if (!clean || /^www\.$/i.test(clean)) return url
    links.push(clean)
    return `\u0001${links.length - 1}\u0001${trail}`
  })
  for (const [mark, tag] of WA_MARKS) {
    const re = new RegExp(`${WA_EDGE_BEFORE}${mark}(?!\\s)([^\\n]*?[^\\s])${mark}${WA_EDGE_AFTER}`, 'g')
    html = html.replace(re, `$1<${tag}>$2</${tag}>`)
  }
  html = html.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code class="wa-mono">${blocks[Number(i)]}</code>`)
  // Phone numbers become links: click checks whether the number is on WhatsApp.
  html = html.replace(/(^|[^\w/.#&;+])(\+?\d[\d ()-]{6,18}\d)(?![\w])/g, (all, pre, num) => {
    const n = num.replace(/\D/g, '').length
    return n >= 8 && n <= 15 ? `${pre}<a href="#" class="wa-num" data-num="${num.trim()}">${num}</a>` : all
  })
  return html.replace(/\u0001(\d+)\u0001/g, (_, i) => {
    const shown = links[Number(i)]
    const href = /^www\./i.test(shown) ? `https://${shown}` : shown
    return `<a href="${href}" class="wa-link" target="_blank" rel="noopener noreferrer nofollow">${shown}</a>`
  })
}
// Same text without the markers (chat list preview).
function waPlain(text) {
  const tmp = document.createElement('div')
  tmp.innerHTML = waFormat(text || '')
  return tmp.textContent
}

// Time of the last message in the chat list, like WhatsApp: time today, "Yesterday", weekday, then dd/mm/yyyy.
function chatTime(iso) {
  if (!iso) return ''
  const d = new Date(iso), now = new Date()
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const diff = Math.round((day(now) - day(d)) / 86400000)
  if (diff <= 0) return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  if (diff === 1) return t('time_yesterday')
  if (diff < 7) return d.toLocaleDateString([], { weekday: 'long' })
  return d.toLocaleDateString('en-GB')
}

function ago(iso) {
  if (!iso) return '—'
  const s = (Date.now() - new Date(iso).getTime()) / 1000
  if (s < 60) return t('time_just_now')
  if (s < 3600) return t('time_min_ago', { n: Math.floor(s / 60) })
  if (s < 86400) return t('time_h_ago', { n: Math.floor(s / 3600) })
  return t('time_d_ago', { n: Math.floor(s / 86400) })
}
function until(iso) {
  if (!iso) return ''
  const s = Math.max(0, (new Date(iso).getTime() - Date.now()) / 1000)
  const m = Math.floor(s / 60)
  return m >= 60 ? t('time_h_min', { h: Math.floor(m / 60), m: m % 60 }) : `${m}:${String(Math.floor(s % 60)).padStart(2, '0')}`
}
function when(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  return d.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
// Chat bubbles show the time only; the day sits in a separator like WhatsApp (Today, Yesterday, weekday, date).
const clock = (iso) => (iso ? new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '—')
function dayLabel(iso) {
  const d = new Date(iso), now = new Date()
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const diff = Math.round((day(now) - day(d)) / 86400000)
  if (diff <= 0) return t('day_today')
  if (diff === 1) return t('time_yesterday')
  if (diff < 7) return d.toLocaleDateString([], { weekday: 'long' })
  return d.toLocaleDateString([], { day: 'numeric', month: 'long', year: 'numeric' })
}
function bubblesHtml(messages) {
  let last = ''
  return messages.map((m) => {
    const day = m.at ? new Date(m.at).toDateString() : ''
    const sep = day && day !== last ? `<div class="day-sep"><span>${esc(dayLabel(m.at))}</span></div>` : ''
    last = day || last
    return sep + bubbleHtml(m)
  }).join('')
}
const pct = (a, b) => (b ? Math.min(100, Math.round((100 * a) / b)) : 0)

const CONN = {
  connected: ['ok', t('conn_connected')], new: ['plain', t('conn_new')], linking: ['info', t('conn_linking')],
  qr: ['info', t('conn_qr')], qr_expired: ['warn', t('conn_qr_expired')], connecting: ['warn', t('conn_connecting')],
  reconnecting: ['warn', t('conn_reconnecting')], stopped: ['plain', t('conn_stopped')], logged_out: ['bad', t('conn_logged_out')],
  banned: ['bad', t('conn_banned')], replaced: ['bad', t('conn_replaced')], bad_session: ['bad', t('conn_bad_session')],
}

// ---------- router ----------
let timer = null
let current = ''
let shownPage = ''
const routes = {
  overview: renderOverview, accounts: renderAccounts, campaigns: renderCampaigns,
  inbox: renderInbox, contacts: renderContacts, checker: renderChecker, settings: renderSettings,
  calls: renderCalls, media: renderMedia, tools: renderTools, guide: renderGuide,
}

let me = { role: 'admin', auth: false }
const CHAT_PAGES = ['inbox', 'calls', 'media', 'tools']
async function route() {
  clearInterval(timer)
  timer = null
  clearInterval(presenceTimer)
  const home = me.role === 'admin' ? 'overview' : 'inbox'
  const parts = (location.hash.replace(/^#\/?/, '') || home).split('/')
  let name = routes[parts[0]] ? parts[0] : home
  if (me.role !== 'admin' && name !== 'inbox') name = 'inbox' // team logins answer chats only
  current = location.hash
  const hash = location.hash
  const fresh = name !== shownPage // a new page fades in (CSS .page-in); chat to chat inside the inbox does not
  if (fresh) {
    shownPage = name
    view.classList.remove('page-in')
  }
  // The main menu is always there. Inbox pages add the WhatsApp-style icon rail next to it.
  const chatMode = CHAT_PAGES.includes(name)
  document.body.classList.toggle('chat-mode', chatMode)
  if (!chatMode) $('#rail-home').setAttribute('href', location.hash || `#/${name}`)
  $$('[data-nav]').forEach((a) => a.classList.toggle('on', a.dataset.nav === name))
  if (chatMode) $('.side [data-nav="inbox"]').classList.add('on') // Calls, Media, Business tools belong to the Inbox
  try {
    await routes[name](...(name === parts[0] ? parts.slice(1) : []).map(decodeURIComponent))
  } catch (err) {
    view.innerHTML = `<div class="card"><h2>${th('error_title')}</h2><p class="muted">${esc(err.message)}</p>
      <a class="btn" href="">${th('error_reload')}</a></div>`
  }
  // fade in once the page's own content is there (pages that load more data, like the Inbox, would pop in otherwise)
  if (fresh && location.hash === hash) {
    void view.offsetWidth
    view.classList.add('page-in')
  }
}
window.addEventListener('hashchange', route)

function every(ms, fn) {
  const hash = location.hash
  clearInterval(timer)
  timer = setInterval(() => {
    if (location.hash !== hash || document.querySelector('.modal-bg') || document.querySelector('.dd-list')) return
    const focus = document.activeElement
    if (focus && ['INPUT', 'TEXTAREA', 'SELECT'].includes(focus.tagName) && view.contains(focus)) return
    fn().catch(() => {})
  }, ms)
}

async function refreshFoot() {
  try {
    const o = await api('GET', '/api/me')
    me = o
    $$('[data-nav]').forEach((a) => { a.hidden = o.role !== 'admin' && a.dataset.nav !== 'inbox' })
    $$('.rail-sep, #rail-home').forEach((x) => { x.hidden = o.role !== 'admin' })
    $$('.unread-count').forEach((badge) => {
      badge.hidden = !o.unread
      badge.textContent = o.unread
    })
    $('#side-foot').innerHTML = `
      ${o.kill_switch ? `<div><span class="pill bad">${th('foot_kill_on')}</span></div>` : ''}
      ${o.auth ? `<div>${esc(o.user || '')}${o.role !== 'admin' ? ` ${th('foot_inbox_role')}` : ''} · <a href="#" id="side-logout">${th('foot_logout')}</a></div>` : ''}`
    $('#side-logout')?.addEventListener('click', async (e) => {
      e.preventDefault()
      await api('POST', '/api/logout', {})
      location.href = '/login'
    })
    // the round picture at the bottom: a dot shows if everything is fine (green), test mode (amber) or the link is down (red)
    $('#status-dot').className = `status-dot ${!o.gateway_ok || o.kill_switch ? 'bad' : o.dry_run ? 'warn' : ''}`
    return o
  } catch {
    return null
  }
}
setInterval(refreshFoot, 15000)

// The round picture at the bottom of the rail: numbers, what mode the app is in, log out.
$('#profile-btn').addEventListener('click', (e) => {
  e.stopPropagation()
  $$('.pop-menu').forEach((m) => m.remove())
  const menu = document.createElement('div')
  menu.className = 'msg-menu pop-menu profile-menu'
  menu.innerHTML = `${me.role === 'admin' ? `<a class="msg-item" href="#/accounts">${esc(t('profile_numbers'))}</a>` : ''}
    ${me.kill_switch ? `<div class="menu-info small"><span class="pill bad">${esc(t('foot_kill_on'))}</span></div>` : ''}
    ${me.auth ? `<div class="menu-info small">${esc(me.user || '')}${me.role !== 'admin' ? ` ${esc(t('foot_inbox_role'))}` : ''}</div><button type="button" class="msg-item" id="logout">${esc(t('foot_logout'))}</button>` : ''}`
  document.body.append(menu)
  const r = e.currentTarget.getBoundingClientRect()
  const w = menu.offsetWidth, h = menu.offsetHeight
  menu.style.left = `${Math.max(8, Math.min(window.innerWidth - w - 8, r.right + 6))}px`
  const bar = window.innerWidth <= 860 // phone: the button is in the bottom bar, so the menu opens upward from it
  menu.style.top = `${Math.max(8, Math.min(window.innerHeight - h - 8, bar ? r.top - h - 8 : r.bottom - h))}px`
  $$('a.msg-item', menu).forEach((a) => a.addEventListener('click', () => menu.remove()))
  $('#logout', menu)?.addEventListener('click', async () => {
    await api('POST', '/api/logout', {})
    location.href = '/login'
  })
})
$('#rail-search').addEventListener('click', (e) => {
  focusSearch = true
  if (location.hash === '#/inbox') { // already on the chat list: no page change, just the cursor
    e.preventDefault()
    focusSearch = false
    window.scrollTo(0, 0)
    $('#q')?.focus()
  }
})
$$('.rail a').forEach((a) => { a.title = a.querySelector('.nav-label')?.textContent || '' }) // the name when you point at an icon

// ---------- overview ----------
function banners(o) {
  const out = []
  if (o.kill_switch) out.push(`<div class="banner danger"><b>${th('banner_kill_title')}</b><span class="grow">${th('banner_kill_text', { reason: esc(o.kill_reason) })}</span><button class="btn primary" id="kill-resume">${th('ov_resume')}</button></div>`)
  if (!o.gateway.gateway_ok) out.push(`<div class="banner danger"><b>${th('banner_link_title')}</b><span class="grow">${th('banner_link_text')}</span></div>`)
  if (!o.enabled) out.push(`<div class="banner danger"><b>${th('banner_disabled_title')}</b><span class="grow">${th('banner_disabled_text')}</span></div>`)
  if (o.worker?.last_error) out.push(`<div class="banner danger"><span class="grow">${esc(o.worker.last_error)}</span></div>`)
  return out.join('')
}


// ---------- accounts ----------
async function renderAccounts(id, sub) {
  if (id && sub === 'warmup') return renderWarmup(id)
  const data = await api('GET', '/api/accounts')
  const list = data.accounts.filter((a) => a.mode !== 'retired') // a removed number is gone from this page
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('acc_title')}</h1>
      <button class="btn primary" id="add">${th('acc_add')}</button></div>
    ${data.gateway.gateway_ok ? '' : `<div class="banner danger"><b>${th('acc_link_down_title')}</b><span class="grow">${th('acc_link_down_text')}</span></div>`}
    ${list.length ? `<div class="acc-grid">${list.map(accountCard).join('')}</div>` : `<div class="card empty">
      <h2>${th('acc_none_title')}</h2>
      <button class="btn primary" id="add2">${th('acc_add_alt')}</button></div>`}`
  $('#add')?.addEventListener('click', addAccount)
  $('#add2')?.addEventListener('click', addAccount)
  $$('[data-acc]').forEach((b) => b.addEventListener('click', () => accountAction(b, b.dataset.acc, b.dataset.do)))
  every(8000, renderAccounts)
}

// One honest status: "Healthy" only when the number is connected, active, has a plan and nothing slows it.
function accountPill(a) {
  const pill = (cls, text, why = '') => `<span class="pill ${cls}"${why ? ` title="${esc(why)}"` : ''}>${esc(text)}</span>`
  if (a.mode === 'paused') return pill('plain', t('acc_st_paused'))
  if (a.health === 'red' || a.mode === 'stopped') return pill('bad', t('acc_st_stopped'), a.health_reason || '')
  if (a.conn_state !== 'connected') { const [cls, text] = CONN[a.conn_state] || ['plain', a.conn_state]; return pill(cls, text, a.last_error || '') }
  if (!a.has_limit) return pill('warn', t('acc_st_plan'), t('acc_st_plan_why'))
  if (a.health === 'yellow') return pill('warn', t('acc_st_slowed'), a.health_reason || '')
  return pill('ok', t('acc_st_healthy'))
}

function accountCard(a) {
  const linked = Boolean(a.linked_at)
  const red = a.health === 'red' || a.mode === 'stopped'
  const needsLink = linked
    ? ['logged_out', 'bad_session', 'qr_expired', 'replaced', 'banned'].includes(a.conn_state)
    : !['qr', 'linking', 'connected'].includes(a.conn_state)
  const showCode = ['qr', 'linking'].includes(a.conn_state)
  const settingsIcon = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M12 3v2.5M12 18.5V21M3 12h2.5M18.5 12H21M5.6 5.6l1.8 1.8M16.6 16.6l1.8 1.8M5.6 18.4l1.8-1.8M16.6 7.4l1.8-1.8"/></svg>'
  const id = esc(a.id)
  return `<div class="card acc">
    <div class="acc-top"><span class="acc-flag" title="${esc(a.country_name || '')}">${esc(a.country || '··')}</span>
      <div class="acc-id"><b class="acc-num"><span class="nowrap">${esc(a.phone || a.label)}</span>${numberName(a) ? ` <span class="acc-label">- ${esc(numberName(a))}</span>` : ''}</b>
        <span class="acc-sub small muted">${esc(a.country_name || (a.phone ? '' : t('acc_country_unknown')))}<button type="button" class="icon-btn acc-name-btn" data-acc="${id}" data-do="name" aria-label="${esc(t(numberName(a) ? 'acc_name_edit' : 'acc_name_add'))}" title="${esc(t(numberName(a) ? 'acc_name_edit' : 'acc_name_add'))}"><svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m13.5 6.5 4 4"/></svg></button></span></div>
      ${accountPill(a)}</div>
    ${linked ? `<div class="acc-have small muted">${th('acc_have', { chats: a.chats, messages: a.messages })}</div>` : ''}
    ${a.has_limit ? `<div class="acc-limits small"><span>${th('acc_lim_daily', { used: a.sent_24h, cap: a.cap_today })}</span>
      <span>${a.followup_today != null ? th('acc_lim_fu', { used: a.followup_sent_24h, cap: a.followup_today }) : th('acc_lim_fu_free', { used: a.followup_sent_24h })}</span></div>` : ''}
    <div class="acc-actions">
      ${needsLink ? `<button class="btn primary small" data-acc="${id}" data-do="link">${linked ? th('acc_connect_again') : th('acc_connect')}</button>` : ''}
      ${showCode ? `<button class="btn primary small" data-acc="${id}" data-do="qr">${th('acc_show_code')}</button>` : ''}
      ${red ? `<button class="btn primary small" data-acc="${id}" data-do="resume">${th('acc_checked_resume')}</button>` : ''}
      ${!a.has_limit && !red && !needsLink && !showCode ? `<button class="btn primary small" data-acc="${id}" data-do="settings">${th('acc_set_limit')}</button>` : ''}
      ${linked && !needsLink && a.conn_state === 'connected' ? `<button class="btn small" data-acc="${id}" data-do="sync" title="${esc(t('acc_sync_hint'))}">${th('acc_sync')}</button>` : ''}
      ${!red && a.mode === 'active' && linked && !needsLink ? `<button class="btn small" data-acc="${id}" data-do="pause">${th('acc_pause')}</button>` : ''}
      ${!red && a.mode === 'paused' ? `<button class="btn small" data-acc="${id}" data-do="unpause">${th('btn_resume')}</button>` : ''}
      ${a.plan && !a.manual ? `<a class="btn small" href="#/accounts/${encodeURIComponent(a.id)}/warmup">${th('wu_btn')}</a>` : ''}
      <span class="grow"></span>
      <button class="btn ghost small icon-only" data-acc="${id}" data-do="settings" aria-label="${esc(t('btn_settings'))}" title="${esc(t('btn_settings'))}">${settingsIcon}</button>
    </div></div>`
}

// ---------- daily limit: age of the number, messages per day now, how far it may grow ----------
const AGE_CHOICES = [['new', 'lim_age_new'], ['weeks', 'lim_age_weeks'], ['established', 'lim_age_est']]
const AGE_OFFSET = { new: 0, weeks: 21, established: 60 } // days counted before the number joined (same as the server)
const capAt = (steps, age) => steps.reduce((cap, r) => (r.from_day <= age ? r.cap : cap), steps[0]?.cap || 0)

// A small growth picture: today's level, then each step up until the top.
function limitChart(steps, age) {
  const now = capAt(steps, age)
  const future = steps.filter((r) => r.from_day > age)
  const top = Math.max(now, ...steps.map((r) => r.cap))
  const days = future.length ? future[future.length - 1].from_day - age : 0
  const span = Math.max(6, days + Math.ceil(days * 0.12))
  const W = 320, H = 70, pad = 6
  const x = (d) => pad + (d / span) * (W - 2 * pad)
  const y = (c) => H - pad - (c / top) * (H - 2 * pad - 6)
  let line = `M${x(0)},${y(now)}`
  let prev = now
  for (const r of future) { line += ` L${x(r.from_day - age)},${y(prev)} L${x(r.from_day - age)},${y(r.cap)}`; prev = r.cap }
  line += ` L${x(span)},${y(prev)}`
  const area = `${line} L${x(span)},${H - pad} L${x(0)},${H - pad} Z`
  return `<svg class="limit-chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(t('lim_chart_label', { now, top, days }))}">
    <path d="${area}" fill="var(--dash-s1, #8a5b00)" opacity=".12"/><path d="${line}" fill="none" stroke="var(--dash-s1, #8a5b00)" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>
    <div class="limit-chart-foot small"><span>${th('lim_today', { n: now })}</span><span class="muted">${days ? th('lim_reach', { n: prev, d: days }) : th('lim_top_now')}</span></div>`
}

// Fields + live preview. getAge() gives the number's age in days today; the server checks every step against the rules.
function limitHtml({ pickAge, ageNote, calendarId }) {
  return `<div class="limit">
    ${pickAge ? `<div class="f"><span class="f-label">${th('lim_age_q')}</span><div class="seg" role="group" id="lim-age">${AGE_CHOICES.map(([k, key], i) => `<button type="button" class="seg-btn${i === 0 ? ' on' : ''}" data-age="${k}" aria-pressed="${i === 0}">${th(key)}</button>`).join('')}</div></div>` : (ageNote ? `<p class="small muted" style="margin:0">${ageNote}</p>` : '')}
    <label class="f" id="lim-manual">${th('lim_daily')}<input type="number" id="lim-daily" min="1" max="150" inputmode="numeric"><span class="hint" id="lim-daily-hint">&nbsp;</span></label>
    <label class="check"><input type="checkbox" id="lim-warm"> ${th('lim_use_warmup')}</label>
    <div id="lim-warmbox" hidden>
      <p class="small muted" style="margin:0 0 8px">${th('lim_warmup_hint')}</p>
      ${calendarId ? `<a class="btn small" id="lim-cal" href="#/accounts/${encodeURIComponent(calendarId)}/warmup">${th('wu_open')}</a>` : `<p class="small muted" style="margin:0">${th('wu_after_add')}</p>`}
      <div class="form-grid">
        <label class="f">${th('lim_start')}<input type="number" id="lim-start" min="1" max="150" inputmode="numeric"><span class="hint" id="lim-start-hint">&nbsp;</span></label>
        <label class="f">${th('lim_max')}<input type="number" id="lim-max" min="1" max="150" inputmode="numeric"><span class="hint" id="lim-max-hint">&nbsp;</span></label></div>
      <div id="lim-chart" class="limit-chartbox"></div></div>
    <label class="f">${th('lim_followups')}<input type="number" id="lim-fu" min="0" max="150" inputmode="numeric" placeholder="${esc(t('lim_followups_none'))}"><span class="hint">${th('lim_followups_hint')}</span></label></div>`
}

function bindLimit(el, { getAge, start, maximum, daily, warm }) {
  const state = { steps: null, dirty: false, ok: true, warm: Boolean(warm) }
  const sEl = $('#lim-start', el), mEl = $('#lim-max', el), dEl = $('#lim-daily', el), wEl = $('#lim-warm', el)
  if (daily) dEl.value = daily
  wEl.checked = state.warm
  const dailyHint = () => {
    const allowed = state.last?.allowed_now
    const n = Number(dEl.value)
    $('#lim-daily-hint', el).innerHTML = !allowed ? '&nbsp;' : n > allowed ? th('lim_daily_warn', { n: allowed }) : th('lim_daily_hint', { n: allowed })
    $('#lim-daily-hint', el).classList.toggle('warn-text', Boolean(allowed && n > allowed))
  }
  const showMode = () => {
    state.warm = wEl.checked
    $('#lim-warmbox', el).hidden = !state.warm
    $('#lim-manual', el).hidden = state.warm
  }
  wEl.addEventListener('change', () => { showMode(); state.dirty = true })
  dEl.addEventListener('input', dailyHint)
  showMode()
  if (start) sEl.value = start
  if (maximum) mEl.value = maximum
  let timer = null, seq = 0
  const refresh = async (useDefaults = false) => {
    const mine = ++seq
    const age = getAge()
    const body = { age, start: useDefaults ? null : sEl.value, maximum: useDefaults ? null : mEl.value }
    try {
      const r = await api('POST', '/api/plan-preview', body)
      if (mine !== seq) return
      state.steps = r.steps
      state.last = r
      state.ok = true
      if (useDefaults || !sEl.value) sEl.value = r.start
      if (useDefaults || !mEl.value) mEl.value = r.maximum
      sEl.max = r.allowed_now
      $('#lim-start-hint', el).innerHTML = Number(sEl.value) > r.allowed_now ? th('lim_start_clamped', { n: r.allowed_now }) : th('lim_start_hint', { n: r.allowed_now })
      $('#lim-max-hint', el).innerHTML = th('lim_max_hint')
      $('#lim-chart', el).innerHTML = limitChart(r.steps, age)
      dailyHint()
    } catch (err) {
      if (mine !== seq) return
      state.ok = false
      $('#lim-start-hint', el).textContent = err.message
    }
  }
  const later = () => { state.dirty = true; clearTimeout(timer); timer = setTimeout(refresh, 250) }
  sEl.addEventListener('input', later)
  sEl.addEventListener('change', () => { if (state.last && Number(sEl.value) !== state.last.start) { sEl.value = state.last.start; refresh() } })
  mEl.addEventListener('input', later)
  $$('#lim-age .seg-btn', el).forEach((b) => b.addEventListener('click', () => {
    $$('#lim-age .seg-btn', el).forEach((x) => { x.classList.toggle('on', x === b); x.setAttribute('aria-pressed', String(x === b)) })
    state.dirty = true
    refresh(true) // a different age starts from that age's recommended level
  }))
  refresh(!start)
  return { state, refresh }
}

function addAccount() {
  modal(`<h2>${th('add_title')}</h2>
    <div class="stack">
      <label class="f">${th('add_name')}<input type="text" id="label" maxlength="60" placeholder="${esc(t('add_name_example'))}"></label>
      <label class="f" id="add-daily-f">${th('lim_daily')}<input type="number" id="add-daily" min="1" max="150" inputmode="numeric"><span class="hint warn-text" id="add-warn" hidden>${th('add_daily_warn', { n: safeLevel(1) })}</span></label>
      <label class="f">${th('lim_followups')}<input type="number" id="add-fu" min="0" max="150" inputmode="numeric" placeholder="${esc(t('lim_followups_none'))}"></label>
      <label class="check"><input type="checkbox" id="add-warm"> ${th('add_warm')}</label>
      <p class="small muted" id="add-warm-note" hidden>${th('add_warm_note')}</p>
    </div>
    <div class="actions"><button class="btn" data-close>${th('btn_cancel')}</button><button class="btn primary" id="go">${th('add_go')}</button></div>`,
  (el, close) => {
    const daily = $('#add-daily', el), warm = $('#add-warm', el)
    daily.addEventListener('input', () => { $('#add-warn', el).hidden = !(Number(daily.value) > safeLevel(1)) })
    warm.addEventListener('change', () => { $('#add-daily-f', el).hidden = warm.checked; $('#add-warm-note', el).hidden = !warm.checked })
    const go = async () => {
      if (!warm.checked && !daily.value) { toast(t('lim_daily_need'), true); daily.focus(); return }
      const acc = await act($('#go', el), () => api('POST', '/api/accounts', { label: $('#label', el).value, age: 'new', followup_cap: $('#add-fu', el).value,
        ...(warm.checked ? {} : { manual_cap: daily.value }) }))
      if (!acc) return
      close()
      await linkFlow(acc.id, false)
      renderAccounts()
    }
    $('#go', el).addEventListener('click', go)
    $('#label', el).addEventListener('keydown', (e) => e.key === 'Enter' && go())
  })
}

async function linkFlow(id, fresh) {
  const started = await act(null, () => api('POST', `/api/accounts/${encodeURIComponent(id)}/link`, { fresh }))
  if (!started) return
  showQr(id)
}

const PHONE_ICON = `<svg viewBox="0 0 48 48" aria-hidden="true"><circle cx="24" cy="24" r="22" fill="#25d366" stroke="#fff" stroke-width="3"/>
  <path fill="#fff" d="M19.3 14.2c-.5-1.1-1-1.1-1.5-1.1h-1.3c-.4 0-1.2.2-1.8.8s-2.3 2.3-2.3 5.6 2.4 6.5 2.7 6.9c.3.5 4.6 7.4 11.4 10.1 5.7 2.2 6.8 1.8 8 1.7s4-1.6 4.5-3.2.6-2.9.4-3.2-.6-.5-1.3-.8-3.9-1.9-4.5-2.1-1-.3-1.5.3-1.7 2.1-2.1 2.6-.8.5-1.4.2a17 17 0 0 1-8.4-7.4c-.6-1.1.6-1 1.8-3.4.2-.4.1-.8 0-1.1s-1.4-3.6-2-4.9z"/></svg>`

function showQr(id) {
  let poll = null
  let mode = 'qr'
  let renewals = 0      // automatic new codes while this window is open
  let renewing = false
  const MAX_RENEWALS = 10
  const m = modal(`<div class="connect">
    <div class="connect-main">
      <div class="connect-left">
        <h2 class="connect-title" id="c-title">${th('qr_title')}</h2>
        <ol class="connect-steps" id="c-steps"></ol>
      </div>
      <div class="connect-right" id="c-right">
        <div class="qr-box" id="qr"><div class="spinner"></div></div>
      </div>
    </div>
    <p class="small muted connect-state" id="qr-state">${th('qr_getting')}</p>
    <div class="connect-foot">
      <a href="#" class="connect-link" id="c-switch">${th('qr_switch_phone')}</a>
    </div>
    <div class="actions"><button class="btn" data-close>${th('btn_close')}</button></div></div>`)
  $('.modal', m.el).classList.add('wide')
  const STEPS = {
    qr: [th('qr_step1'), th('qr_step2'), th('qr_step3')],
    phone: [th('phone_step1'), th('phone_step2'), th('phone_step3')],
  }
  const drawSteps = () => {
    $('#c-title', m.el).textContent = mode === 'qr' ? t('qr_title') : t('qr_title_phone')
    $('#c-steps', m.el).innerHTML = STEPS[mode].map((t, i) => `<li><span class="step-num">${i + 1}</span><span>${t}</span></li>`).join('')
    $('#c-switch', m.el).textContent = mode === 'qr' ? t('qr_switch_phone') : t('qr_switch_qr')
  }
  const drawPhone = () => {
    $('#c-right', m.el).innerHTML = `<div class="pair-box"><label class="f">${th('phone_label')}<input type="tel" id="pair-phone" placeholder="+8801712345678" autocomplete="off"></label>
      <button class="btn primary" id="pair-go" style="width:100%;justify-content:center">${th('phone_get_code')}</button>
      <div class="pair-code" id="pair-code" hidden></div></div>`
    $('#pair-go', m.el).addEventListener('click', async (e) => {
      const res = await act(e.target, () => api('POST', `/api/accounts/${encodeURIComponent(id)}/pair`, { phone: $('#pair-phone', m.el).value }))
      if (!res) return
      const box = $('#pair-code', m.el)
      box.hidden = false
      box.textContent = res.code
      $('#qr-state', m.el).textContent = t('phone_code_ready')
    })
  }
  $('#c-switch', m.el).addEventListener('click', (e) => {
    e.preventDefault()
    mode = mode === 'qr' ? 'phone' : 'qr'
    drawSteps()
    if (mode === 'phone') { drawPhone(); $('#qr-state', m.el).textContent = t('phone_full_number') }
    else { $('#c-right', m.el).innerHTML = '<div class="qr-box" id="qr"><div class="spinner"></div></div>'; tick() }
  })
  drawSteps()
  const done = (phoneNo) => {
    clearInterval(poll)
    $('#c-right', m.el).innerHTML = '<div class="qr-box"><div style="text-align:center;color:var(--ok);font-size:56px">✓</div></div>'
    $('#qr-state', m.el).innerHTML = th('qr_connected', { phone: esc(phoneNo || '') })
    setTimeout(m.close, 1500) // the tick is shown briefly, then the window closes by itself
  }
  const tick = async () => {
    try {
      const d = await api('GET', `/api/accounts/${encodeURIComponent(id)}`)
      const state = d.account.conn_state
      if (state === 'connected') return done(d.account.phone)
      // Code expired: get a fresh one by itself, so this window never needs reopening.
      if (state === 'qr_expired' && !renewing) {
        if (mode === 'phone') {
          const old = $('#pair-code', m.el)
          if (old && !old.hidden) { old.hidden = true; $('#qr-state', m.el).textContent = t('phone_code_expired') }
          renewing = true
          await api('POST', `/api/accounts/${encodeURIComponent(id)}/link`, { fresh: true }).catch(() => {})
          renewing = false
          return
        }
        if (renewals >= MAX_RENEWALS) {
          $('#qr-state', m.el).innerHTML = `${th('qr_no_scan')} <button class="btn small" id="qr-renew">${th('qr_new_code')}</button>`
          $('#qr-renew', m.el)?.addEventListener('click', () => { renewals = 0; tick() })
          return
        }
        renewing = true
        renewals += 1
        $('#qr-state', m.el).textContent = t('qr_expired_renewing')
        const qrBox = $('#qr', m.el)
        if (qrBox) qrBox.innerHTML = '<div class="spinner"></div>'
        await api('POST', `/api/accounts/${encodeURIComponent(id)}/link`, { fresh: true }).catch((err) => toast(err.message, true))
        renewing = false
        return
      }
      if (mode !== 'qr') return
      const qr = $('#qr', m.el)
      if (d.qr_image && qr) qr.innerHTML = `<img alt="" src="${d.qr_image}"><span class="qr-logo">${PHONE_ICON}</span>`
      $('#qr-state', m.el).textContent = d.gateway_error ? t('qr_link_error', { error: d.gateway_error }) :
        d.qr_image ? '' : t('qr_starting')
    } catch (err) {
      $('#qr-state', m.el).textContent = err.message
    }
  }
  tick()
  poll = setInterval(tick, 2500)
  m.el.addEventListener('closed', () => { clearInterval(poll); if (location.hash.startsWith('#/accounts')) renderAccounts() })
}

async function accountAction(btn, id, what) {
  const path = `/api/accounts/${encodeURIComponent(id)}`
  if (what === 'name') {
    const acc = (await api('GET', '/api/accounts')).accounts.find((a) => a.id === id)
    if (!acc) return
    modal(`<h2>${th('acc_name_title', { number: esc(acc.phone || acc.label) })}</h2><p class="muted">${th('acc_name_text')}</p>
      <input type="text" id="n-name" value="${esc(numberName(acc))}" placeholder="${esc(t('acc_name_placeholder'))}" maxlength="40" aria-label="${esc(t('as_name'))}">
      <div class="actions"><button class="btn" data-close>${th('btn_cancel')}</button><button class="btn primary" id="n-save">${th('btn_save')}</button></div>`,
    (el, close) => {
      const save = async (e) => {
        const name = $('#n-name', el).value.trim()
        if (await act(e.target, () => api('POST', path, { label: name || acc.phone || acc.label }), t('acc_name_saved'))) { close(); renderAccounts() }
      }
      $('#n-save', el).addEventListener('click', save)
      $('#n-name', el).addEventListener('keydown', (e) => { if (e.key === 'Enter') save({ target: $('#n-save', el) }) })
    })
    return
  }
  if (what === 'link') {
    const acc = (await api('GET', '/api/accounts')).accounts.find((a) => a.id === id)
    const fresh = Boolean(acc?.linked_at)
    if (fresh && !(await confirmBox(t('relink_title'), th('relink_text'), t('relink_button')))) return
    return linkFlow(id, fresh)
  }
  if (what === 'qr') return showQr(id)
  if (what === 'sync') {
    const before = (await api('GET', '/api/accounts')).accounts.find((x) => x.id === id) || {}
    const res = await act(btn, () => api('POST', `${path}/sync`, {}))
    if (!res) return
    toast(res.note ? t('acc_sync_partial') : t('acc_sync_started', { n: res.chats }))
    // The chats are asked one by one: watch until they are all loaded (or 3 minutes), then say what came in.
    const watch = Date.now()
    const poll = setInterval(async () => {
      try {
        const now = (await api('GET', '/api/accounts')).accounts.find((x) => x.id === id)
        if (!now) return clearInterval(poll)
        if (now.chats_loaded >= now.chats || Date.now() - watch > 180000) {
          clearInterval(poll)
          toast(t('acc_sync_done', { chats: now.chats, messages: now.messages, newChats: now.chats - (before.chats || 0), newMessages: now.messages - (before.messages || 0) }))
        }
      } catch { clearInterval(poll) }
    }, 5000)
    return
  }
  if (what === 'resume') {
    if (!(await confirmBox(t('resume_title'), th('resume_text'), t('btn_resume')))) return
    await act(btn, () => api('POST', `${path}/mode`, { mode: 'active' }), t('resume_done'))
  }
  if (what === 'pause') await act(btn, () => api('POST', `${path}/mode`, { mode: 'paused' }), t('pause_done'))
  if (what === 'unpause') await act(btn, () => api('POST', `${path}/mode`, { mode: 'active' }), t('unpause_done'))
  if (what === 'settings') return accountSettings(id)
  renderAccounts()
}

async function accountSettings(id) {
  const a = (await api('GET', '/api/accounts')).accounts.find((x) => x.id === id)
  const linked = Boolean(a.linked_at)
  const offsetNow = Number(a.warmup_offset || 0)
  const ageNow = a.age || 1 + offsetNow
  const have = Array.isArray(a.plan) && a.plan.length
  const startNow = have ? a.planned_today || capAt(a.plan, ageNow) : null
  const maxNow = have ? Math.max(...a.plan.map((r) => r.cap)) : null
  const title = numberText(a)
  modal(`<h2>${esc(title)}</h2>
    <div class="small muted" style="margin:-8px 0 12px">${esc(a.country_name || '')}${a.country_name ? ' · ' : ''}${accountPill(a)}</div>
    <div class="stack">
      <label class="f">${th('as_name')}<input type="text" id="s-label" value="${esc(a.phone ? numberName(a) : a.label)}" placeholder="${esc(t('acc_name_placeholder'))}" maxlength="40"></label>
      <div><b>${th('lim_title')}</b>
        ${limitHtml({ pickAge: !linked, ageNote: linked ? th('lim_day_of', { n: ageNow }) : '', calendarId: a.id })}</div>
      <details class="adv"><summary>${th('as_advanced')}</summary><div class="stack">
        ${linked ? `<label class="f">${th('as_warmed')}<span class="hint">${th('as_warmed_hint')}</span>
          <input type="number" id="s-off" min="0" max="365" value="${offsetNow}"></label>` : ''}
        <label class="f">${th('as_proxy')}<span class="hint">${a.proxy ? th('as_proxy_saved', { proxy: esc(a.proxy) }) : th('as_proxy_hint')}</span>
          <input type="text" id="s-proxy" autocomplete="off" placeholder="${a.proxy ? th('as_proxy_keep') : th('as_proxy_none')}"></label>
        ${a.proxy ? `<label class="check small"><input type="checkbox" id="s-noproxy"> ${th('as_proxy_remove')}</label>` : ''}
        <div class="form-grid"><label class="f">${th('as_wait_from')}<input type="number" id="s-lo" min="30" value="${a.delay_min}"></label>
          <label class="f">${th('as_wait_to')}<input type="number" id="s-hi" min="30" value="${a.delay_max}"></label></div>
        ${a.health_reason ? `<p class="small muted">${esc(a.health_reason)}</p>` : ''}</div></details>
    </div>
    <hr><div class="row"><button class="btn danger small" id="retire">${th('as_remove')}</button></div>
    <div class="actions"><button class="btn" data-close>${th('btn_cancel')}</button><button class="btn primary" id="save">${th('btn_save')}</button></div>`,
  (el, close) => {
    const choice = () => $('#lim-age .seg-btn.on', el)?.dataset.age || 'new'
    const age = () => (linked ? Math.max(1, ageNow - offsetNow + Number($('#s-off', el)?.value || 0)) : 1 + AGE_OFFSET[choice()])
    if (!linked && offsetNow) { // an unlinked number keeps the age it was added with
      const near = Object.entries(AGE_OFFSET).sort((x, y) => Math.abs(x[1] - offsetNow) - Math.abs(y[1] - offsetNow))[0][0]
      $$('#lim-age .seg-btn', el).forEach((x) => { x.classList.toggle('on', x.dataset.age === near); x.setAttribute('aria-pressed', String(x.dataset.age === near)) })
    }
    const lim = bindLimit(el, { getAge: age, start: startNow, maximum: maxNow, daily: a.manual ? a.manual_cap : a.planned_today || a.cap_today || '', warm: have && !a.manual })
    if (a.followup_cap != null) $('#lim-fu', el).value = a.followup_cap
    $('#s-off', el)?.addEventListener('input', () => lim.refresh())
    $('#lim-cal', el)?.addEventListener('click', close)
    $('#save', el).addEventListener('click', async (e) => {
      const body = { label: $('#s-label', el).value.trim() || a.phone || a.label, delay_min: $('#s-lo', el).value, delay_max: $('#s-hi', el).value, followup_cap: $('#lim-fu', el).value }
      if (linked) body.warmup_offset = $('#s-off', el).value
      else body.warmup_offset = AGE_OFFSET[choice()]
      if (lim.state.warm) {
        body.manual_cap = ''
        if (lim.state.steps && (lim.state.dirty || !have || a.manual)) body.warmup = lim.state.steps // a plan you did not touch stays as it is
      } else body.manual_cap = $('#lim-daily', el).value
      const proxy = $('#s-proxy', el).value.trim()
      if (proxy) body.proxy = proxy
      else if ($('#s-noproxy', el)?.checked) body.proxy = ''
      const ok = await act(e.target, () => api('POST', `/api/accounts/${encodeURIComponent(id)}`, body), t('as_saved'))
      if (ok) { close(); renderAccounts() }
    })
    $('#retire', el).addEventListener('click', async () => {
      close()
      if (!(await confirmBox(t('remove_title'), th('remove_text'), t('remove_button'), true))) return
      await act(null, () => api('DELETE', `/api/accounts/${encodeURIComponent(id)}`), t('remove_done'))
      renderAccounts()
    })
  })
}

// ---------- warm-up: how many messages a day, week by week ----------
const safeLevel = (day) => (day <= 7 ? 20 : day <= 14 ? 50 : day <= 30 ? 100 : 150) // same ceilings as the server

async function renderWarmup(id) {
  const a = (await api('GET', '/api/accounts')).accounts.find((x) => x.id === id)
  if (!a) { location.hash = '#/accounts'; return }
  const today = a.age || 0 // 0 = not connected yet; day 1 starts when it connects
  const eachDay = (plan, upTo) => { // what the saved plan gives on every day
    const out = []; let cap = null, fu = null
    for (let d = 1; d <= upTo; d++) {
      const step = (plan || []).find((r) => r.from_day === d)
      if (step) { cap = step.cap; fu = step.followup ?? null }
      out[d] = { cap, fu }
    }
    return out
  }
  const saved = eachDay(a.plan, 400)
  const wk = {} // week number -> { cap, fu }, only what is typed; an empty week keeps the week before
  let weeks = Math.max(8, Math.ceil(((a.plan || []).reduce((m, r) => Math.max(m, r.from_day), 1)) / 7) + 2)
  for (let w = 1; w <= weeks; w++) {
    const d = (w - 1) * 7 + 1, prev = saved[d - 1] || {}
    if (a.plan && (saved[d].cap !== prev.cap || saved[d].fu !== prev.fu || w === 1)) wk[w] = { cap: saved[d].cap, fu: saved[d].fu }
  }
  const range = (w) => {
    if (!today) return ''
    const f = (n) => { const d = new Date(); d.setDate(d.getDate() + n - today); return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' }) }
    return `${f((w - 1) * 7 + 1)} – ${f(w * 7)}`
  }
  const effective = () => { const out = []; let cap = null, fu = null; for (let w = 1; w <= weeks; w++) { if (wk[w]?.cap != null) cap = wk[w].cap; if (wk[w]?.fu != null) fu = wk[w].fu; out[w] = { cap, fu } } return out }
  const draw = () => {
    const eff = effective()
    view.innerHTML = `
      <a class="back" href="#/accounts">${th('wu_back')}</a>
      <div class="page-head"><div class="grow"><h1>${th('wu_title')}</h1>
        <div class="small muted">${esc(numberText(a))}${a.country_name ? ' · ' + esc(a.country_name) : ''} · ${today ? th('wu_day_of', { n: today }) : th('wu_not_linked')}</div></div>
        <button class="btn primary" id="wu-save">${th('wu_save')}</button></div>
      <div class="card"><h2>${th('wu_quick')}</h2>
        <div class="wu-quick">
          <label class="f">${th('wu_w1')}<input type="number" id="wk-1" min="1" max="150" value="5"></label>
          <label class="f">${th('wu_w2')}<input type="number" id="wk-2" min="1" max="150" value="7"></label>
          <label class="f">${th('wu_add_each')}<input type="number" id="wk-a" min="0" max="50" value="2"></label>
          <button class="btn" id="wk-fill">${th('wu_fill_all')}</button></div>
        <p class="small muted" style="margin:12px 0 0">${th('wu_help')}</p></div>
      <div class="card wu-weeks">
        <div class="wu-row wu-headrow"><span>${th('wu_col_week')}</span><span>${th('wu_col_msgs')}</span><span>${th('wu_col_fu')}</span></div>
        ${Array.from({ length: weeks }, (_, i) => {
          const w = i + 1, first = (w - 1) * 7 + 1, past = today && w * 7 < today, now = today && first <= today && today <= w * 7
          const e = eff[w], mine = wk[w] || {}, high = e.cap != null && e.cap > safeLevel(first)
          return `<div class="wu-row${past ? ' past' : ''}${now ? ' now' : ''}${high ? ' high' : ''}">
            <span class="wu-week"><b>${th('wu_week', { n: w })}</b>${now ? ` <span class="pill ok">${th('wu_now')}</span>` : ''}<span class="small muted">${esc(range(w))}</span></span>
            <label><span class="wu-lab small muted">${th('wu_col_msgs')}</span><input type="number" min="1" max="150" data-w="${w}" data-k="cap" value="${mine.cap ?? ''}" placeholder="${e.cap ?? ''}" ${past ? 'disabled' : ''} aria-label="${esc(t('wu_col_msgs'))}, ${esc(t('wu_week', { n: w }))}"></label>
            <label><span class="wu-lab small muted">${th('wu_col_fu')}</span><input type="number" min="0" max="150" data-w="${w}" data-k="fu" value="${mine.fu ?? ''}" placeholder="${e.fu ?? '–'}" ${past ? 'disabled' : ''} aria-label="${esc(t('wu_col_fu'))}, ${esc(t('wu_week', { n: w }))}"></label></div>`
        }).join('')}</div>
      <div class="row" style="justify-content:space-between;margin-top:4px"><span class="small muted wu-legend"><i class="wu-dot"></i>${th('wu_legend')}</span>
        <button class="btn" id="wu-more">${th('wu_more')}</button></div>`
    $$('.wu-weeks input').forEach((i) => i.addEventListener('change', () => {
      const w = Number(i.dataset.w), k = i.dataset.k
      wk[w] = { ...(wk[w] || {}), [k]: i.value === '' ? null : Number(i.value) }
      if (wk[w].cap == null && wk[w].fu == null) delete wk[w]
      const y = window.scrollY; draw(); window.scrollTo(0, y)
    }))
    $('#wu-more').addEventListener('click', () => { weeks += 4; draw() })
    $('#wk-fill').addEventListener('click', () => {
      const [w1, w2, add] = ['#wk-1', '#wk-2', '#wk-a'].map((q) => Number($(q).value))
      if (!(w1 >= 1 && w2 >= 1)) { toast(t('wu_week_need'), true); return }
      const first = Math.max(1, Math.ceil(today / 7)) // weeks that are over stay as they are
      for (let w = first; w <= weeks; w++) wk[w] = { cap: Math.min(150, w === 1 ? w1 : w === 2 ? w2 : w2 + (w - 2) * add), fu: wk[w]?.fu ?? null }
      draw()
    })
    $('#wu-save').addEventListener('click', async (e) => {
      const eff2 = effective()
      if (eff2[1].cap == null) { toast(t('wu_need_week1'), true); return }
      const steps = []; let cap = null, fu = null
      for (let d = 1; d <= weeks * 7; d++) {
        const w = Math.ceil(d / 7)
        const now = today && d < today ? saved[d] : eff2[w] // days that are over keep what they had
        if (now.cap == null) continue
        if (!steps.length || now.cap !== cap || now.fu !== fu) steps.push({ from_day: steps.length ? d : 1, cap: now.cap, followup: now.fu })
        cap = now.cap; fu = now.fu
      }
      await act(e.target, () => api('POST', `/api/accounts/${encodeURIComponent(id)}`, { schedule: steps }), t('wu_saved'))
    })
  }
  draw()
  $('.wu-row.now')?.scrollIntoView({ block: 'center' })
}

// ---------- campaigns ----------
async function renderCampaigns(id, tab) {
  if (id) return renderCampaign(Number(id), tab || 'overview')
  const { campaigns } = await api('GET', '/api/campaigns')
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('camp_title')}</h1><button class="btn primary" id="new">${th('camp_new')}</button></div>
    ${campaigns.length ? `<div class="card tw"><table class="rows"><thead><tr><th>${th('camp_col_name')}</th><th>${th('camp_col_status')}</th><th class="num">${th('camp_col_leads')}</th>
      <th class="num hide-sm">${th('camp_col_sent')}</th><th class="num hide-sm">${th('camp_col_waiting')}</th><th class="num hide-sm">${th('camp_col_replied')}</th><th class="num hide-sm">${th('camp_col_rate')}</th><th class="num hide-sm">${th('camp_col_stop')}</th><th></th></tr></thead><tbody>
      ${campaigns.map((c) => `<tr class="click" data-go="#/campaigns/${c.id}"><td><a href="#/campaigns/${c.id}"><b>${esc(c.name)}</b></a>
        ${c.template_errors.length ? `<div class="small" style="color:var(--danger)">${th('camp_needs_fixing')}</div>` : ''}</td>
        <td>${c.active ? `<span class="pill ok">${th('camp_running')}</span>` : `<span class="pill plain">${th('camp_stopped')}</span>`}</td>
        <td class="num">${c.total}</td><td class="num hide-sm">${c.sent}</td><td class="num hide-sm">${c.pending}</td>
        <td class="num hide-sm">${c.replied}</td><td class="num hide-sm">${c.reply_rate ?? '—'}${c.reply_rate != null ? '%' : ''}</td><td class="num hide-sm">${c.opted_out}</td>
        <td class="num">${c.active ? `<button class="btn danger" data-stop="${c.id}">${th('cp_stop')}</button>` : ''}</td></tr>`).join('')}
      </tbody></table></div>` : `<div class="card empty"><h2>${th('camp_none_title')}</h2>
      <p>${th('camp_none_text')}</p>
      <button class="btn primary" id="new2">${th('camp_new')}</button></div>`}`
  const create = () => modal(`<h2>${th('new_camp_title')}</h2><div class="stack">
      <label class="f">${th('new_camp_name')}<input type="text" id="c-name" maxlength="80"></label>
      </div>
      <div class="actions"><button class="btn" data-close>${th('btn_cancel')}</button><button class="btn primary" id="go">${th('new_camp_create')}</button></div>`,
  (el, close) => {
    const input = $('#c-name', el)
    const showErr = (text) => {
      $('.field-err', el)?.remove()
      input.classList.toggle('invalid', !!text)
      if (!text) return
      const p = document.createElement('div')
      p.className = 'field-err'
      p.setAttribute('role', 'alert')
      p.textContent = text
      input.after(p)
      input.focus()
    }
    input.addEventListener('input', () => showErr(''))
    const go = async () => {
      showErr('')
      const btn = $('#go', el)
      btn.disabled = true
      try {
        const res = await api('POST', '/api/campaigns', { name: input.value })
        close(); location.hash = `#/campaigns/${res.id}/messages`
      } catch (err) {
        showErr(err.message)
      } finally {
        btn.disabled = false
      }
    }
    $('#go', el).addEventListener('click', go)
    $('#c-name', el).addEventListener('keydown', (e) => e.key === 'Enter' && go(e))
  })
  $('#new')?.addEventListener('click', create)
  $('#new2')?.addEventListener('click', create)
  $$('[data-stop]').forEach((b) => b.addEventListener('click', async (e) => {
    e.stopPropagation()
    if (await act(b, () => api('POST', `/api/campaigns/${b.dataset.stop}/stop`, {}), t('cp_stopped_toast'))) renderCampaigns()
  }))
  $$('tr[data-go]').forEach((row) => row.addEventListener('click', (e) => { if (!e.target.closest('a')) location.hash = row.dataset.go }))
}

async function deleteCampaign(id, name) {
  if (!(await confirmBox(t('del_camp_title', { name }), th('del_camp_text'), t('btn_delete'), true))) return false
  return Boolean(await act(null, () => api('DELETE', `/api/campaigns/${id}`), t('del_camp_done')))
}

async function renderCampaign(id, tab) {
  const r = await api('GET', `/api/campaigns/${id}`)
  const c = r.campaign
  const tabs = [['overview', t('tab_results')], ['messages', t('tab_messages')], ['leads', t('tab_leads')], ['settings', t('tab_options')]]
  const blocked = r.template_errors.length > 0
  view.innerHTML = `
    <div class="page-head"><a class="btn ghost small" href="#/campaigns">${th('cp_back')}</a></div>
    <div class="page-head"><div class="grow"><h1>${esc(c.name)}</h1>
      <div class="small muted">${th('cp_summary', { total: r.total, followups: c.send_followups ? (c.followup_mode === 'auto' ? th('cp_fu_auto') : th('cp_fu_manual')) : th('cp_fu_off') })}</div></div>
      ${c.active ? `<span class="pill ok">${th('camp_running')}</span>` : `<span class="pill plain">${th('camp_stopped')}</span>`}
      ${c.active ? `<button class="btn toggle-big" id="stop">${th('cp_stop')}</button>`
        : `<button class="btn primary toggle-big" id="run" ${blocked || !r.total ? 'disabled' : ''}>${th('cp_run')}</button>`}
    </div>
    ${c.active ? '' : `<div class="stepbar">
      <a href="#/campaigns/${id}/messages" class="${blocked ? 'todo' : 'done'}"><span class="tick ${blocked ? '' : 'done'}">${blocked ? '1' : '✓'}</span><span><b>${th('cp_step1')}</b><br><span class="small muted">${blocked ? th('cp_step1_todo') : th('cp_step1_done', { n: c.templates.first.length })}</span></span></a>
      <a href="#/campaigns/${id}/leads" class="${r.total ? 'done' : 'todo'}"><span class="tick ${r.total ? 'done' : ''}">${r.total ? '✓' : '2'}</span><span><b>${th('cp_step2')}</b><br><span class="small muted">${r.total ? th('cp_step2_done', { n: r.total }) : th('cp_step2_todo')}</span></span></a>
      <a href="#/campaigns/${id}/overview" class="${c.active ? 'done' : ''}"><span class="tick ${c.active ? 'done' : ''}">${c.active ? '✓' : '3'}</span><span><b>${th('cp_step3')}</b><br><span class="small muted">${c.active ? th('cp_step3_running') : blocked || !r.total ? th('cp_step3_wait') : th('cp_step3_ready')}</span></span></a>
    </div>`}
    ${r.blocks.length ? `<div class="banner danger"><span class="grow">${th('cp_blocked', { n: r.blocks.length, names: r.blocks.map((b) => esc(b.label || b.account_id)).join(', ') })}</span></div>` : ''}
    <nav class="tabs">${tabs.map(([k, name]) => `<a href="#/campaigns/${id}/${k}" class="${k === tab ? 'on' : ''}">${esc(name)}</a>`).join('')}</nav>
    <div id="tab"></div>`
  $('#run')?.addEventListener('click', async (e) => {
    if (await act(e.target, () => api('POST', `/api/campaigns/${id}/run`, {}), t('cp_running_toast'))) renderCampaign(id, tab)
  })
  $('#stop')?.addEventListener('click', async (e) => {
    if (await act(e.target, () => api('POST', `/api/campaigns/${id}/stop`, {}), t('cp_stopped_toast'))) renderCampaign(id, tab)
  })
  const box = $('#tab')
  if (tab === 'messages') return campaignMessages(box, r)
  if (tab === 'leads') return campaignLeads(box, r)
  if (tab === 'settings') return campaignSettings(box, r)
  campaignOverview(box, r)
  every(15000, () => renderCampaign(id, tab))
}

function campaignOverview(box, r) {
  const c = r.campaign
  const today = r.today.filter((x) => x.leads || x.new || x.followup) // only countries this campaign uses
  const meta = [
    r.followups_sent ? th('res_followups', { n: r.followups_sent }) : '',
    r.delivered ? th('res_delivered', { n: r.delivered }) : '',
    r.read ? th('res_read', { n: r.read }) : '',
    r.one_tick ? `<span style="color:${r.one_tick > 5 ? 'var(--warn)' : 'inherit'}">${th('res_not_delivered', { n: r.one_tick })}</span>` : '',
    r.dry ? th('res_test', { n: r.dry }) : '',
  ].filter(Boolean)
  box.innerHTML = `
    <div class="kpis kpis-5">
      ${tile('people', t('res_leads'), fmtN(r.total), '')}
      ${tile('sent', t('res_people'), fmtN(r.sent), '')}
      ${tile('rate', t('res_pending'), fmtN(r.pending), `<span class="small muted">${th('res_pending_hint')}</span>`)}
      ${tile('rate', t('res_replied'), fmtN(r.replied), r.reply_rate != null ? `<span class="small muted">${th('res_rate', { n: r.reply_rate })}</span>` : '')}
      ${tile('optout', t('res_said_stop'), fmtN(r.opted_out), '')}
    </div>
    ${meta.length ? `<p class="small muted res-meta">${meta.join(' · ')}</p>` : ''}
    <div class="grid g2">
      <div class="card dcard"><div class="dcard-head"><h2>${th('res_today')}</h2></div>
        ${today.length ? `<div class="trows">${today.map((x) => `<div class="trow"><span class="ctry-code">${esc(x.country)}</span><span class="trow-name">${esc(x.name)}</span>
          <span class="small">${th('res_today_new', { n: x.new })}</span><span class="small muted">${th('res_today_fu', { n: x.followup })}</span></div>`).join('')}</div>`
          : `<p class="muted">${th('res_today_none')}</p>`}
        ${c.send_followups && c.followup_mode === 'manual' ? `<hr><div class="row"><span class="grow small muted">${th('res_manual')}</span>
          <button class="btn small" id="release">${th('res_release')}</button></div>` : ''}</div>
      <div class="card dcard"><div class="dcard-head"><h2>${th('res_by_account')}</h2></div>${r.by_account.length ? `<div class="tw"><table><thead><tr><th>${th('res_col_account')}</th><th class="num">${th('res_col_sent')}</th><th class="num">${th('res_col_delivered')}</th></tr></thead><tbody>
        ${r.by_account.map((a) => `<tr><td>${esc(a.label || a.account_id)}</td><td class="num">${a.sent}</td><td class="num">${a.delivered}</td></tr>`).join('')}</tbody></table></div>` : `<p class="muted">${th('res_nothing_sent')}</p>`}
        ${r.blocks.map((b) => `<div class="row" style="margin-top:8px"><span class="grow small" style="color:var(--danger)">${th('res_stopped_on', { name: esc(b.label || b.account_id), reason: esc(b.reason) })}</span>
          <button class="btn small" data-unblock="${esc(b.account_id)}">${th('btn_clear')}</button></div>`).join('')}</div>
    </div>
    <div class="card dcard"><div class="dcard-head"><h2>${th('res_preview_title')}</h2><button class="btn small" id="preview">${th('res_preview_button')}</button></div>
      <div id="preview-box" class="small muted"></div></div>
    <div class="card dcard"><div class="dcard-head"><h2>${th('res_last30')}</h2></div>${r.by_day.length ? `<div class="tw scroll-box"><table><thead><tr><th>${th('res_col_day')}</th><th class="num">${th('res_col_new')}</th><th class="num">${th('res_col_followups')}</th><th class="num">${th('res_col_problems')}</th>${r.dry ? `<th class="num">${th('res_col_test')}</th>` : ''}</tr></thead><tbody>
      ${r.by_day.map((d) => `<tr><td>${esc(d.day)}</td><td class="num">${d.new}</td><td class="num">${d.followup}</td><td class="num">${d.problems}</td>${r.dry ? `<td class="num">${d.dry}</td>` : ''}</tr>`).join('')}</tbody></table></div>` : `<p class="muted">${th('res_no_sends')}</p>`}</div>`
  $('#release')?.addEventListener('click', (e) => act(e.target, () => api('POST', `/api/campaigns/${c.id}/release`, {}), t('res_released')))
  $$('[data-unblock]').forEach((b) => b.addEventListener('click', async () => {
    if (!(await confirmBox(t('campblock_title'), th('campblock_text'), t('btn_clear')))) return
    await act(b, () => api('DELETE', `/api/campaigns/${c.id}/blocks/${encodeURIComponent(b.dataset.unblock)}`), t('campblock_done'))
    renderCampaign(c.id, 'overview')
  }))
  $('#preview').addEventListener('click', async (e) => {
    const res = await act(e.target, () => api('GET', '/api/preview'))
    if (!res) return
    $('#preview-box').innerHTML = res.items.length ? `<div class="tw"><table><thead><tr><th>${th('res_col_account')}</th><th>${th('preview_col_next')}</th></tr></thead><tbody>
      ${res.items.map((i) => `<tr><td><b>${esc(i.account)}</b></td><td>${i.status === 'ready'
        ? `<span class="pill ok">${esc(i.kind)}</span> ${esc(i.country)} <span class="mono">${esc(i.phone)}</span> · ${esc(i.campaign)} · ${th('preview_version', { n: i.variant })}<div style="margin-top:4px;color:var(--fg)">${esc(i.text)}</div>`
        : esc(i.status)}</td></tr>`).join('')}</tbody></table></div>` : th('preview_none')
  })
}

function variantEditor(name, variants, min, max, hint) {
  const rows = variants.length ? variants : ['']
  return `<div class="card" data-group="${name}"><div class="row"><h2 class="grow" style="margin:0">${hint.title}</h2>
      <button class="btn small" data-add="${name}" ${rows.length >= max ? 'disabled' : ''}>${th('msg_add_version')}</button></div>
    <p class="small muted" style="margin-top:6px">${hint.text}</p>
    <div class="stack">${rows.map((text, i) => `<div class="variant"><div class="variant-head"><span class="grow">${th('msg_version', { n: i + 1 })}</span>
      <span data-len>${th('msg_chars', { n: text.length })}</span>${rows.length > 1 ? `<button class="btn ghost small" data-del>${th('btn_remove')}</button>` : ''}</div>
      <textarea rows="3" data-v placeholder="${th('msg_placeholder')}">${esc(text)}</textarea></div>`).join('')}</div></div>`
}

function campaignMessages(box, r) {
  const tpl = r.campaign.templates
  const steps = [...tpl.followups]
  const draw = () => {
    box.innerHTML = `
      <details class="adv"><summary>${th('msg_tips_title')}</summary><ul class="small muted" style="margin:6px 0 0;padding-left:18px">
        <li>${th('msg_tip1')}</li>
        <li>${th('msg_tip2')}</li>
        <li>${th('msg_tip3')}</li>
        <li>${th('msg_tip4')}</li></ul></details>
      ${variantEditor('first', tpl.first, 3, 5, { title: th('msg_first'), text: th('msg_first_text') })}
      ${steps.map((v, i) => variantEditor(`f${i}`, v, 1, 5, { title: th('msg_followup', { n: i + 1 }), text: `${th('msg_followup_text', { days: r.campaign.gap_days })} ${i === steps.length - 1 ? `<a href="#" data-rmstep>${th('msg_remove_followup')}</a>` : ''}` })).join('')}
      <div class="row" style="margin-bottom:16px">${steps.length < 3 ? `<button class="btn" id="add-step">${th('msg_add_followup')}</button>` : ''}</div>
      <div class="card" style="position:sticky;bottom:10px;z-index:5"><div class="issues" id="issues"></div>
        <div class="row" style="margin-top:10px"><span class="grow small muted" id="save-note"></span><button class="btn primary" id="save">${th('msg_save')}</button></div></div>`
    bind()
    check()
  }
  const collect = () => {
    const group = (name) => $$(`[data-group="${name}"] [data-v]`, box).map((x) => x.value.trim()).filter(Boolean)
    return { first: group('first'), followups: steps.map((_, i) => group(`f${i}`)) }
  }
  // Keep what was typed (blank boxes included) before redrawing the editor.
  const sync = () => {
    tpl.first = $$('[data-group="first"] [data-v]', box).map((x) => x.value)
    steps.forEach((_, i) => { steps[i] = $$(`[data-group="f${i}"] [data-v]`, box).map((x) => x.value) })
  }
  let checkTimer = null
  const check = async () => {
    const res = await api('POST', '/api/templates/check', { templates: collect() }).catch(() => null)
    if (!res) return
    $('#issues', box).innerHTML = res.errors.map((e) => `<div class="issue err">${esc(e)}</div>`).join('')
      + res.warnings.slice(0, 6).map((w) => `<div class="issue warn">${esc(w)}</div>`).join('')
      + (!res.errors.length && !res.warnings.length ? `<div class="issue" style="background:var(--accent-soft);color:var(--accent)">${th('msg_looks_good')}</div>` : '')
  }
  const bind = () => {
    $$('[data-v]', box).forEach((ta) => ta.addEventListener('input', () => {
      ta.closest('.variant').querySelector('[data-len]').textContent = t('msg_chars', { n: ta.value.length })
      clearTimeout(checkTimer)
      checkTimer = setTimeout(check, 400)
      $('#save-note', box).textContent = t('msg_unsaved')
    }))
    $$('[data-add]', box).forEach((b) => b.addEventListener('click', () => {
      sync()
      const name = b.dataset.add
      if (name === 'first') tpl.first.push('')
      else steps[Number(name.slice(1))].push('')
      draw()
    }))
    $$('[data-del]', box).forEach((b) => b.addEventListener('click', () => {
      sync()
      const group = b.closest('[data-group]').dataset.group
      const idx = $$('.variant', b.closest('[data-group]')).indexOf(b.closest('.variant'))
      if (group === 'first') tpl.first.splice(idx, 1)
      else steps[Number(group.slice(1))].splice(idx, 1)
      draw()
    }))
    $('#add-step', box)?.addEventListener('click', () => { sync(); steps.push(['']); draw() })
    $('[data-rmstep]', box)?.addEventListener('click', (e) => { e.preventDefault(); sync(); steps.pop(); draw() })
    $('#save', box).addEventListener('click', async (e) => {
      const res = await act(e.target, () => api('POST', `/api/campaigns/${r.campaign.id}`, { templates: collect() }), t('msg_saved_toast'))
      if (res) { $('#save-note', box).textContent = t('msg_saved'); renderCampaign(r.campaign.id, 'messages') }
    })
  }
  draw()
}

function campaignLeads(box, r) {
  const c = r.campaign
  box.innerHTML = `
    <div class="grid g2">
      <div class="card"><h2>${th('leads_upload_title')}</h2>
        <p class="small muted">${th('leads_upload_text')}</p>
        <label class="drop" for="file"><span class="drop-title">${th('leads_pick')}</span><span class="drop-name small muted" id="file-name">${th('leads_no_file')}</span></label>
        <input type="file" id="file" class="sr-only" accept=".csv,text/csv">
        <div class="row" style="margin-top:10px"><button class="btn primary" id="upload">${th('leads_upload')}</button></div>
        <div id="result" style="margin-top:10px"></div></div>
      <div class="card"><h2>${th('leads_format')}</h2>
        <pre class="mono" style="background:var(--surface-2);padding:10px;border-radius:8px;overflow-x:auto;margin:0">business_name,phone,country,search_location,review_count,star_rating
Jane's Bakery,+12025550101,US,Austin,128,4.7
Bob Plumbing,07700 900123,UK,Leeds,56,4.5</pre>
        <ul class="small muted" style="padding-left:18px;margin:10px 0 0">
          <li>${th('leads_col_phone')}</li>
          <li>${th('leads_col_country')}</li>
          <li>${th('leads_col_warm')}</li>
          <li>${th('leads_col_zone')}</li>
          <li>${th('leads_col_other')}</li></ul></div>
    </div>
    <div class="card row"><span class="grow">${th('leads_summary', { total: r.total, warm: r.warm, pending: r.pending, sent: r.sent })}</span>
      <a class="btn" href="/api/campaigns/${c.id}/export">${th('leads_download')}</a></div>`
  $('#file').addEventListener('change', () => { $('#file-name').textContent = $('#file').files[0]?.name || t('leads_no_file') })
  $('#upload').addEventListener('click', async (e) => {
    const file = $('#file').files[0]
    if (!file) return toast(t('leads_choose'), true)
    const form = new FormData()
    form.append('file', file)
    const s = await act(e.target, () => api('POST', `/api/campaigns/${c.id}/upload`, form, true))
    if (!s) return
    const skipped = [['duplicate', th('leads_skip_duplicate')], ['invalid_phone', th('leads_skip_phone')], ['unknown_country', th('leads_skip_country')]]
      .filter(([k]) => s[k]).map(([k, why]) => `<li>${s[k]} ${why}</li>`).join('')
    $('#result').innerHTML = `<div class="issue" style="background:var(--accent-soft);color:var(--accent)">${th('leads_added', { added: s.added || 0, rows: s.rows })}${s.warm ? ` ${th('leads_added_warm', { n: s.warm })}` : ''}.
      ${Object.entries(s.by_country || {}).map(([k, v]) => `${k}: ${v}`).join(' · ')}
      ${Object.keys(s.by_zone || {}).length ? `<div class="small" style="margin-top:4px">${th('leads_zones', { zones: Object.entries(s.by_zone).map(([k, v]) => `${esc(k)} ${v}`).join(' · ') })}</div>` : ''}</div>${skipped ? `<ul class="small muted">${skipped}</ul>` : ''}`
    toast(t('leads_uploaded'))
  })
}

function campaignSettings(box, r) {
  const c = r.campaign
  box.innerHTML = `
    <div class="card"><h2>${th('opt_general')}</h2><div class="form-grid">
      <label class="f">${th('opt_name')}<input type="text" id="name" value="${esc(c.name)}"></label>
      <label class="f">${th('opt_gap')}<input type="number" id="gap_days" min="1" value="${c.gap_days}"></label>
      <label class="f">${th('opt_mode')}<select id="followup_mode"><option value="auto" ${c.followup_mode === 'auto' ? 'selected' : ''}>${th('opt_auto')}</option>
        <option value="manual" ${c.followup_mode === 'manual' ? 'selected' : ''}>${th('opt_manual')}</option></select></label></div>
      <div class="row" style="margin-top:12px;gap:20px">
        <label class="check"><input type="checkbox" id="send_new" ${c.send_new ? 'checked' : ''}> ${th('opt_send_new')}</label>
        <label class="check"><input type="checkbox" id="send_followups" ${c.send_followups ? 'checked' : ''}> ${th('opt_send_followups')}</label></div></div>
    <div class="row" style="margin-bottom:16px"><button class="btn primary" id="save">${th('opt_save')}</button><span class="grow"></span>
      <button class="btn danger" id="delete">${th('opt_delete')}</button></div>`
  $('#save').addEventListener('click', async (e) => {
    const body = {
      name: $('#name').value, gap_days: Number($('#gap_days').value),
      followup_mode: $('#followup_mode').value, send_new: $('#send_new').checked ? 1 : 0,
      send_followups: $('#send_followups').checked ? 1 : 0,
    }
    if (await act(e.target, () => api('POST', `/api/campaigns/${c.id}`, body), t('opt_saved'))) renderCampaign(c.id, 'settings')
  })
  $('#delete').addEventListener('click', async () => {
    if (await deleteCampaign(c.id, c.name)) location.hash = '#/campaigns'
  })
}

// ---------- inbox ----------
// A number in a list: "Label · +phone", or only the number when the label already is the number.
// A number's own name ('' = none yet: a new number's name is its phone number)
function numberName(n) {
  const digits = (x) => String(x || '').replace(/\D/g, '')
  return n.phone && n.label && digits(n.label) !== digits(n.phone) ? n.label : ''
}
// How a number is shown everywhere: "+8801711000000 - Sales", or just the number before it has a name
function numberText(n) {
  return numberName(n) ? `${n.phone} - ${numberName(n)}` : (n.phone || n.label)
}
let inboxV = null   // last seen inbox version
const drafts = new Map() // chat -> text typed but not sent: stays with its own chat, like WhatsApp
let listScroll = 0       // scroll of the chat list, kept when another chat is picked
let focusSearch = false   // the phone's Search icon: open the chat list and put the cursor in its search box
let inflight = 0    // replies still being sent (their "sending…" bubble must not vanish)
let chatAtEnd = true // the open chat shows its newest message; false once you scroll up yourself
async function renderInbox(phone) {
  const listEl = $('.conv-scroll') // only the chats scroll; the title, search and filters stay on top
  if (listEl && listEl.offsetParent) listScroll = listEl.scrollTop
  const typing = document.activeElement?.id === 'reply'
  const searching = document.activeElement?.id === 'q'
  const prevTop = $('#msgs')?.scrollTop ?? 0
  const scrolled = Boolean($('#msgs')) && phone === inboxPhone && !chatAtEnd // reading older messages in this same chat
  const q = sessionStorage.getItem('inbox-q') || ''
  const filter = sessionStorage.getItem('inbox-filter') === 'archived' ? 'all' : sessionStorage.getItem('inbox-filter') || 'all' // 'archived' no longer exists
  const params = new URLSearchParams()
  if (q) params.set('q', q)
  if (filter === 'unread') params.set('unread', '1')
  if (filter === 'fav') params.set('favourites', '1')
  if (filter === 'leads') params.set('leads', '1')
  if (filter.startsWith('label:')) params.set('label', filter.slice(6))
  const pickedNumber = sessionStorage.getItem('inbox-account') || ''
  if (pickedNumber) params.set('account', pickedNumber)
  const [{ items, numbers, account: shownNumber }, { labels }] = await Promise.all([api('GET', `/api/inbox?${params}`), api('GET', '/api/labels')])
  inboxPhone = phone || ''
  const chips = [['all', t('flt_all')], ['unread', t('flt_unread')], ['fav', t('flt_fav')], ['leads', t('flt_leads')],
    ...labels.map((l) => [`label:${l.id}`, l.name, l.color])]
  view.innerHTML = `
    <div class="card inbox ${phone ? 'has-thread' : ''}">
      <div class="inbox-list"><div class="inbox-top"><div class="list-head">
          <h2 class="grow">${th('list_title')}</h2>
              <button type="button" class="icon-btn" id="list-menu-btn" aria-label="${th('list_menu')}" title="${th('list_menu')}"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="12" cy="5" r="1.8" fill="currentColor"/><circle cx="12" cy="12" r="1.8" fill="currentColor"/><circle cx="12" cy="19" r="1.8" fill="currentColor"/></svg></button>
              <button type="button" class="round-btn" id="new-chat-btn" aria-label="${th('list_new_chat')}" title="${th('list_new_chat')}"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M12 5v14M5 12h14" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg></button>
        </div><div class="inbox-tools">
        ${numbers.length ? `<select id="inbox-acc" aria-label="${esc(t('inbox_number_label'))}"><option value="">${th('inbox_all_numbers')}</option>
          ${numbers.map((n) => `<option value="${esc(n.id)}"${n.id === shownNumber ? ' selected' : ''}>${esc(numberText(n))}</option>`).join('')}</select>` : ''}
        <input type="text" id="q" placeholder="${th('inbox_search')}" value="${esc(q)}">
        <div class="filter-chips">${chips.map(([k, name, color]) => `<button type="button" class="filter-chip${filter === k ? ' on' : ''}" data-filter="${esc(k)}">${color ? `<span class="dot-color" style="background:${esc(color)}"></span>` : ''}${esc(name)}</button>`).join('')}
          <button type="button" class="filter-chip add" id="new-list" title="${th('flt_new_list')}" aria-label="${th('flt_new_list')}">＋</button></div></div></div>
        <div class="conv-scroll">${items.length ? items.map((i) => `<a class="conv ${i.phone === phone ? 'on' : ''}" href="#/inbox/${encodeURIComponent(i.phone)}">
          ${avatarHtml(i.phone, i.name || i.phone, 46)}<div class="conv-body">
          <div class="conv-top"><b>${esc(i.name || i.phone)}</b><span class="small ${i.unread && !i.muted ? 'new' : 'muted'}">${esc(chatTime(i.last_at || i.last_in_at))}</span></div>
          <div class="conv-text">${i.opted_out ? `<span class="pill bad plain">${th('inbox_said_stop')}</span> ` : ''}${i.last_dir === 'out' && i.last_status ? `${ticksHtml(i.last_status)} ` : ''}${drafts.has(i.phone) && i.phone !== phone ? `<span class="draft">${th('inbox_draft')}</span> ${esc(drafts.get(i.phone))}` : esc(waPlain(i.last_text))}</div>
          <div class="small muted conv-meta">${esc(i.account || '')}${i.campaign ? ` · ${esc(i.campaign)}` : ''}${i.labels.map((l) => ` <span class="list-tag" style="--c:${esc(l.color)}">${esc(l.name)}</span>`).join('')}</div></div>
          <div class="conv-side">${i.pinned ? `<span title="${th('conv_pinned')}">📌</span>` : ''}${i.muted ? `<span title="${th('conv_muted')}">🔇</span>` : ''}${i.unread ? `<span class="badge${i.muted ? ' quiet' : ''}">${i.unread}</span>` : ''}</div>
          <button type="button" class="conv-menu-btn" data-conv-menu="${esc(i.phone)}" aria-label="${th('conv_menu')}"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="m7 10 5 5 5-5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></button></a>`).join('')
          : `<div class="empty">${filter === 'all' && !q ? th('inbox_empty') : th('inbox_none_filter')}</div>`}</div>
      </div>
      <div class="thread" id="thread">${phone ? '<div class="empty"><div class="spinner" style="margin:auto"></div></div>' : `<div class="empty">${th('inbox_pick')}</div>`}</div>
    </div>`
  let searchTimer = null
  $('#q').addEventListener('input', (e) => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { sessionStorage.setItem('inbox-q', e.target.value); listScroll = 0; renderInbox(phone) }, 350) })
  $('#inbox-acc')?.addEventListener('change', (e) => { sessionStorage.setItem('inbox-account', e.target.value); listScroll = 0; renderInbox(phone) })
  $$('[data-filter]').forEach((b) => b.addEventListener('click', () => { sessionStorage.setItem('inbox-filter', b.dataset.filter); listScroll = 0; renderInbox(phone) }))
  $('#new-list')?.addEventListener('click', () => labelsModal(null, []))
  $('#new-chat-btn')?.addEventListener('click', () => newChatModal(items))
  $('#list-menu-btn')?.addEventListener('click', (e) => {
    e.stopPropagation()
    popMenu(e.currentTarget, [['starred', 'list_starred'], ['readall', 'list_mark_all']], async (what) => {
      if (what === 'starred') starredAllModal()
      else if (await act(null, () => api('POST', '/api/inbox/read-all', {}))) renderInbox(phone)
    })
  })
  const byPhone = new Map(items.map((i) => [i.phone, i]))
  $('.inbox-list').addEventListener('click', (e) => {
    const button = e.target.closest('[data-conv-menu]')
    if (!button) return
    e.preventDefault()
    e.stopPropagation()
    const c = byPhone.get(button.dataset.convMenu)
    popMenu(button, chatEntries(c, false), (action) => runChatAction(c.phone, action, { name: c.name || c.phone, labels: c.labels }))
  })
  $('.conv-scroll').scrollTop = listScroll
  if (phone) await renderThread(phone)
  if (focusSearch) { focusSearch = false; if (!phone) { window.scrollTo(0, 0); $('#q')?.focus() } }
  if (typing) $('#reply')?.focus()
  if (searching) { const q2 = $('#q'); q2.focus(); q2.setSelectionRange(q2.value.length, q2.value.length) }
  if (scrolled && $('#msgs')) { chatAtEnd = false; $('#msgs').scrollTop = prevTop }
  refreshFoot()
  // Live: ask every 1.5 s whether anything changed; redraw only then.
  const hash = location.hash
  clearInterval(timer)
  timer = setInterval(async () => {
    // never redraw while recording a voice message or with a file waiting to be sent
    const busy = $('#rec-bar') && !$('#rec-bar').hidden || $('#attach-preview') && !$('#attach-preview').hidden
    // never redraw while a message menu or chat menu is open: the redraw would close it before the click lands
    if (location.hash !== hash || inflight || busy || document.querySelector('.modal-bg, .msg-menu:not([hidden]), .pop-menu, .msgs.selecting')) return
    const res = await api('GET', '/api/inbox/version').catch(() => null)
    if (!res || document.querySelector('.msgs.selecting')) return // you started selecting while it asked
    if (inboxV !== null && res.v !== inboxV) { inboxV = res.v; await renderInbox(phone).catch(() => {}) }
    inboxV = res.v
  }, 1500)
}

const EMOJI = ['😀', '😁', '😂', '🤣', '😊', '😇', '🙂', '😉', '😍', '🥰', '😘', '😋', '😎', '🤩', '🥳', '🤔',
  '🤗', '🙄', '😏', '😌', '😴', '😢', '😭', '😤', '😡', '😱', '😳', '🥺', '🙏', '👍', '👎', '👌', '✌️', '🤝',
  '👏', '🙌', '💪', '👋', '👀', '❤️', '🧡', '💛', '💚', '💙', '💜', '🖤', '💯', '🔥', '✨', '⭐', '🎉', '🎁',
  '✅', '❌', '⚠️', '❓', '❗', '💬', '📞', '📍', '📅', '⏰', '💰', '💵', '🛒', '📦', '🚚', '🏠', '🍕', '☕']

// A photo opens on top of the page, like WhatsApp: arrows or swipe keys go through the photos of that chat or list.
document.addEventListener('click', (e) => {
  const link = e.target.closest('a.lb')
  if (!link || e.metaKey || e.ctrlKey || e.shiftKey) return
  e.preventDefault()
  const group = link.closest('#msgs, .media-grid') || document
  const links = [...group.querySelectorAll('a.lb')]
  let at = Math.max(0, links.indexOf(link))
  const box = document.createElement('div')
  box.className = 'viewer'
  box.setAttribute('role', 'dialog')
  box.setAttribute('aria-modal', 'true')
  box.innerHTML = `<div class="viewer-bar"><span class="small" id="v-count"></span>
      <a class="icon-btn" id="v-save" download aria-label="${th('viewer_save')}" title="${th('viewer_save')}"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M12 4v10m0 0-4-4m4 4 4-4M5 19h14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg></a>
      <button type="button" class="icon-btn" id="v-close" aria-label="${th('btn_close')}" title="${th('btn_close')}">✕</button></div>
    <button type="button" class="viewer-nav prev" id="v-prev" aria-label="${th('viewer_prev')}">‹</button>
    <img class="viewer-img" id="v-img" alt="">
    <button type="button" class="viewer-nav next" id="v-next" aria-label="${th('viewer_next')}">›</button>`
  document.body.appendChild(box)
  const show = () => {
    const src = links[at].getAttribute('href')
    $('#v-img', box).src = src
    $('#v-save', box).href = src
    $('#v-save', box).setAttribute('download', decodeURIComponent(src.split('/').pop()).replace(/^\d{8}-\d{6}-[0-9a-f]{8}-/, ''))
    $('#v-count', box).textContent = links.length > 1 ? `${at + 1} / ${links.length}` : ''
    $('#v-prev', box).hidden = at === 0
    $('#v-next', box).hidden = at === links.length - 1
  }
  const step = (d) => { at = Math.min(links.length - 1, Math.max(0, at + d)); show() }
  const close = () => { document.removeEventListener('keydown', onKey, true); box.remove() }
  const onKey = (k) => {
    if (k.key === 'Escape') { k.stopPropagation(); close() }
    else if (k.key === 'ArrowLeft') step(-1)
    else if (k.key === 'ArrowRight') step(1)
  }
  document.addEventListener('keydown', onKey, true)
  $('#v-close', box).addEventListener('click', close)
  $('#v-prev', box).addEventListener('click', (ev) => { ev.stopPropagation(); step(-1) })
  $('#v-next', box).addEventListener('click', (ev) => { ev.stopPropagation(); step(1) })
  box.addEventListener('click', (ev) => { if (ev.target === box) close() })
  show()
  $('#v-close', box).focus()
})

// What kind of file a document is, from its name: a coloured badge and a plain name for it.
const DOC_KINDS = [
  [['csv', 'tsv'], 'sheet', 'doc_t_csv'], [['xls', 'xlsx', 'xlsm', 'xlsb', 'ods', 'numbers'], 'sheet', 'doc_t_excel'],
  [['doc', 'docx', 'odt', 'rtf', 'pages'], 'word', 'doc_t_word'], [['ppt', 'pptx', 'odp', 'key'], 'slides', 'doc_t_ppt'],
  [['pdf'], 'pdf', 'doc_t_pdf'], [['txt', 'log', 'md'], 'text', 'doc_t_text'],
  [['zip', 'rar', '7z', 'tar', 'gz'], 'zip', 'doc_t_zip'], [['json', 'xml', 'html', 'htm'], 'text', 'doc_t_code'],
]
const TEXT_PREVIEW = ['csv', 'tsv', 'txt', 'log', 'md', 'json']
const docName = (name) => name.replace(/^\d{8}-\d{6}-[0-9a-f]{8}-/, '')
const docExt = (name) => (docName(name).includes('.') ? docName(name).split('.').pop().toLowerCase() : '')
function fmtBytes(n) {
  if (n === null || n === undefined) return ''
  if (n < 1024) return `${n} B`
  if (n < 1048576) return `${Math.max(1, Math.round(n / 1024))} KB`
  return n < 1073741824 ? `${(n / 1048576).toFixed(1)} MB` : `${(n / 1073741824).toFixed(2)} GB`
}
function docKind(name) {
  const ext = docExt(name)
  const hit = DOC_KINDS.find(([list]) => list.includes(ext))
  return { ext, cls: hit ? hit[1] : 'file', label: hit ? t(hit[2]) : ext ? t('doc_t_file', { ext: ext.toUpperCase() }) : t('doc_t_unknown') }
}
// A document like in WhatsApp: type badge, name, "what kind of file · size", and two actions: Open and Save.
function docHtml(name, size, sending = false) {
  const k = docKind(name)
  const info = [k.label, fmtBytes(size)].filter(Boolean).join(' · ')
  return `<div class="doc-card"><span class="doc-badge dk-${k.cls}" aria-hidden="true">${esc((k.ext || 'file').slice(0, 4).toUpperCase())}</span>
    <span class="doc-info"><b class="doc-name" title="${esc(docName(name))}">${esc(docName(name))}</b><span class="small muted">${esc(info)}</span></span>
    ${sending ? '' : `<span class="doc-actions"><button type="button" class="btn small" data-doc-open="${esc(name)}">${th('doc_open')}</button>
      <a class="btn small" href="/api/media/${encodeURIComponent(name)}?download=1" download="${esc(docName(name))}">${th('doc_save')}</a></span>`}</div>`
}
function parseCsv(text, delim) {
  const rows = []
  let row = [], cell = '', quoted = false
  for (let i = 0; i < text.length; i++) {
    const c = text[i]
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { cell += '"'; i++ } else if (c === '"') quoted = false
      else cell += c
    } else if (c === '"') quoted = true
    else if (c === delim) { row.push(cell); cell = '' }
    else if (c === '\n' || c === '\r') {
      if (c === '\r' && text[i + 1] === '\n') i++
      row.push(cell); cell = ''
      if (row.length > 1 || row[0] !== '') rows.push(row)
      row = []
    } else cell += c
  }
  if (cell !== '' || row.length) { row.push(cell); rows.push(row) }
  return rows
}
// "Open": CSV and text files and PDFs show right here; Excel, Word and the rest cannot be shown by a browser, so they
// are saved and open in their own app.
document.addEventListener('click', async (e) => {
  const btn = e.target.closest('[data-doc-open]')
  if (!btn) return
  const name = btn.dataset.docOpen
  const k = docKind(name)
  const src = `/api/media/${encodeURIComponent(name)}`
  const save = `<a class="btn" href="${src}?download=1" download="${esc(docName(name))}">${th('doc_save')}</a>`
  if (k.ext === 'pdf') {
    modal(`<h2 class="doc-title">${esc(docName(name))}</h2><iframe class="doc-frame" src="${src}" title="${esc(docName(name))}"></iframe>
      <div class="actions">${save}<button class="btn" data-close>${th('btn_close')}</button></div>`).el.querySelector('.modal').classList.add('wide')
    return
  }
  if (!TEXT_PREVIEW.includes(k.ext)) {
    const a = document.createElement('a')
    a.href = `${src}?download=1`
    a.download = docName(name)
    a.click()
    toast(t('doc_saved_open_with'))
    return
  }
  btn.disabled = true
  try {
    const res = await fetch(src)
    if (!res.ok) throw new Error(t('doc_open_failed'))
    const size = Number(res.headers.get('Content-Length')) || 0
    if (size > 1500000) throw new Error(t('doc_too_big'))
    const text = await res.text()
    let body
    if (k.ext === 'csv' || k.ext === 'tsv') {
      const first = text.split(/\r?\n/, 1)[0]
      const delim = k.ext === 'tsv' ? '\t' : [',', ';', '\t'].map((d) => [d, first.split(d).length]).sort((x, y) => y[1] - x[1])[0][0]
      const rows = parseCsv(text, delim)
      const cut = rows.length > 300
      const cells = (r, tag) => r.map((c) => `<${tag}>${esc(c)}</${tag}>`).join('')
      body = `<div class="tw doc-sheet-wrap"><table class="doc-table"><thead><tr>${cells(rows[0] || [], 'th')}</tr></thead>
        <tbody>${rows.slice(1, 300).map((r) => `<tr>${cells(r, 'td')}</tr>`).join('')}</tbody></table></div>
        ${cut ? `<p class="small muted">${th('doc_rows_cut', { n: 300 })}</p>` : ''}`
    } else body = `<pre class="doc-text">${esc(text)}</pre>`
    modal(`<h2 class="doc-title">${esc(docName(name))}</h2>${body}<div class="actions">${save}<button class="btn" data-close>${th('btn_close')}</button></div>`).el.querySelector('.modal').classList.add('wide')
  } catch (err) {
    toast(err.message, true)
  } finally {
    btn.disabled = false
  }
})

// Photo / video / document inside a chat bubble (saved file, or a local file still sending).
function mediaHtml(name, type, localFile, size) {
  if (localFile) {
    const url = URL.createObjectURL(localFile)
    if (localFile.type.startsWith('image/')) return `<img class="bubble-media" src="${url}" alt="">`
    if (localFile.type.startsWith('video/')) return `<video class="bubble-media" src="${url}" controls></video>`
    if (localFile.type.startsWith('audio/')) return `<audio class="bubble-audio" src="${url}" controls></audio>`
    return docHtml(localFile.name, localFile.size, true)
  }
  if (!name) return ''
  const src = `/api/media/${encodeURIComponent(name)}`
  if (type === 'sticker') return `<img class="bubble-media sticker" src="${src}" alt="${th('media_photo_alt')}">`
  if (type === 'image') return `<a class="lb" href="${src}"><img class="bubble-media" src="${src}" alt="${th('media_photo_alt')}"></a>`
  if (type === 'video') return `<video class="bubble-media" src="${src}" controls preload="metadata"></video>`
  if (type === 'voice' || type === 'audio') return `<audio class="bubble-audio" src="${src}" controls preload="metadata"></audio>`
  return docHtml(name, size)
}

// Ticks like WhatsApp: clock = sending, one grey tick = sent, two grey = delivered, two blue = read.
const TICK_SVG = {
  pending: '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M8 4.5V8l2.3 1.4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>',
  server_ack: '<svg viewBox="0 0 16 11" width="16" height="11" aria-hidden="true"><path d="M3.5 5.8 7 9.3 14.5 1.7" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  delivered: '<svg viewBox="0 0 18 11" width="18" height="11" aria-hidden="true"><path d="M1 5.8 4.5 9.3 12 1.7M7 8.3l1.1 1 7.4-7.6" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  error: '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><circle cx="8" cy="8" r="6.5" fill="currentColor"/><path d="M8 4.5v4.2M8 10.8v.1" stroke="#fff" stroke-width="1.7" stroke-linecap="round"/></svg>',
}
TICK_SVG.read = TICK_SVG.delivered
function ticksHtml(status) {
  if (!TICK_SVG[status]) return ''
  return `<span class="ticks ${status}" title="${esc(t(`tick_${status}`))}">${TICK_SVG[status]}</span>`
}

// Round picture: initials first, the profile picture on top when WhatsApp has one.
function avatarHtml(phone, name, size = 40) {
  const hue = [...String(phone)].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 0)
  const initial = (String(name || '').trim().match(/[\p{L}\p{N}]/u) || [''])[0].toUpperCase()
  return `<span class="avatar" style="--h:${hue};width:${size}px;height:${size}px;font-size:${Math.round(size * 0.42)}px"><span>${esc(initial)}</span><img src="/api/avatar/${encodeURIComponent(phone)}" alt="" loading="lazy"></span>`
}
document.addEventListener('click', (e) => {
  if (e.target.closest('.msg-menu')) return
  $$('.msg-menu').forEach((m) => { m.hidden = true })
  $$('.pop-menu').forEach((m) => m.remove())
})
// Coming back to the dashboard reads the open chat (it was not read while you were elsewhere).
const readOpenChat = () => {
  if (document.visibilityState === 'visible' && document.hasFocus() && location.hash.startsWith('#/inbox/') && !document.querySelector('.msgs.selecting')) renderInbox(inboxPhone || undefined)
}
document.addEventListener('visibilitychange', readOpenChat)
window.addEventListener('focus', readOpenChat)
document.addEventListener('error', (e) => { if (e.target.matches?.('.avatar img')) e.target.remove() }, true) // no picture: keep the initials


// One chat bubble: text, file, the message it answers, ticks, reaction badge. A call is a centered line.
function bubbleHtml(m) {
  if (m.kind === 'call') return `<div class="call-pill">${esc(m.text)} · ${esc(clock(m.at))}</div>`
  const out = m.direction === 'out'
  const reaction = m.reaction_them || m.reaction_me
  const body = m.deleted
    ? `<div class="text deleted">${esc(out ? t('th_deleted_you') : t('th_deleted_them'))}</div>`
    : `${m.quote_text ? `<div class="quote">${esc(m.quote_text)}</div>` : ''}${mediaHtml(m.media, m.media_type, undefined, m.media_size)}${m.text ? `<div class="text">${waFormat(m.text)}</div>` : ''}`
  return `<div class="bubble ${out ? 'out' : ''}${reaction ? ' has-reaction' : ''}" data-id="${m.id ?? ''}">
    ${m.id ? `<button type="button" class="bubble-menu-btn" data-menu="${m.id}" aria-label="${esc(t('menu_open'))}"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="m7 10 5 5 5-5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></button>` : ''}${body}
    <div class="meta">${m.starred ? '<span class="star" aria-hidden="true">★</span> ' : ''}${m.edited && !m.deleted ? `${esc(t('th_edited'))} · ` : ''}${esc(clock(m.at))}${out && !m.deleted ? ticksHtml(m.status) : ''}</div>
    ${reaction ? `<span class="reaction-badge">${esc(m.reaction_them || '')}${esc(m.reaction_me || '')}</span>` : ''}</div>`
}

// ---------- chat actions: pin, mute, lists, clear, delete, block, contact info ----------
let inboxPhone = '' // the chat that is open in the Inbox ('' = none)

// A small menu next to a button. entries: [key, textKey, danger?].
function popMenu(anchor, entries, onPick) {
  $$('.pop-menu').forEach((m) => m.remove())
  const menu = document.createElement('div')
  menu.className = 'msg-menu pop-menu'
  menu.innerHTML = entries.map(([key, textKey, danger]) => `<button type="button" class="msg-item${danger ? ' danger' : ''}" data-pick="${key}">${esc(t(textKey))}</button>`).join('')
  document.body.append(menu)
  const r = anchor.getBoundingClientRect()
  const w = menu.offsetWidth, h = menu.offsetHeight
  menu.style.left = `${Math.max(8, Math.min(window.innerWidth - w - 8, r.right - w))}px`
  const below = r.bottom + h + 8 <= window.innerHeight
  menu.style.top = `${Math.max(8, Math.min(window.innerHeight - h - 8, below ? r.bottom + 4 : r.top - h - 4))}px`
  $$('[data-pick]', menu).forEach((b) => b.addEventListener('click', () => { menu.remove(); onPick(b.dataset.pick) }))
}

function chatEntries(c, inThread) {
  return [
    ...(inThread ? [['info', 'chat_info'], ['search', 'search_chat'], ['starred', 'chat_starred']] : []),
    [c.pinned ? 'unpin' : 'pin', c.pinned ? 'chat_unpin' : 'chat_pin'],
    [c.muted ? 'unmute' : 'mute', c.muted ? 'chat_unmute' : 'chat_mute'],
    [c.favourite ? 'unfavourite' : 'favourite', c.favourite ? 'chat_unfavourite' : 'chat_favourite'],
    ['unread', 'chat_unread'],
    ['lists', 'chat_lists'],
    ['clear', 'chat_clear', true],
    ['delete', 'chat_delete', true],
    [c.blocked ? 'unblock' : 'block', c.blocked ? 'chat_unblock' : 'chat_block', true],
  ]
}

const CHAT_CONFIRM = {
  clear: ['clear_title', 'clear_text', 'clear_button'],
  delete: ['chatdel_title', 'chatdel_text', 'chatdel_button'],
  block: ['block_title', 'block_text', 'block_button'],
  unblock: ['unblock_title', 'unblock_text', 'unblock_button'],
}

async function runChatAction(phone, action, ctx = {}) {
  const refresh = () => renderInbox(inboxPhone || undefined)
  if (action === 'info') return infoModal(phone)
  if (action === 'search') return ctx.openSearch?.()
  if (action === 'starred') return starredModal(ctx.th)
  if (action === 'lists') return labelsModal(phone, (ctx.labels || []).map((l) => l.id))
  if (CHAT_CONFIRM[action]) {
    const [title, text, button] = CHAT_CONFIRM[action]
    if (!(await confirmBox(t(title, { name: ctx.name || phone }), th(text), t(button), action !== 'unblock'))) return
  }
  if (!(await act(null, () => api('POST', `/api/inbox/${encodeURIComponent(phone)}/action`, { action })))) return
  if (action === 'delete' && inboxPhone === phone) location.hash = '#/inbox'
  else refresh()
}

// "+" next to Chats: search your chats, or type a full number to start a new chat from the number you pick.
async function newChatModal(items) {
  let numbers = []
  try { numbers = (await api('GET', '/api/chat-numbers')).numbers } catch { /* the form then says no number is online */ }
  let last = ''
  try { last = localStorage.getItem('newchat-account') || '' } catch { /* private window */ }
  const picked = numbers.find((n) => n.id === last) || numbers[0]
  const digitsOf = (x) => String(x).replace(/\D/g, '')
  modal(`<h2>${th('newchat_title')}</h2>
    ${numbers.length ? `<label class="f">${th('newchat_from')}<select id="nc-acc">${numbers.map((n) => `<option value="${esc(n.id)}"${picked && n.id === picked.id ? ' selected' : ''}>${esc(numberText(n))}</option>`).join('')}</select></label>`
    : ''}
    <div class="search-field"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6"/><path d="m15 15 5 5"/></svg>
      <input type="text" id="nc-q" placeholder="${esc(t('newchat_search'))}" aria-label="${esc(t('newchat_search'))}" autocomplete="off"></div>
    <div class="fw-list">
      <button type="button" class="fw-row" id="nc-new" hidden><span class="avatar-plain" aria-hidden="true">+</span><span class="grow"><b id="nc-new-text"></b><span class="small muted" id="nc-new-from"></span></span></button>
      ${items.map((i) => `<a class="fw-row" href="#/inbox/${encodeURIComponent(i.phone)}" data-key="${esc(`${i.name || ''} ${i.phone} @${i.username || ''}`.toLowerCase())}" data-digits="${esc(digitsOf(i.phone))}">${avatarHtml(i.phone, i.name || i.phone, 34)}<span class="grow">${esc(i.name || i.phone)}<span class="small muted"> ${esc(i.phone)}${i.username ? ` · @${esc(i.username)}` : ''}</span></span></a>`).join('')}</div>
    <p class="muted" id="nc-none" hidden>${th('newchat_none')}</p>
    <p class="small muted" id="nc-hint" hidden>${th('newchat_hint')}</p>
    <div class="actions"><button class="btn" data-close>${th('btn_close')}</button></div>`,
  (el, close) => {
    const input = $('#nc-q', el)
    const box = $('#nc-new', el)
    const fromLabel = () => { const o = $('#nc-acc', el)?.selectedOptions[0]; return o ? o.textContent : '' }
    const refresh = () => {
      const q = input.value.trim().toLowerCase().replace(/^@/, '@')
      $$('a.fw-row', el).forEach((row) => { row.hidden = Boolean(q) && !row.dataset.key.includes(q) })
      const digits = digitsOf(q)
      const isNumber = numbers.length > 0 && digits.length >= 7 && /^[+\d\s()-]+$/.test(q)
      const matches = $$('a.fw-row', el).some((row) => !row.hidden) // a number that already matches a chat just lists that chat
      box.hidden = !(isNumber && !matches)
      $('#nc-hint', el).hidden = box.hidden
      if (!box.hidden) {
        $('#nc-new-text', el).textContent = t('newchat_message_number', { number: input.value.trim() })
        $('#nc-new-from', el).textContent = ` ${t('newchat_message_from', { account: fromLabel() })}`
      }
      $('#nc-none', el).hidden = !q || box.hidden === false || $$('a.fw-row', el).some((row) => !row.hidden)
    }
    input.addEventListener('input', refresh)
    $('#nc-acc', el)?.addEventListener('change', refresh)
    box.addEventListener('click', async () => {
      const account = $('#nc-acc', el).value
      const res = await act(box, () => api('POST', '/api/chats/new', { account, number: input.value }))
      if (!res) return
      try { localStorage.setItem('newchat-account', account) } catch { /* private window */ }
      if (res.message) toast(res.message)
      close()
      location.hash = `#/inbox/${encodeURIComponent(res.phone)}`
    })
    $$('a.fw-row', el).forEach((row) => row.addEventListener('click', close))
    input.focus()
  })
}

// A phone number clicked inside a chat: is it on WhatsApp, and is there a chat with it?
async function numberModal(raw, fromPhone) {
  modal(`<h2>${esc(raw)}</h2><p class="muted">${th('num_checking')}</p><div class="actions"><button class="btn" data-close>${th('btn_close')}</button></div>`, async (el, close) => {
    try {
      const r = await api('GET', `/api/number-check?number=${encodeURIComponent(raw)}&from=${encodeURIComponent(fromPhone)}`)
      $('p', el).innerHTML = `<b>${esc(r.phone)}</b> ${th(r.exists ? 'num_on_wa' : 'num_not_on_wa')}${r.exists && !r.chat ? `<br>${th('num_no_chat')}` : ''}`
      if (r.exists) {
        const go = document.createElement('a')
        go.className = 'btn primary'
        go.href = `#/inbox/${encodeURIComponent(r.phone)}`
        go.textContent = t(r.chat ? 'num_open' : 'num_start')
        go.addEventListener('click', async (e) => {
          if (!r.chat) {
            e.preventDefault()
            if (!(await act(go, () => api('POST', '/api/number-start', { number: raw, from: fromPhone })))) return
            location.hash = `#/inbox/${encodeURIComponent(r.phone)}`
          }
          close()
        })
        $('.actions', el).prepend(go)
      }
    } catch (err) { $('p', el).textContent = err.message }
  })
}

// Starred messages of every chat.
async function starredAllModal() {
  const { items } = await api('GET', '/api/starred')
  modal(`<h2>${th('starred_title')}</h2><div class="star-list">${items.length ? items.map((x) => `<a class="star-row" href="#/inbox/${encodeURIComponent(x.phone)}"><span class="small muted">${esc(x.name || x.phone)} · ${esc(when(x.at))}</span><div>${esc(waPlain(x.text) || (x.media_type ? t(`media_${x.media_type}`) : ''))}</div></a>`).join('') : `<p class="muted">${th('starred_none')}</p>`}</div>
    <div class="actions"><button class="btn" data-close>${th('btn_close')}</button></div>`,
  (el, close) => $$('.star-row', el).forEach((row) => row.addEventListener('click', close)))
}

// "Add to list": tick the lists this chat is on; make or delete lists here too. phone null = only make a list.
async function labelsModal(phone, current) {
  const { labels } = await api('GET', '/api/labels')
  const reopen = (ids) => labelsModal(phone, ids)
  const chats = phone ? [] : (await api('GET', '/api/inbox')).items
  modal(`<h2>${th(phone ? 'lists_title' : 'flt_new_list')}</h2>
    ${phone ? `<div class="lists">${labels.length ? labels.map((l) => `<label class="list-row"><input type="checkbox" value="${l.id}" ${current.includes(l.id) ? 'checked' : ''}><span class="dot-color" style="background:${esc(l.color)}"></span><span class="grow">${esc(l.name)}</span>
      <button type="button" class="btn ghost small" data-del-list="${l.id}" data-name="${esc(l.name)}" title="${th('lists_delete')}" aria-label="${th('lists_delete')}">✕</button></label>`).join('') : `<p class="muted">${th('lists_none')}</p>`}</div>` : ''}
    ${phone ? '' : `<div class="small muted" style="margin-top:10px">${th('lists_add_chats')}</div><div class="fw-list" id="list-chats">${chats.map((i) => `<label class="fw-row"><input type="checkbox" value="${esc(i.phone)}">${avatarHtml(i.phone, i.name || i.phone, 34)}<span class="grow">${i.name ? `${esc(i.name)}<span class="small muted"> ${esc(i.phone)}</span>` : esc(i.phone)}</span></label>`).join('')}</div>`}
    ${phone ? `<div class="row" style="gap:8px;margin-top:10px"><input type="text" id="new-list-name" placeholder="${th('lists_new')}" maxlength="30"><button type="button" class="btn small" id="add-list">${th('lists_add')}</button></div>
    <div class="actions"><button class="btn" data-close>${th('btn_cancel')}</button><button class="btn primary" id="lists-save">${th('btn_save')}</button></div>`
    : `<input type="text" id="new-list-name" class="list-new-name" placeholder="${th('lists_new')}" maxlength="30" aria-label="${th('lists_new')}">
    <div class="actions list-new-actions"><button class="btn" data-close>${th('btn_cancel')}</button><button type="button" class="btn primary" id="add-list">${th('lists_add')}</button></div>`}`,
  (el, close) => {
    const checked = () => $$('.lists input:checked', el).map((c) => Number(c.value))
    $('#add-list', el).addEventListener('click', async (e) => {
      const made = await act(e.target, () => api('POST', '/api/labels', { name: $('#new-list-name', el).value, color: '#d69a1e' }))
      if (!made) return
      const ids = phone ? [...checked(), made.id] : current
      if (!phone) {
        // Chats picked for the new list join it (they keep the lists they already had).
        const byPhone = new Map(chats.map((i) => [i.phone, i]))
        for (const c of $$('#list-chats input:checked', el)) {
          const have = (byPhone.get(c.value)?.labels || []).map((l) => l.id)
          await api('POST', `/api/inbox/${encodeURIComponent(c.value)}/labels`, { label_ids: [...have, made.id] }).catch(() => {})
        }
      }
      close()
      if (phone) reopen(ids)
      else renderInbox(inboxPhone || undefined)
    })
    $$('[data-del-list]', el).forEach((b) => b.addEventListener('click', async (e) => {
      e.preventDefault()
      const keep = checked()
      close()
      if (!(await confirmBox(t('lists_delete_title', { name: b.dataset.name }), th('lists_delete_text'), t('btn_delete'), true))) return reopen(keep)
      await act(null, () => api('DELETE', `/api/labels/${b.dataset.delList}`))
      reopen(keep.filter((id) => id !== Number(b.dataset.delList)))
      renderInbox(inboxPhone || undefined)
    }))
    $('#lists-save', el)?.addEventListener('click', async (e) => {
      if (await act(e.target, () => api('POST', `/api/inbox/${encodeURIComponent(phone)}/labels`, { label_ids: checked() }))) { close(); renderInbox(inboxPhone || undefined) }
    })
  })
}

async function infoModal(phone) {
  const c = await api('GET', `/api/contact/${encodeURIComponent(phone)}`)
  modal(`<div class="info-card">${avatarHtml(c.phone, c.name || c.phone, 84)}
    <h2>${esc(c.name || c.phone)}</h2><div class="muted">${esc(c.phone)}</div>
    ${c.push_name && c.push_name !== c.name ? `<div class="small muted">~ ${esc(c.push_name)}</div>` : ''}
    <div class="small muted" style="margin-top:8px">${th('info_about')}</div>
    <p class="info-about">${c.about ? esc(c.about) : `<span class="muted">${th('info_about_none')}</span>`}</p></div>
    <div class="info-rows small">
      <div>${th('info_via', { account: esc(c.account || '—') })}</div>
      ${c.campaign ? `<div>${th('info_campaign', { name: esc(c.campaign) })}</div>` : ''}
      <div>${th('info_files', { n: c.media })}</div><div>${th('info_starred', { n: c.starred })}</div>
      ${c.labels.length ? `<div>${th('info_lists')}: ${c.labels.map((l) => `<span class="list-tag" style="--c:${esc(l.color)}">${esc(l.name)}</span>`).join(' ')}</div>` : ''}
      ${Object.keys(c.fields).length ? `<div class="info-fields"><b>${th('info_fields')}</b>${Object.entries(c.fields).map(([k, v]) => `<div><span class="muted">${esc(k)}:</span> ${esc(v)}</div>`).join('')}</div>` : ''}
    </div><div class="actions"><button class="btn" data-close>${th('btn_close')}</button></div>`)
}

function starredModal(thread) {
  const starred = thread.messages.filter((m) => m.starred && !m.deleted)
  const m = modal(`<h2>${th('star_title')}</h2><div class="star-list">${starred.length ? starred.map((x) => `<button type="button" class="star-row" data-jump="${x.id}"><span class="small muted">${esc(when(x.at))}</span><div>${esc(waPlain(x.text) || t(`media_${x.media_type}`))}</div></button>`).join('') : `<p class="muted">${th('star_none')}</p>`}</div>
    <div class="actions"><button class="btn" data-close>${th('btn_close')}</button></div>`,
  (el, close) => $$('[data-jump]', el).forEach((b) => b.addEventListener('click', () => {
    close()
    const bubble = $(`.bubble[data-id="${b.dataset.jump}"]`)
    bubble?.scrollIntoView({ block: 'center' })
    bubble?.classList.add('current')
    setTimeout(() => bubble?.classList.remove('current'), 1800)
  })))
  return m
}

let presenceTimer = null
async function renderThread(phone) {
  const seen = document.visibilityState === 'visible' && document.hasFocus() ? 1 : 0 // like WhatsApp Web: read only while you look at it
  const th = await api('GET', `/api/inbox/${encodeURIComponent(phone)}?seen=${seen}`)
  const box = $('#thread')
  const defaultLine = tx('pres_default', { phone: esc(th.phone), account: esc(th.account || '—') })
  const canReply = !th.opted_out && !th.blocked && th.conn_state === 'connected'
  box.innerHTML = `
    <div class="thread-head"><a class="btn ghost small back" href="#/inbox">←</a><button type="button" class="head-info" id="head-info" aria-label="${tx('chat_info')}" title="${tx('chat_info')}">${avatarHtml(th.phone, th.name || th.phone, 40)}</button>
      <div class="grow head-info" id="head-info-text" role="button" tabindex="0" title="${tx('chat_info')}"><b>${esc(th.name || th.phone)}</b><div class="small muted" id="presence-line">${defaultLine}</div></div>
      ${th.opted_out ? `<span class="pill bad">${tx('th_said_stop')}</span>` : ''}
      <button type="button" class="list-btn" id="add-list-btn" aria-haspopup="true"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 4h14v17l-7-4-7 4z"/></svg><span>${tx('add_to_list')}</span><svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="m7 10 5 5 5-5" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg></button>
      <button type="button" class="icon-btn" id="chat-search-btn" aria-label="${tx('search_chat')}" title="${tx('search_chat')}"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6" fill="none" stroke="currentColor" stroke-width="2"/><path d="m15 15 5 5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg></button>
      <button type="button" class="icon-btn" id="chat-menu-btn" aria-label="${tx('chat_menu')}" title="${tx('chat_menu')}"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="12" cy="5" r="1.8" fill="currentColor"/><circle cx="12" cy="12" r="1.8" fill="currentColor"/><circle cx="12" cy="19" r="1.8" fill="currentColor"/></svg></button></div>
    <div class="chat-search" id="chat-search" hidden><input type="text" id="cs-input" placeholder="${tx('search_placeholder')}" autocomplete="off"><span class="small muted" id="cs-count"></span>
      <button type="button" class="icon-btn" id="cs-prev" aria-label="${tx('search_prev')}">↑</button><button type="button" class="icon-btn" id="cs-next" aria-label="${tx('search_next')}">↓</button>
      <button type="button" class="icon-btn" id="cs-close" aria-label="${tx('search_close')}">✕</button></div>
    <div class="msgs" id="msgs">${bubblesHtml(th.messages)}</div>
    <div class="compose">${th.opted_out ? `<p class="small" style="color:var(--danger);margin:0">${tx('th_opted_out')}</p>`
      : th.blocked ? `<p class="small row" style="color:var(--warn);margin:0">${tx('th_blocked')} <button type="button" class="btn small" id="unblock-btn">${tx('th_unblock')}</button></p>`
      : th.conn_state !== 'connected' ? `<p class="small" style="color:var(--warn);margin:0">${tx('th_not_connected', { account: esc(th.account || t('th_the_account')) })}</p>` : ''}
      <div class="qr-pop" id="qr-pop" hidden></div>
      <div class="reply-bar" id="reply-bar" hidden></div>
      <div class="attach-preview" id="attach-preview" hidden></div>
      <div class="emoji-panel" id="emoji-panel" hidden>${EMOJI.map((e) => `<button type="button" data-emoji="${e}">${e}</button>`).join('')}</div>
      <div class="attach-menu" id="attach-menu" hidden>
        <button type="button" data-pick="image/*,video/*">${tx('th_photos')}</button>
        <button type="button" data-pick="*/*">${tx('th_document')}</button>
        <button type="button" data-pick="image/webp" data-sticker="1">${tx('att_sticker')}</button>
        <button type="button" data-extra="place">${tx('att_location')}</button>
        <button type="button" data-extra="contact">${tx('att_contact')}</button>
        <button type="button" data-extra="poll">${tx('att_poll')}</button></div>
      <input type="file" id="attach-file" hidden>
      <div class="composer">
        <button type="button" class="icon-btn" id="attach-btn" aria-label="${tx('th_attach')}" title="${tx('th_attach')}" ${canReply ? '' : 'disabled'}>
          <svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true"><path fill="currentColor" d="M11 5h2v6h6v2h-6v6h-2v-6H5v-2h6z"/></svg></button>
        <button type="button" class="icon-btn" id="emoji-btn" aria-label="${tx('th_emoji')}" title="${tx('th_emoji')}" ${canReply ? '' : 'disabled'}>
          <svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="1.8" d="M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z"/><circle cx="9" cy="10" r="1.3" fill="currentColor"/><circle cx="15" cy="10" r="1.3" fill="currentColor"/><path fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" d="M8 14.5c1 1.5 2.4 2.2 4 2.2s3-.7 4-2.2"/></svg></button>
        <textarea id="reply" rows="1" aria-label="${tx('th_reply')}" placeholder="${tx('th_type')}" ${canReply ? '' : 'disabled'}></textarea>
        <div class="rec-bar" id="rec-bar" hidden><span class="rec-dot"></span><span id="rec-time">0:00</span><span class="grow small muted">${tx('th_recording')}</span>
          <button type="button" class="icon-btn" id="rec-cancel" aria-label="${tx('th_delete_recording')}" title="${tx('th_delete')}">🗑️</button></div>
      <button class="send-btn" id="mic" aria-label="${tx('th_record')}" title="${tx('th_voice')}" ${canReply ? '' : 'disabled'}>
        <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path fill="currentColor" d="M12 15a3.5 3.5 0 0 0 3.5-3.5v-6a3.5 3.5 0 1 0-7 0v6A3.5 3.5 0 0 0 12 15zm6-3.5h-1.7a4.3 4.3 0 0 1-8.6 0H6a6 6 0 0 0 5.1 5.9V20h1.8v-2.6a6 6 0 0 0 5.1-5.9z"/></svg></button>
      <button class="send-btn" id="send" hidden aria-label="${tx('th_send')}" title="${tx('th_send_tip')}" ${canReply ? '' : 'disabled'}>
        <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path fill="currentColor" d="M3.4 20.4 21 12 3.4 3.6 3.4 10l12.6 2-12.6 2z"/></svg></button></div>
      <span class="small muted">${tx('th_reply_from', { account: esc(th.account || '—') })}</span></div>`
  const msgs = $('#msgs')
  // Pictures and videos get their height while they load and push the end down: stay at the end while that
  // happens, unless you scrolled up yourself. Only your own scrolling changes chatAtEnd, not ours.
  let pinnedTop = -1
  const toEnd = () => { msgs.scrollTop = msgs.scrollHeight; pinnedTop = msgs.scrollTop }
  chatAtEnd = true
  toEnd()
  msgs.addEventListener('scroll', () => {
    if (msgs.scrollTop !== pinnedTop) chatAtEnd = msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 40
  }, { passive: true })
  const keepEnd = new ResizeObserver(() => { if (chatAtEnd) toEnd() })
  $$('img, video', msgs).forEach((el) => keepEnd.observe(el))
  // typing / online / last seen under the name, checked every 3 seconds while this chat is open
  clearInterval(presenceTimer)
  const showPresence = async () => {
    const line = $('#presence-line')
    if (!line) return clearInterval(presenceTimer)
    const p = await api('GET', `/api/presence/${encodeURIComponent(phone)}`).catch(() => null)
    if (!p) return
    const green = p.state === 'typing' || p.state === 'recording'
    line.classList.toggle('live', green)
    line.innerHTML = p.state === 'typing' ? tx('pres_typing') : p.state === 'recording' ? tx('pres_recording')
      : p.state === 'online' ? tx('pres_online')
        : p.state === 'offline' && p.last_seen ? tx('pres_last_seen', { time: esc(when(new Date(p.last_seen * 1000).toISOString())) })
          : defaultLine
  }
  showPresence()
  presenceTimer = setInterval(showPresence, 3000)
  const input = $('#reply')
  let file = null
  let recorder = null
  let replyTo = null // the message the next send answers: { wa_id, from_me, text }
  let stickerMode = false // the chosen picture is sent as a sticker
  // Like WhatsApp: empty box shows the mic; typing (or a chosen file) shows the send arrow.
  const swap = () => {
    const showSend = Boolean(input.value.trim() || file || recorder)
    $('#send').hidden = !showSend
    $('#mic').hidden = showSend
  }
  const grow = () => {
    input.style.height = 'auto'
    input.style.height = `${Math.min(input.scrollHeight, 140)}px`
    if (input.value) drafts.set(phone, input.value); else drafts.delete(phone)
    swap()
  }
  input.addEventListener('input', grow)
  if (drafts.has(phone)) { input.value = drafts.get(phone); grow() }
  // Instant: the message shows right away as "sending…", goes out in the background,
  // and turns into a normal message (or "not sent") when the server answers.
  // + menu, emoji panel, chosen file
  const preview = $('#attach-preview')
  const togglePanel = (id) => ['#emoji-panel', '#attach-menu'].forEach((p) => { const el = $(p); el.hidden = p === id ? !el.hidden : true })
  $('#attach-btn').addEventListener('click', () => togglePanel('#attach-menu'))
  $('#emoji-btn').addEventListener('click', () => togglePanel('#emoji-panel'))
  $$('#attach-menu [data-pick]').forEach((b) => b.addEventListener('click', () => {
    const picker = $('#attach-file')
    stickerMode = Boolean(b.dataset.sticker)
    picker.accept = b.dataset.pick
    picker.value = ''
    picker.click()
    togglePanel(null)
  }))
  $('#attach-file').addEventListener('change', (e) => {
    file = e.target.files[0] || null
    if (!file) return
    if (file.size > 16 * 1024 * 1024) { toast(t('th_file_too_big'), true); file = null; return }
    const url = URL.createObjectURL(file)
    preview.hidden = false
    preview.innerHTML = `${file.type.startsWith('image/') ? `<img src="${url}" alt="">` : file.type.startsWith('video/') ? '<span class="doc-icon">🎬</span>' : '<span class="doc-icon">📄</span>'}
      <span class="grow small">${esc(file.name)}<br><span class="muted">${stickerMode ? '' : tx('th_caption_hint')}</span>
        ${!stickerMode && (file.type.startsWith('image/') || file.type.startsWith('video/')) ? `<label class="check small"><input type="checkbox" id="view-once"> ${tx('att_view_once')}</label>` : ''}</span>
      <button type="button" class="btn ghost small" id="attach-x" aria-label="${tx('th_remove_file')}">✕</button>`
    $('#attach-x').addEventListener('click', () => { file = null; stickerMode = false; preview.hidden = true; preview.innerHTML = ''; swap() })
    input.focus()
    swap()
  })
  $$('[data-emoji]').forEach((b) => b.addEventListener('click', () => {
    const at = input.selectionStart ?? input.value.length
    input.value = input.value.slice(0, at) + b.dataset.emoji + input.value.slice(input.selectionEnd ?? at)
    input.focus()
    input.selectionStart = input.selectionEnd = at + b.dataset.emoji.length
    grow()
  }))
  // Voice message: tap the mic to record, tap send to send it, 🗑️ to throw it away.
  let chunks = []
  let recTimer = null
  const stopRecording = (keep) => new Promise((resolve) => {
    if (!recorder) return resolve(null)
    const rec = recorder
    rec.onstop = () => {
      rec.stream.getTracks().forEach((t) => t.stop())
      const type = rec.mimeType || 'audio/webm'
      resolve(keep && chunks.length ? new File(chunks, `voice.${type.includes('mp4') ? 'm4a' : type.includes('ogg') ? 'ogg' : 'webm'}`, { type }) : null)
    }
    rec.stop()
    recorder = null
    clearInterval(recTimer)
    $('#rec-bar').hidden = true
    input.hidden = false
    $('#attach-btn').hidden = false
    $('#emoji-btn').hidden = false
    swap()
  })
  $('#mic').addEventListener('click', async () => {
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      return toast(t('th_voice_https'), true)
    }
    let stream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch {
      return toast(t('th_allow_mic'), true)
    }
    chunks = []
    recorder = new MediaRecorder(stream) // recorder.stream is the microphone, stopped afterwards
    recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data) }
    recorder.start(250)
    const started = Date.now()
    $('#rec-time').textContent = '0:00'
    recTimer = setInterval(() => {
      const sec = Math.floor((Date.now() - started) / 1000)
      $('#rec-time').textContent = `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`
      if (sec >= 600) send() // 10 minutes at most
    }, 250)
    input.hidden = true
    $('#attach-btn').hidden = true
    $('#emoji-btn').hidden = true
    $('#rec-bar').hidden = false
    togglePanel(null)
    swap()
  })
  $('#rec-cancel').addEventListener('click', () => stopRecording(false))
  const send = async () => {
    let voice = null
    if (recorder) {
      voice = await stopRecording(true)
      if (!voice) return
      file = voice
    }
    const text = voice ? '' : input.value
    if (!text.trim() && !file) return
    input.value = ''
    grow()
    togglePanel(null)
    const sendingFile = file
    const asSticker = stickerMode
    const viewOnce = Boolean($('#view-once')?.checked)
    stickerMode = false
    file = null
    preview.hidden = true
    preview.innerHTML = ''
    swap()
    const bubble = document.createElement('div')
    bubble.className = 'bubble out'
    const localMedia = sendingFile ? mediaHtml(null, null, sendingFile) : ''
    const answering = replyTo
    replyTo = null
    showReplyBar()
    bubble.innerHTML = `${answering ? `<div class="quote">${esc(answering.text)}</div>` : ''}${localMedia}${text.trim() ? `<div class="text">${waFormat(text)}</div>` : ''}<div class="meta">${esc(clock(new Date().toISOString()))}${ticksHtml('pending')}</div>`
    msgs.append(bubble)
    msgs.scrollTop = msgs.scrollHeight
    input.focus()
    inflight += 1
    let request
    if (sendingFile) {
      const form = new FormData()
      form.append('file', sendingFile)
      form.append('caption', text)
      if (voice) form.append('voice', '1')
      if (asSticker) form.append('sticker', '1')
      if (viewOnce) form.append('view_once', '1')
      if (answering) { form.append('quote_wa_id', answering.wa_id); form.append('quote_from_me', answering.from_me ? '1' : '0'); form.append('quote_text', answering.text) }
      request = api('POST', `/api/inbox/${encodeURIComponent(phone)}/media`, form, true)
    } else {
      request = api('POST', `/api/inbox/${encodeURIComponent(phone)}/reply`, { text, quote: answering || undefined })
    }
    request
      .finally(() => { inflight -= 1 })
      .then(() => {
        $('.ticks', bubble).outerHTML = ticksHtml('server_ack')
        // the real message replaces this temporary bubble, so its menu (reply, delete ...) is there at once
        setTimeout(() => { if (inboxPhone === phone && location.hash.startsWith('#/inbox/')) renderInbox(phone) }, 400)
      })
      .catch((err) => {
        $('.meta', bubble).innerHTML = `<span style="color:var(--danger)">${tx('th_not_sent')}</span>${ticksHtml('error')}`
        toast(err.message, true)
        if (!input.value) { input.value = text; grow() } // give the text back to retry
      })
  }
  $('#send').addEventListener('click', send)

  // ---- extras: location, contact, poll, call links, quick replies ----
  const quoteNow = () => (replyTo ? { wa_id: replyTo.wa_id, from_me: replyTo.from_me, text: replyTo.text } : undefined)
  const sendExtra = async (button, path, payload, close) => {
    const body = { ...payload, quote: quoteNow() }
    if (await act(button, () => api('POST', `/api/inbox/${encodeURIComponent(phone)}/${path}`, body))) {
      replyTo = null
      close?.()
      refreshChat()
      return true
    }
    return false
  }
  $$('#attach-menu [data-extra]').forEach((b) => b.addEventListener('click', async () => {
    togglePanel(null)
    const kind = b.dataset.extra
    if (kind === 'place') {
      modal(`<h2>${tx('loc_title')}</h2><div class="stack">
        <button type="button" class="btn small" id="loc-mine">${tx('loc_mine')}</button>
        <div class="form-grid"><label class="f">${tx('loc_lat')}<input type="text" id="loc-lat" inputmode="decimal" placeholder="23.8103"></label>
          <label class="f">${tx('loc_lng')}<input type="text" id="loc-lng" inputmode="decimal" placeholder="90.4125"></label></div>
        <label class="f">${tx('loc_name')}<input type="text" id="loc-name" maxlength="100"></label>
        <label class="f">${tx('loc_address')}<input type="text" id="loc-address" maxlength="200"></label></div>
        <div class="actions"><button class="btn" data-close>${tx('btn_cancel')}</button><button class="btn primary" id="loc-send">${tx('loc_send')}</button></div>`,
      (el, close) => {
        $('#loc-mine', el).addEventListener('click', () => {
          navigator.geolocation?.getCurrentPosition(
            (pos) => { $('#loc-lat', el).value = pos.coords.latitude.toFixed(6); $('#loc-lng', el).value = pos.coords.longitude.toFixed(6) },
            () => toast(t('loc_denied'), true))
          if (!navigator.geolocation) toast(t('loc_denied'), true)
        })
        $('#loc-send', el).addEventListener('click', (e) => sendExtra(e.target, 'location', {
          lat: $('#loc-lat', el).value.trim().replace(',', '.'), lng: $('#loc-lng', el).value.trim().replace(',', '.'),
          name: $('#loc-name', el).value, address: $('#loc-address', el).value,
        }, close))
      })
    } else if (kind === 'contact') {
      modal(`<h2>${tx('contact_title')}</h2><div class="stack">
        <label class="f">${tx('contact_name')}<input type="text" id="ct-name" maxlength="60"></label>
        <label class="f">${tx('contact_number')}<input type="tel" id="ct-number" placeholder="+8801712345678"></label></div>
        <div class="actions"><button class="btn" data-close>${tx('btn_cancel')}</button><button class="btn primary" id="ct-send">${tx('contact_send')}</button></div>`,
      (el, close) => $('#ct-send', el).addEventListener('click', (e) => sendExtra(e.target, 'contact', { name: $('#ct-name', el).value, number: $('#ct-number', el).value }, close)))
    } else if (kind === 'poll') {
      modal(`<h2>${tx('poll_title')}</h2><div class="stack">
        <label class="f">${tx('poll_question')}<input type="text" id="pl-q" maxlength="255"></label>
        <div id="pl-options" class="stack"></div>
        <button type="button" class="btn small" id="pl-add">${tx('poll_add')}</button>
        <label class="check"><input type="checkbox" id="pl-multi"> ${tx('poll_multiple')}</label></div>
        <div class="actions"><button class="btn" data-close>${tx('btn_cancel')}</button><button class="btn primary" id="pl-send">${tx('poll_send')}</button></div>`,
      (el, close) => {
        const box = $('#pl-options', el)
        const addOption = () => {
          if (box.children.length >= 12) return
          box.insertAdjacentHTML('beforeend', `<input type="text" maxlength="100" placeholder="${esc(t('poll_option', { n: box.children.length + 1 }))}">`)
        }
        addOption(); addOption()
        $('#pl-add', el).addEventListener('click', addOption)
        $('#pl-send', el).addEventListener('click', (e) => sendExtra(e.target, 'poll', {
          question: $('#pl-q', el).value, options: $$('input', box).map((i) => i.value), multiple: $('#pl-multi', el).checked,
        }, close))
      })
    }
  }))
  // "/" in the reply box lists your ready-made answers
  let quick = []
  api('GET', '/api/quick-replies').then((r) => { quick = r.items }).catch(() => {})
  const qrPop = $('#qr-pop')
  input.addEventListener('input', () => {
    const typed = /^\/([A-Za-z0-9_-]*)$/.exec(input.value)
    const list = typed ? quick.filter((i) => i.shortcut.toLowerCase().startsWith(typed[1].toLowerCase())).slice(0, 6) : []
    qrPop.hidden = !list.length
    qrPop.innerHTML = list.map((i) => `<button type="button" data-qr="${i.id}"><b>/${esc(i.shortcut)}</b><span>${esc(i.text)}</span></button>`).join('')
    $$('[data-qr]', qrPop).forEach((b) => b.addEventListener('click', () => {
      input.value = quick.find((i) => String(i.id) === b.dataset.qr).text
      qrPop.hidden = true
      grow()
      input.focus()
    }))
  })

  // ---- reply bar and the menu on every message ----
  const byId = new Map(th.messages.map((m) => [String(m.id), m]))
  const shownText = (m) => waPlain(m.text) || (m.media_type ? t(`media_${m.media_type}`) : '')
  function showReplyBar() {
    const bar = $('#reply-bar')
    if (!replyTo) { bar.hidden = true; bar.innerHTML = ''; return }
    bar.hidden = false
    bar.innerHTML = `<div class="reply-quote"><b>${esc(replyTo.from_me ? t('reply_to_you') : (th.name || th.phone))}</b><div>${esc(replyTo.text)}</div></div>
      <button type="button" class="btn ghost small" id="reply-x" aria-label="${esc(t('reply_cancel'))}">✕</button>`
    $('#reply-x').addEventListener('click', () => { replyTo = null; showReplyBar() })
    input.focus()
  }
  const refreshChat = () => renderInbox(phone) // redraws, keeps what you typed
  const menu = document.createElement('div')
  menu.className = 'msg-menu'
  menu.hidden = true
  box.append(menu)

  function openMenu(m, button) {
    const own = m.direction === 'out'
    const live = Boolean(m.wa_id) && canReply && !m.deleted
    const failed = own && m.status === 'error' && !m.wa_id && m.text && !m.media && canReply
    const young = Date.now() - new Date(m.at).getTime() <= 15 * 60 * 1000
    const items = [
      live && ['reply', 'menu_reply'],
      !m.deleted && m.text && ['copy', 'menu_copy'],
      !m.deleted && (m.text || m.media) && ['forward', 'menu_forward'],
      !m.deleted && ['star', m.starred ? 'menu_unstar' : 'menu_star'],
      live && own && !m.media && young && ['edit', 'menu_edit'],
      failed && ['resend', 'menu_resend'],
      ['delete', 'menu_delete'],
    ].filter(Boolean)
    menu.innerHTML = `${live ? `<div class="msg-react">${['👍', '❤️', '😂', '😮', '😢', '🙏'].map((e) => `<button type="button" data-react="${e}" class="${m.reaction_me === e ? 'on' : ''}">${e}</button>`).join('')}</div>` : ''}
      ${items.map(([act, key]) => `<button type="button" class="msg-item" data-act="${act}">${esc(t(key))}</button>`).join('')}`
    menu.hidden = false
    const r = button.getBoundingClientRect()
    const w = menu.offsetWidth, h = menu.offsetHeight
    menu.style.left = `${Math.max(8, Math.min(window.innerWidth - w - 8, r.right - w))}px`
    const below = r.bottom + h + 8 <= window.innerHeight
    menu.style.top = `${Math.max(8, Math.min(window.innerHeight - h - 8, below ? r.bottom + 4 : r.top - h - 4))}px`
    $$('[data-react]', menu).forEach((b) => b.addEventListener('click', async () => {
      menu.hidden = true
      if (await act(null, () => api('POST', `/api/messages/${m.id}/react`, { emoji: b.dataset.react }))) refreshChat()
    }))
    $$('[data-act]', menu).forEach((b) => b.addEventListener('click', () => { menu.hidden = true; messageAction(b.dataset.act, m) }))
  }

  async function messageAction(what, m) {
    if (what === 'reply') {
      replyTo = { wa_id: m.wa_id, from_me: m.direction === 'out', text: shownText(m).slice(0, 300) }
      showReplyBar()
    } else if (what === 'resend') {
      // A failed text: send it again, and drop the failed copy when it goes out.
      if (await act(null, () => api('POST', `/api/inbox/${encodeURIComponent(phone)}/reply`, { text: m.text }))) {
        await api('POST', `/api/messages/${m.id}/delete`, { everyone: false }).catch(() => {})
        refreshChat()
      }
    } else if (what === 'copy') {
      await navigator.clipboard?.writeText(m.text).then(() => toast(t('copied')), () => {})
    } else if (what === 'star') {
      if (await act(null, () => api('POST', `/api/messages/${m.id}/star`, { on: !m.starred }))) refreshChat()
    } else if (what === 'edit') {
      modal(`<h2>${tx('edit_title')}</h2><p class="muted">${tx('edit_text')}</p><textarea id="edit-text" rows="4" style="width:100%">${esc(m.text)}</textarea>
        <div class="actions"><button class="btn" data-close>${tx('btn_cancel')}</button><button class="btn primary" id="edit-save">${tx('btn_save')}</button></div>`,
      (el, close) => $('#edit-save', el).addEventListener('click', async (e) => {
        if (await act(e.target, () => api('POST', `/api/messages/${m.id}/edit`, { text: $('#edit-text', el).value }))) { close(); refreshChat() }
      }))
    } else if (what === 'delete') {
      startSelect(m)
    } else if (what === 'forward') {
      const { items } = await api('GET', '/api/inbox')
      modal(`<h2>${tx('fw_title')}</h2><input type="text" id="fw-q" placeholder="${tx('fw_search')}" autocomplete="off">
        <div class="fw-list">${items.length ? items.map((i) => `<label class="fw-row" data-key="${esc(`${i.name || ''} ${i.phone}`.toLowerCase())}"><input type="checkbox" value="${esc(i.phone)}">${avatarHtml(i.phone, i.name || i.phone, 34)}<span class="grow">${esc(i.name || i.phone)}<span class="small muted"> ${esc(i.phone)}</span></span></label>`).join('') : `<p class="muted">${tx('fw_none')}</p>`}</div>
        <div class="actions"><button class="btn" data-close>${tx('btn_cancel')}</button><button class="btn primary" id="fw-go">${tx('fw_send')}</button></div>`,
      (el, close) => {
        $('#fw-q', el).addEventListener('input', (e) => {
          const q = e.target.value.trim().toLowerCase()
          $$('.fw-row', el).forEach((row) => { row.hidden = Boolean(q) && !row.dataset.key.includes(q) })
        })
        $('#fw-go', el).addEventListener('click', async (e) => {
          const phones = $$('.fw-list input:checked', el).map((c) => c.value)
          const res = await act(e.target, () => api('POST', '/api/forward', { message_id: m.id, phones }))
          if (!res) return
          close()
          toast(res.failed.length ? t('fw_failed', { n: res.failed.length, errors: res.failed.map((f) => f.error).join('; ') }) : t('fw_done', { n: res.sent }), res.failed.length > 0)
        })
      })
    }
  }
  // ---- select messages, like WhatsApp: Delete in a message's menu ticks it; tick more, then delete them together ----
  const picked = new Set()
  const selectBar = document.createElement('div')
  selectBar.className = 'select-bar'
  selectBar.hidden = true
  $('.compose', box).before(selectBar)
  function showPicked() {
    $$('.bubble[data-id]', msgs).forEach((b) => b.classList.toggle('picked', picked.has(b.dataset.id)))
    selectBar.innerHTML = `<button type="button" class="icon-btn" id="sel-x" aria-label="${tx('sel_cancel')}" title="${tx('sel_cancel')}">✕</button>
      <b class="grow">${tx('sel_count', { n: picked.size })}</b>
      <button type="button" class="btn danger solid small" id="sel-del">${tx('btn_delete')}</button>`
    $('#sel-x', selectBar).addEventListener('click', stopSelect)
    $('#sel-del', selectBar).addEventListener('click', deletePicked)
  }
  function startSelect(m) {
    picked.clear()
    picked.add(String(m.id))
    msgs.classList.add('selecting')
    box.classList.add('selecting')
    selectBar.hidden = false
    showPicked()
  }
  function stopSelect() {
    picked.clear()
    msgs.classList.remove('selecting')
    box.classList.remove('selecting')
    selectBar.hidden = true
    $$('.bubble.picked', msgs).forEach((b) => b.classList.remove('picked'))
  }
  function deletePicked() {
    const list = [...picked].map((id) => byId.get(id)).filter(Boolean)
    if (!list.length) return
    const recent = (m) => Date.now() - new Date(m.at).getTime() <= 60 * 3600 * 1000 // WhatsApp allows it for about 2 days
    const mine = list.every((m) => m.direction === 'out' && m.wa_id && !m.deleted) // "for everyone" only for your own messages
    const own = mine && canReply && list.every(recent)
    modal(`<h2>${list.length === 1 ? tx('del_title') : tx('del_title_many', { n: list.length })}</h2><p class="muted">${tx('del_text')}</p>
      ${mine && !own ? `<p class="small muted">${tx(list.every(recent) ? 'del_everyone_offline' : 'del_everyone_too_old')}</p>` : ''}
      <div class="actions"><button class="btn" data-close>${tx('btn_cancel')}</button><button class="btn" id="del-me">${tx('del_me')}</button>
      ${own ? `<button class="btn danger solid" id="del-all">${tx('del_everyone')}</button>` : ''}</div>`,
    (el, close) => {
      const go = (everyone) => async (e) => {
        $$('.actions .btn', el).forEach((b) => { b.disabled = true })
        let failed = 0
        let error = ''
        for (const m of list) { // one by one, like WhatsApp: each one is its own request to the phone
          try { await api('POST', `/api/messages/${m.id}/delete`, { everyone }) } catch (err) { failed += 1; error = err.message }
        }
        close()
        stopSelect()
        if (failed) toast(t('del_some_failed', { n: failed, error }), true)
        refreshChat()
      }
      $('#del-me', el).addEventListener('click', go(false))
      $('#del-all', el)?.addEventListener('click', go(true))
    })
  }
  msgs.addEventListener('click', (e) => {
    if (msgs.classList.contains('selecting')) { // tap a message to tick / untick it (no link, photo or menu opens)
      const b = e.target.closest('.bubble[data-id]')
      if (!b || !b.dataset.id || !byId.has(b.dataset.id)) return
      e.preventDefault()
      e.stopPropagation()
      if (picked.has(b.dataset.id)) picked.delete(b.dataset.id); else picked.add(b.dataset.id)
      if (picked.size) showPicked(); else stopSelect()
      return
    }
    const num = e.target.closest('.wa-num')
    if (num) { e.preventDefault(); numberModal(num.dataset.num, phone); return }
    const button = e.target.closest('[data-menu]')
    if (button) { e.stopPropagation(); const m = byId.get(button.dataset.menu); if (m) openMenu(m, button) }
  })

  // ---- search in this chat ----
  const search = $('#chat-search')
  let hits = []
  let at = 0
  const markHits = () => {
    const q = $('#cs-input').value.trim().toLowerCase()
    $$('.bubble', msgs).forEach((b) => b.classList.remove('hit', 'current'))
    hits = q ? $$('.bubble', msgs).filter((b) => (b.querySelector('.text')?.textContent || '').toLowerCase().includes(q)) : []
    msgs.classList.toggle('searching', Boolean(q))
    hits.forEach((b) => b.classList.add('hit'))
    at = Math.max(0, hits.length - 1) // start at the newest match
    showHit()
  }
  const showHit = () => {
    $$('.bubble.current', msgs).forEach((b) => b.classList.remove('current'))
    $('#cs-count').textContent = !$('#cs-input').value.trim() ? '' : hits.length ? t('search_count', { n: at + 1, total: hits.length }) : t('search_none')
    if (hits[at]) { hits[at].classList.add('current'); hits[at].scrollIntoView({ block: 'center' }) }
  }
  const step = (d) => { if (hits.length) { at = (at + d + hits.length) % hits.length; showHit() } }
  const closeSearch = () => { search.hidden = true; $('#cs-input').value = ''; markHits() }
  $('#chat-search-btn').addEventListener('click', () => { search.hidden = !search.hidden; if (search.hidden) closeSearch(); else $('#cs-input').focus() })
  $('#cs-input').addEventListener('input', markHits)
  $('#cs-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); step(e.shiftKey ? 1 : -1) } if (e.key === 'Escape') closeSearch() })
  $('#cs-next').addEventListener('click', () => step(-1))
  $('#cs-prev').addEventListener('click', () => step(1))
  $('#cs-close').addEventListener('click', closeSearch)
  $('#chat-menu-btn').addEventListener('click', (e) => {
    e.stopPropagation()
    popMenu(e.currentTarget, chatEntries(th, true), (action) => runChatAction(phone, action, {
      name: th.name || th.phone, th, labels: th.labels,
      openSearch: () => { search.hidden = false; $('#cs-input').focus() },
    }))
  })
  // "Add to list": tick or untick the lists of this chat right here
  const openInfo = () => infoModal(phone)
  $('#head-info').addEventListener('click', openInfo)
  $('#head-info-text').addEventListener('click', openInfo)
  $('#head-info-text').addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openInfo() } })
  $('#add-list-btn').addEventListener('click', async (e) => {
    e.stopPropagation()
    $$('.pop-menu').forEach((m) => m.remove())
    const { labels } = await api('GET', '/api/labels')
    const on = new Set((th.labels || []).map((l) => l.id))
    const menu = document.createElement('div')
    menu.className = 'msg-menu pop-menu'
    menu.innerHTML = `${labels.length ? labels.map((l) => `<label class="list-row"><input type="checkbox" value="${l.id}" ${on.has(l.id) ? 'checked' : ''}><span class="dot-color" style="background:${esc(l.color)}"></span><span class="grow">${esc(l.name)}</span></label>`).join('') : `<div class="menu-info small">${tx('lists_none')}</div>`}
      <button type="button" class="msg-item" id="pm-new">${tx('flt_new_list')}</button>`
    document.body.append(menu)
    const r = e.currentTarget.getBoundingClientRect()
    menu.style.left = `${Math.max(8, Math.min(window.innerWidth - menu.offsetWidth - 8, r.right - menu.offsetWidth))}px`
    menu.style.top = `${r.bottom + 4}px`
    $$('input', menu).forEach((box) => box.addEventListener('change', async () => {
      const ids = $$('input:checked', menu).map((c) => Number(c.value))
      if (await act(null, () => api('POST', `/api/inbox/${encodeURIComponent(phone)}/labels`, { label_ids: ids }))) {
        th.labels = labels.filter((l) => ids.includes(l.id))
        refreshChat()
      }
    }))
    $('#pm-new', menu).addEventListener('click', () => { menu.remove(); labelsModal(phone, [...on]) })
  })
  $('#unblock-btn')?.addEventListener('click', () => runChatAction(phone, 'unblock', { name: th.name || th.phone }))
  // Like WhatsApp: Enter sends, Shift+Enter adds a new line (ignored while typing with an input method).
  $('#reply').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault()
      if (!$('#qr-pop').hidden) $('#qr-pop button')?.click() // a shortcut is being typed: Enter picks the first match
      else send()
    }
  })
  refreshFoot()
}

// ---------- calls ----------
const CALL_ICON = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6.6 3.5 9 3l1.6 4-1.7 1.4a11 11 0 0 0 5.7 5.7l1.4-1.7 4 1.6-.5 2.4a2.5 2.5 0 0 1-2.5 2A15.5 15.5 0 0 1 4.6 6 2.5 2.5 0 0 1 6.6 3.5z"/></svg>'
const VIDEO_ICON = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="6" width="12" height="12" rx="2.5"/><path d="m15 10.5 6-3.5v10l-6-3.5z"/></svg>'
async function renderCalls() {
  const { items } = await api('GET', '/api/calls')
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('calls_title')}</h1></div>
    <div class="card list-card">${items.length ? items.map((c) => `<div class="call-row">${avatarHtml(c.phone, c.name || c.phone, 44)}
      <div class="grow"><b>${esc(c.name || c.phone)}</b>
        <div class="small ${c.status === 'missed' ? 'bad-text' : 'muted'}">${c.video ? VIDEO_ICON : CALL_ICON} ${esc(t(c.video ? 'calls_video' : 'calls_voice'))} · ${esc(t(`call_status_${c.status || 'incoming'}`))} · ${esc(c.account || '')}</div></div>
      <span class="small muted">${esc(when(c.at))}</span>
      <a class="btn small" href="#/inbox/${encodeURIComponent(c.phone)}">${th('calls_open_chat')}</a>
      <a class="btn small" target="_blank" rel="noopener" href="https://wa.me/${esc(String(c.phone).replace(/\D/g, ''))}">${th('calls_call_back')}</a></div>`).join('') : `<p class="muted">${th('calls_none')}</p>`}</div>`
  every(10000, renderCalls)
}

// ---------- media: every photo, video, voice note and document ----------
async function renderMedia() {
  const kind = sessionStorage.getItem('media-kind') || 'all'
  const { items } = await api('GET', `/api/media-library?kind=${encodeURIComponent(kind)}`)
  const tabs = ['all', 'photos', 'videos', 'audio', 'documents']
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('media_title')}</h1></div>
    <div class="filter-chips" style="margin-bottom:12px">${tabs.map((k) => `<button type="button" class="filter-chip${kind === k ? ' on' : ''}" data-kind="${k}">${esc(t(`mtab_${k}`))}</button>`).join('')}</div>
    ${items.length ? `<div class="media-grid">${items.map((m) => {
    const src = `/api/media/${encodeURIComponent(m.media)}`
    const shown = m.media_type === 'image' || m.media_type === 'sticker' ? `<a class="lb" href="${src}"><img src="${src}" alt="" loading="lazy"></a>`
      : m.media_type === 'video' ? `<video src="${src}" controls preload="metadata"></video>`
        : m.media_type === 'voice' || m.media_type === 'audio' ? `<audio src="${src}" controls preload="none"></audio>`
          : docHtml(m.media, m.media_size)
    return `<div class="media-card"><div class="media-view">${shown}</div>
        <div class="small muted">${esc(m.name || m.phone)} · ${esc(when(m.at))}</div>
        <a class="small" href="#/inbox/${encodeURIComponent(m.phone)}">${th('media_open_chat')}</a></div>`
  }).join('')}</div>` : `<div class="card empty"><p class="muted">${th('media_none')}</p></div>`}`
  $$('[data-kind]').forEach((b) => b.addEventListener('click', () => { sessionStorage.setItem('media-kind', b.dataset.kind); renderMedia() }))
  every(15000, renderMedia)
}

// ---------- business tools: lists and quick replies ----------
async function renderTools() {
  const { labels } = await api('GET', '/api/labels')
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('tools_title')}</h1></div>
    <div class="card"><h2>${th('tools_lists')}</h2><p class="small muted">${th('tools_lists_text')}</p>
      ${labels.length ? labels.map((l) => `<div class="list-row"><span class="dot-color" style="background:${esc(l.color)}"></span><span class="grow">${esc(l.name)}</span>
        <span class="small muted">${th('tools_list_chats', { n: l.chats })}</span>
        <button type="button" class="btn small ghost" data-del-label="${l.id}" data-name="${esc(l.name)}">${th('btn_delete')}</button></div>`).join('') : `<p class="small muted">${th('tools_lists_none')}</p>`}
      <div class="row" style="gap:8px;margin-top:10px"><input type="text" id="tl-name" placeholder="${th('tools_list_name')}" maxlength="30" style="max-width:260px"><input type="color" id="tl-color" value="#d69a1e"><button type="button" class="btn primary small" id="tl-add">${th('tools_list_add')}</button></div></div>
    <div class="card" id="qrep"></div>`
  $('#tl-add').addEventListener('click', async (e) => {
    if (await act(e.target, () => api('POST', '/api/labels', { name: $('#tl-name').value, color: $('#tl-color').value }))) renderTools()
  })
  $$('[data-del-label]').forEach((b) => b.addEventListener('click', async () => {
    if (!(await confirmBox(t('lists_delete_title', { name: b.dataset.name }), th('lists_delete_text'), t('btn_delete'), true))) return
    if (await act(b, () => api('DELETE', `/api/labels/${b.dataset.delLabel}`))) renderTools()
  }))
  renderQuickReplies($('#qrep'))
}

// ---------- settings ----------
// The pace and brake rules, each one a sentence with its numbers inside it: {name} becomes an input for that setting.
const SAFETY_RULES = [
  ['set_pace', [['rule_wait', 'rule_wait_hint'], ['rule_break', ''], ['rule_share', 'rule_share_hint'], ['rule_shift', 'rule_shift_hint'], ['rule_quiet', ''], ['rule_checker', '']]],
  ['set_brakes', [['brake_replies', ''], ['brake_stuck', ''], ['brake_stop', ''], ['brake_disconnect', ''], ['brake_fail', ''], ['brake_global', '']]],
]
const ruleHtml = (key, hintKey, risk) => `<div class="rule"><p>${esc(t(key)).replace(/\{(\w+)\}/g, (_, k) => `<input type="number" step="any" data-risk="${k}" value="${esc(risk[k])}" aria-label="${esc(k.replace(/_/g, ' '))}">`)}</p>${hintKey ? `<span class="rule-hint">${th(hintKey)}</span>` : ''}</div>`

async function renderSettings() {
  const s = await api('GET', '/api/settings')
  const b = await api('GET', '/api/backups')
  const zones = ['America/New_York', 'America/Chicago', 'America/Denver', 'America/Los_Angeles', 'America/Toronto',
    'America/Vancouver', 'Europe/London', 'Australia/Sydney', 'Australia/Melbourne', 'Australia/Brisbane', 'Australia/Perth', 'UTC']
  view.innerHTML = `
    <div class="settings">
    <div class="page-head"><h1 class="grow">${th('set_title')}</h1></div>
    <details class="adv"><summary>${th('set_safety')}</summary>
    <div class="card"><h2>${th('set_hours')}</h2>
      <p class="small muted">${th('set_hours_text')}</p>
      <div class="tw"><table class="hours"><thead><tr><th>${th('set_col_country')}</th><th>${th('set_col_start')}</th><th>${th('set_col_end')}</th><th>${th('set_col_zone')}</th></tr></thead><tbody>
      ${COUNTRIES.map((k) => { const w = s.windows[k] || { start: '', end: '', tz: '' }; return `<tr><td data-label="${esc(t('set_col_country'))}"><b>${k}</b></td>
        <td data-label="${esc(t('set_col_start'))}"><input type="text" data-w="${k}:start" value="${esc(w.start)}" placeholder="13:00"></td>
        <td data-label="${esc(t('set_col_end'))}"><input type="text" data-w="${k}:end" value="${esc(w.end)}" placeholder="16:00"></td>
        <td data-label="${esc(t('set_col_zone'))}"><select data-w="${k}:tz">${[...new Set([w.tz, ...zones])].filter(Boolean).map((z) => `<option ${z === w.tz ? 'selected' : ''}>${esc(z)}</option>`).join('')}</select></td></tr>` }).join('')}
      </tbody></table></div>
      <h3>${th('set_days')}</h3>
      <div class="row">${DAYS.map((d, i) => `<label class="check"><input type="checkbox" data-day="${i}" ${s.send_days.includes(i) ? 'checked' : ''}> ${d}</label>`).join('')}</div>
      <div class="row"><button class="btn primary" id="save-win">${th('set_save_hours')}</button></div></div>

    <div class="card"><h2>${th('set_plan')}</h2>
      <p class="small muted">${th('set_plan_text')}</p>
      <h3>${th('set_options')}</h3>
      <div class="check-list">
        <label class="check"><input type="checkbox" id="rest_day" ${s.risk.rest_day ? 'checked' : ''}> ${th('set_rest_day')}</label>
        <label class="check"><input type="checkbox" id="read_receipts" ${s.risk.send_read_receipts ? 'checked' : ''}> ${th('set_read_receipts')}</label>
        <label class="check"><input type="checkbox" id="require_proxy" ${s.risk.require_proxy ? 'checked' : ''}> ${th('set_require_proxy')}</label></div>
      ${SAFETY_RULES.map(([title, rules]) => `<h3>${th(title)}</h3>${rules.map(([k, h]) => ruleHtml(k, h, s.risk)).join('')}`).join('')}
      <div class="row"><button class="btn primary" id="save-risk">${th('set_save_plan')}</button></div></div>

    <div class="card"><h2>${th('set_words')}</h2>
      <div class="form-grid">
        <label class="f">${th('set_stop_words')}<span class="hint">${th('set_stop_words_hint')}</span><textarea rows="7" id="w-opt">${esc(s.opt_out_words.join('\n'))}</textarea></label>
        <label class="f">${th('set_stop_phrases')}<span class="hint">${th('set_stop_phrases_hint')}</span><textarea rows="7" id="w-phr">${esc(s.opt_out_phrases.join('\n'))}</textarea></label>
        <label class="f">${th('set_complaints')}<span class="hint">${th('set_complaints_hint')}</span><textarea rows="7" id="w-neg">${esc(s.negative_words.join('\n'))}</textarea></label></div>
      <div class="row"><button class="btn primary" id="save-words">${th('set_save_words')}</button></div></div>

    </details>
    <div class="grid g2" id="alerts-backups">
      <div class="card"><h2>${th('set_alerts')}</h2>
        <p class="small muted">${th('set_alerts_text')}</p>
        <div class="stack">
          <label class="f">${th('set_tg_token')}<span class="hint">${s.alerts.telegram_token_set ? th('set_tg_token_saved') : th('set_tg_token_hint')}</span><input type="password" id="tg-token" autocomplete="off"></label>
          <label class="f">${th('set_tg_chat')}<input type="text" id="tg-chat" value="${esc(s.alerts.telegram_chat)}"></label>
          <label class="f">${th('set_ntfy')}<span class="hint">${th('set_ntfy_hint')}</span><input type="url" id="push" value="${esc(s.alerts.push_url)}"></label>
          <label class="check"><input type="checkbox" id="msg-alerts" ${s.alerts.messages ? 'checked' : ''}> ${th('set_msg_alerts')}</label></div>
        <div class="row"><button class="btn primary" id="save-alerts">${th('btn_save')}</button><button class="btn" id="test-alerts">${th('set_send_test')}</button></div></div>
      <div class="card"><h2>${th('set_backups')}</h2>
        <p class="small muted">${th('set_backups_text', { last: b.last ? when(b.last) : th('set_never') })}</p>
        ${b.items.slice(0, 6).map((i) => `<div class="small row"><span class="mono grow">${esc(i.name)}</span><span class="muted">${i.size_kb} KB</span></div>`).join('') || `<p class="small muted">${th('set_no_backups')}</p>`}
        <div class="row"><button class="btn" id="backup">${th('set_backup_now')}</button></div></div>
    </div>
    <div class="card" id="storage"><h2>${th('set_storage')}</h2>
      <p class="small muted">${th('set_storage_text')}</p>
      ${s.storage.connected ? `<p class="small"><span class="pill ok">${th('set_storage_on')}</span> ${th('set_storage_where', { bucket: esc(s.storage.bucket), host: esc(s.storage.host), key: esc(s.storage.key_hint) })}<br>
        ${th('set_storage_count', { done: s.storage.uploaded, waiting: s.storage.waiting })}</p>
        ${s.storage.last_error ? `<p class="small" style="color:var(--danger)">${th('set_storage_error', { error: esc(s.storage.last_error) })}</p>` : ''}` : ''}
      <label class="f">${th('set_storage_conn')}<span class="hint">${s.storage.connected ? th('set_storage_conn_saved') : th('set_storage_conn_hint')}</span>
        <input type="password" id="st-conn" autocomplete="off" placeholder="s3://KEY_ID:SECRET@s3.us-west-004.backblazeb2.com/my-bucket"></label>
      <label class="check small" style="margin:10px 0"><input type="checkbox" id="st-migrate" ${s.storage.migrate ? 'checked' : ''}> ${th('set_storage_migrate')}</label>
      <div class="row"><button class="btn primary" id="st-save">${th('set_storage_save')}</button>
        ${s.storage.connected ? `<button class="btn" id="st-clean">${th('set_storage_clean')}</button><button class="btn danger" id="st-off">${th('set_storage_off')}</button>` : ''}</div></div>
    <div class="card" id="team"><h2>${th('team_title')}</h2><p class="small muted">${th('set_loading')}</p></div>
    <div class="card"><h2>${th('set_mode')}</h2><p class="small muted">${th('set_mode_now')} <b>${s.dry_run ? th('set_mode_test') : th('set_mode_live')}</b>${s.enabled ? '' : ` · <b>${th('set_mode_disabled')}</b>`}.
      ${th('set_mode_change')}</p></div>
    </div>`

  $('#save-win').addEventListener('click', (e) => {
    const windows = {}
    $$('[data-w]').forEach((i) => { const [k, f] = i.dataset.w.split(':'); (windows[k] ||= {})[f] = i.value.trim() })
    const send_days = $$('[data-day]').filter((i) => i.checked).map((i) => Number(i.dataset.day))
    act(e.target, () => api('POST', '/api/settings', { windows, send_days }), t('set_hours_saved'))
  })
  $('#save-risk').addEventListener('click', (e) => {
    const risk = { rest_day: $('#rest_day').checked, send_read_receipts: $('#read_receipts').checked, require_proxy: $('#require_proxy').checked }
    $$('[data-risk]').forEach((i) => { risk[i.dataset.risk] = Number(i.value) })
    act(e.target, () => api('POST', '/api/settings', { risk }), t('set_saved'))
  })
  const lines = (id) => $(id).value.split('\n').map((x) => x.trim()).filter(Boolean)
  $('#save-words').addEventListener('click', (e) => act(e.target, () => api('POST', '/api/settings', {
    opt_out_words: lines('#w-opt'), opt_out_phrases: lines('#w-phr'), negative_words: lines('#w-neg'),
  }), t('set_words_saved')))
  $('#save-alerts').addEventListener('click', (e) => act(e.target, () => api('POST', '/api/settings/alerts', {
    telegram_token: $('#tg-token').value, telegram_chat: $('#tg-chat').value, push_url: $('#push').value,
    messages: $('#msg-alerts').checked,
  }), t('set_alerts_saved')))
  $('#test-alerts').addEventListener('click', (e) => act(e.target, () => api('POST', '/api/settings/alerts/test', {}), t('set_test_sent')))
  const storageDone = (res) => { if (res) { if (res.message) toast(res.message); renderSettings() } }
  $('#st-save').addEventListener('click', async (e) => storageDone(await act(e.target, () => api('POST', '/api/settings/storage', { connection: $('#st-conn').value, migrate: $('#st-migrate').checked }))))
  $('#st-clean')?.addEventListener('click', async (e) => {
    if (await confirmBox(t('set_storage_clean_title'), th('set_storage_clean_text'), t('set_storage_clean'))) storageDone(await act(e.target, () => api('POST', '/api/settings/storage/clean', {})))
  })
  $('#st-off')?.addEventListener('click', async (e) => {
    if (await confirmBox(t('set_storage_off_title'), th('set_storage_off_text'), t('set_storage_off'), true)) storageDone(await act(e.target, () => api('POST', '/api/settings/storage', { disconnect: true })))
  })
  $('#backup').addEventListener('click', async (e) => { if (await act(e.target, () => api('POST', '/api/backups', {}), t('set_backup_done'))) renderSettings() })
  renderTeam()
}

async function renderQuickReplies(box) {
  const { items } = await api('GET', '/api/quick-replies')
  box.innerHTML = `<h2>${th('qrep_title')}</h2><p class="small muted">${th('qrep_text')}</p>
    ${items.length ? `<div class="tw"><table><tbody>${items.map((i) => `<tr><td class="mono nowrap">/${esc(i.shortcut)}</td><td>${esc(i.text)}</td>
      <td class="nowrap"><button type="button" class="btn small ghost" data-qdel="${i.id}">${th('btn_delete')}</button></td></tr>`).join('')}</tbody></table></div>` : `<p class="small muted">${th('qrep_none')}</p>`}
    <div class="form-grid" style="margin-top:10px"><label class="f">${th('qrep_shortcut')}<input type="text" id="qr-short" maxlength="20" autocomplete="off"></label>
      <label class="f">${th('qrep_message')}<textarea id="qr-text" rows="2"></textarea></label></div>
    <div class="row" style="margin-top:10px"><button type="button" class="btn primary" id="qr-save">${th('qrep_save')}</button></div>`
  $('#qr-save', box).addEventListener('click', async (e) => {
    if (await act(e.target, () => api('POST', '/api/quick-replies', { shortcut: $('#qr-short', box).value, text: $('#qr-text', box).value }), t('qrep_saved'))) renderQuickReplies(box)
  })
  $$('[data-qdel]', box).forEach((b) => b.addEventListener('click', async () => {
    if (await act(b, () => api('DELETE', `/api/quick-replies/${b.dataset.qdel}`), t('qrep_deleted'))) renderQuickReplies(box)
  }))
}

async function renderTeam() {
  const box = $('#team')
  const team = await api('GET', '/api/users')
  box.innerHTML = `<h2>${th('team_title')}</h2>
    <p class="small muted">${th('team_text')}
      ${team.owner_password ? th('team_owner_set') : th('team_owner_none')}</p>
    ${team.users.length ? `<div class="tw"><table><thead><tr><th>${th('team_col_name')}</th><th>${th('team_col_role')}</th><th>${th('team_col_last')}</th><th></th></tr></thead><tbody>
      ${team.users.map((u) => `<tr><td><b>${esc(u.username)}</b>${u.id === team.me ? ` <span class="muted small">${th('team_you')}</span>` : ''}${u.disabled ? ` <span class="pill plain">${th('team_disabled')}</span>` : ''}</td>
        <td>${u.role === 'admin' ? th('team_admin') : th('team_inbox')}</td><td class="small muted">${when(u.last_login_at)}</td>
        <td class="nowrap"><button class="btn small ghost" data-u="${u.id}" data-do="pw">${th('team_new_password')}</button>
          <button class="btn small ghost" data-u="${u.id}" data-do="role" data-role="${u.role === 'admin' ? 'agent' : 'admin'}">${u.role === 'admin' ? th('team_make_inbox') : th('team_make_admin')}</button>
          <button class="btn small ghost" data-u="${u.id}" data-do="toggle" data-off="${u.disabled ? 0 : 1}">${u.disabled ? th('team_enable') : th('team_disable')}</button>
          <button class="btn small danger" data-u="${u.id}" data-do="del">${th('btn_delete')}</button></td></tr>`).join('')}</tbody></table></div>` : `<p class="small muted">${th('team_none')}</p>`}
    <div class="form-grid" style="margin-top:14px"><label class="f">${th('team_name')}<input type="email" id="u-name" maxlength="100" autocomplete="off" placeholder="name@company.com"></label>
      <label class="f">${th('team_password')}<span class="hint">${th('team_password_hint')}</span><input type="password" id="u-pw" autocomplete="new-password"></label>
      <label class="f">${th('team_role')}<select id="u-role"><option value="agent">${th('team_role_inbox')}</option><option value="admin">${th('team_role_admin')}</option></select></label></div>
    <div class="row"><button class="btn primary" id="u-add">${th('team_add')}</button></div>`
  $('#u-add', box).addEventListener('click', async (e) => {
    const res = await act(e.target, () => api('POST', '/api/users', { username: $('#u-name', box).value, password: $('#u-pw', box).value, role: $('#u-role', box).value }), t('team_added'))
    if (!res) return
    if (res.login_now) { toast(t('team_login_now')); setTimeout(() => { location.href = '/login' }, 1500); return }
    renderTeam()
  })
  $$('[data-u]', box).forEach((b) => b.addEventListener('click', async () => {
    const path = `/api/users/${b.dataset.u}`
    if (b.dataset.do === 'pw') {
      const pw = prompt(t('team_pw_prompt'))
      if (!pw) return
      await act(b, () => api('POST', path, { password: pw }), t('team_pw_changed'))
    }
    if (b.dataset.do === 'role') await act(b, () => api('POST', path, { role: b.dataset.role }), t('team_role_changed'))
    if (b.dataset.do === 'toggle') await act(b, () => api('POST', path, { disabled: b.dataset.off === '1' }), t('team_saved'))
    if (b.dataset.do === 'del') {
      if (!(await confirmBox(t('team_delete_title'), th('team_delete_text'), t('btn_delete'), true))) return
      await act(b, () => api('DELETE', path), t('team_deleted'))
    }
    renderTeam()
  }))
}
// ---------- phone menu: the button in the top bar opens a dropdown ----------
function initNavMenu() {
  const side = $('#side'), button = $('#nav-toggle'), backdrop = $('#nav-backdrop')
  const set = (open) => {
    side.classList.toggle('open', open)
    button.setAttribute('aria-expanded', String(open))
    backdrop.hidden = !open
  }
  button.addEventListener('click', () => set(!side.classList.contains('open')))
  backdrop.addEventListener('click', () => set(false))
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && side.classList.contains('open')) { set(false); button.focus() } })
  $$('#side-menu .nav a').forEach((a) => a.addEventListener('click', () => set(false)))
  window.addEventListener('hashchange', () => set(false))
  window.matchMedia('(min-width: 861px)').addEventListener('change', () => set(false))
}

// ---------- start ----------
applyTexts()
initNavMenu()
document.title = t('app_name')
refreshFoot().then(route)
