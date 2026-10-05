'use strict'

// ---------- helpers ----------
const $ = (sel, root = document) => root.querySelector(sel)
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)]
const view = $('#view')
const COUNTRIES = ['AU', 'UK', 'CA', 'US']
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
  setTimeout(() => el.remove(), bad ? 7000 : 3500)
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
  for (const [mark, tag] of WA_MARKS) {
    const re = new RegExp(`${WA_EDGE_BEFORE}${mark}(?!\\s)([^\\n]*?[^\\s])${mark}${WA_EDGE_AFTER}`, 'g')
    html = html.replace(re, `$1<${tag}>$2</${tag}>`)
  }
  return html.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code class="wa-mono">${blocks[Number(i)]}</code>`)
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
const pct = (a, b) => (b ? Math.min(100, Math.round((100 * a) / b)) : 0)

const CONN = {
  connected: ['ok', t('conn_connected')], new: ['plain', t('conn_new')], linking: ['info', t('conn_linking')],
  qr: ['info', t('conn_qr')], qr_expired: ['warn', t('conn_qr_expired')], connecting: ['warn', t('conn_connecting')],
  reconnecting: ['warn', t('conn_reconnecting')], stopped: ['plain', t('conn_stopped')], logged_out: ['bad', t('conn_logged_out')],
  banned: ['bad', t('conn_banned')], replaced: ['bad', t('conn_replaced')], bad_session: ['bad', t('conn_bad_session')],
}
const connPill = (s) => { const [c, t] = CONN[s] || ['plain', s]; return `<span class="pill ${c}">${esc(t)}</span>` }
function healthPill(a) {
  if (a.mode === 'retired') return `<span class="pill plain">${th('health_removed')}</span>`
  if (a.health === 'red') return `<span class="pill bad">${th('health_stopped')}</span>`
  if (a.mode === 'paused') return `<span class="pill plain">${th('health_paused')}</span>`
  if (a.health === 'yellow') return `<span class="pill warn">${th('health_slowed')}</span>`
  return `<span class="pill ok">${th('health_ok')}</span>`
}

// ---------- router ----------
let timer = null
let current = ''
const routes = {
  overview: renderOverview, accounts: renderAccounts, campaigns: renderCampaigns,
  inbox: renderInbox, activity: renderActivity, settings: renderSettings,
  calls: renderCalls, media: renderMedia, tools: renderTools,
}

let me = { role: 'admin', auth: false }
async function route() {
  clearInterval(timer)
  timer = null
  clearInterval(presenceTimer)
  const home = me.role === 'admin' ? 'overview' : 'inbox'
  const parts = (location.hash.replace(/^#\/?/, '') || home).split('/')
  let name = routes[parts[0]] ? parts[0] : home
  if (me.role !== 'admin' && name !== 'inbox') name = 'inbox' // team logins answer chats only
  current = location.hash
  $$('[data-nav]').forEach((a) => a.classList.toggle('on', a.dataset.nav === name))
  try {
    await routes[name](...(name === parts[0] ? parts.slice(1) : []).map(decodeURIComponent))
  } catch (err) {
    view.innerHTML = `<div class="card"><h2>${th('error_title')}</h2><p class="muted">${esc(err.message)}</p>
      <a class="btn" href="">${th('error_reload')}</a></div>`
  }
}
window.addEventListener('hashchange', route)

function every(ms, fn) {
  const hash = location.hash
  clearInterval(timer)
  timer = setInterval(() => {
    if (location.hash !== hash || document.querySelector('.modal-bg')) return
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
    $$('.rail-sep').forEach((x) => { x.hidden = o.role !== 'admin' })
    const badge = $('#unread-count')
    badge.hidden = !o.unread
    badge.textContent = o.unread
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
    <div class="menu-info small">${me.dry_run ? `<span class="pill warn" title="${esc(t('foot_test_mode_tip'))}">${esc(t('foot_test_mode'))}</span>` : `<span class="pill ok">${esc(t('foot_live'))}</span>`}
      ${me.kill_switch ? `<span class="pill bad">${esc(t('foot_kill_on'))}</span>` : ''}</div>
    <div class="menu-info small">${esc(t('foot_link'))} ${me.gateway_ok ? esc(t('foot_link_running')) : `<span style="color:var(--danger)">${esc(t('foot_link_down'))}</span>`}</div>
    ${me.auth ? `<div class="menu-info small">${esc(me.user || '')}${me.role !== 'admin' ? ` ${esc(t('foot_inbox_role'))}` : ''}</div><button type="button" class="msg-item" id="logout">${esc(t('foot_logout'))}</button>` : ''}`
  document.body.append(menu)
  const r = e.currentTarget.getBoundingClientRect()
  const w = menu.offsetWidth, h = menu.offsetHeight
  menu.style.left = `${Math.max(8, Math.min(window.innerWidth - w - 8, r.right + 6))}px`
  menu.style.top = `${Math.max(8, Math.min(window.innerHeight - h - 8, r.bottom - h))}px`
  $$('a.msg-item', menu).forEach((a) => a.addEventListener('click', () => menu.remove()))
  $('#logout', menu)?.addEventListener('click', async () => {
    await api('POST', '/api/logout', {})
    location.href = '/login'
  })
})
$$('[data-nav]').forEach((a) => { a.title = a.querySelector('.nav-label')?.textContent || '' }) // the name when you point at an icon

// ---------- overview ----------
async function renderOverview() {
  const o = await api('GET', '/api/overview')
  refreshFoot()
  const linked = o.accounts.filter((a) => a.linked_at).length
  const hasCampaign = o.campaigns.length > 0
  const running = o.campaigns.filter((c) => c.active)
  // [done, title, explanation, button label, link]
  const steps = [
    [o.gateway.gateway_ok, t('step1_title'), t('step1_text'), '', ''],
    [o.accounts.length > 0, t('step2_title'), t('step2_text'), t('step2_button'), '#/accounts'],
    [linked > 0, t('step3_title'), t('step3_text'), t('step3_button'), '#/accounts'],
    [o.accounts.some((a) => a.plan), t('step4_title'), t('step4_text'), t('step4_button'), '#/accounts'],
    [hasCampaign, t('step5_title'), t('step5_text'), t('step5_button'), '#/campaigns'],
    [running.length > 0, t('step6_title'), t('step6_text'), t('step6_button'), '#/campaigns'],
    [!o.dry_run, t('step7_title'), t('step7_text'), '', ''],
  ]
  const nextIdx = steps.findIndex(([d]) => !d)
  const setupDone = nextIdx === -1
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('ov_title')}</h1>
      <button class="btn toggle-big ${o.kill_switch ? 'primary' : 'danger solid'}" id="kill">
        ${o.kill_switch ? th('ov_resume') : th('ov_kill')}</button></div>
    ${banners(o)}
    <div class="stats">
      <div class="stat"><b>${o.connected}/${o.accounts.length}</b><span>${th('ov_stat_connected')}</span></div>
      <div class="stat"><b>${o.sent_24h}</b><span>${th('ov_stat_sent')}</span></div>
      <div class="stat"><b>${o.replies_24h}</b><span>${th('ov_stat_replies')}</span></div>
      <div class="stat"><b>${o.unread}</b><span>${th('ov_stat_unread')}</span></div>
      <div class="stat"><b>${o.optouts_24h}</b><span>${th('ov_stat_optouts')}</span></div>
      <div class="stat"><b style="color:${o.red ? 'var(--danger)' : o.yellow ? 'var(--warn)' : 'inherit'}">${o.red ? th('ov_stat_n_stopped', { n: o.red }) : o.yellow ? th('ov_stat_n_slowed', { n: o.yellow }) : th('ov_stat_all_fine')}</b><span>${th('ov_stat_health')}</span></div>
    </div>
    ${setupDone ? '' : `<div class="card next"><span class="num">${nextIdx + 1}</span>
      <div class="grow"><div class="small muted">${th('ov_next_step', { n: nextIdx + 1, total: steps.length })}</div>
        <b style="font-size:16px">${esc(steps[nextIdx][1])}</b><div class="small muted">${esc(steps[nextIdx][2])}</div></div>
      ${steps[nextIdx][4] ? `<a class="btn primary" href="${steps[nextIdx][4]}">${esc(steps[nextIdx][3])}</a>` : ''}</div>`}
    <div class="grid g2">
      <div class="card"><div class="row" style="margin-bottom:10px"><h2 class="grow" style="margin:0">${th('ov_accounts')}</h2><a class="btn small" href="#/accounts">${th('btn_manage')}</a></div>
        ${o.accounts.length ? `<div class="tw"><table><thead><tr><th>${th('ov_col_number')}</th><th>${th('ov_col_status')}</th><th class="num">${th('ov_col_sent')}</th><th class="hide-sm">${th('ov_col_now')}</th></tr></thead><tbody>
        ${o.accounts.map((a) => `<tr><td><b>${esc(a.label)}</b><div class="small muted">${esc(a.phone || t('ov_not_connected'))}</div></td>
          <td>${connPill(a.conn_state)}<div style="margin-top:4px">${healthPill(a)}</div></td>
          <td class="num">${a.sent_24h}/${a.cap_today}</td>
          <td class="small muted hide-sm">${esc(a.linked_at ? (a.gate || a.note || t('ov_ready')) : t('ov_not_connected_yet'))}${a.next_at ? ` · ${th('next_in', { time: until(a.next_at) })}` : ''}</td></tr>`).join('')}
        </tbody></table></div>` : `<p class="muted">${th('ov_no_accounts')}</p>`}
      </div>
      <div class="card"><div class="row" style="margin-bottom:10px"><h2 class="grow" style="margin:0">${th('ov_campaigns')}</h2><a class="btn small" href="#/campaigns">${th('btn_manage')}</a></div>
        ${o.campaigns.length ? o.campaigns.map((c) => `<div class="row" style="padding:6px 0;border-bottom:1px solid var(--border)">
          <a class="grow" href="#/campaigns/${c.id}"><b>${esc(c.name)}</b></a>
          ${c.lead_type === 'cold' ? `<span class="pill plain">${th('ov_cold_list')}</span>` : ''}
          ${c.active ? `<span class="pill ok">${th('ov_running')}</span>` : `<span class="pill plain">${th('ov_stopped')}</span>`}</div>`).join('')
          : `<p class="muted">${th('ov_no_campaigns')}</p>`}
        <h3>${th('ov_recent')}</h3>
        ${activityList(o.recent)}
        <a class="small" href="#/activity">${th('ov_all_activity')}</a>
      </div>
    </div>`
  $('#kill').addEventListener('click', async (e) => {
    const on = !o.kill_switch
    if (on && !(await confirmBox(t('kill_confirm_title'), th('kill_confirm_text'), t('kill_confirm_button'), true))) return
    await act(e.target, () => api('POST', '/api/kill', { on }), on ? t('kill_done') : t('kill_resumed'))
    renderOverview()
  })
  every(10000, renderOverview)
}

function banners(o) {
  const out = []
  if (o.kill_switch) out.push(`<div class="banner danger"><b>${th('banner_kill_title')}</b><span class="grow">${th('banner_kill_text', { reason: esc(o.kill_reason) })}</span></div>`)
  if (!o.gateway.gateway_ok) out.push(`<div class="banner danger"><b>${th('banner_link_title')}</b><span class="grow">${th('banner_link_text', { error: esc(o.gateway.gateway_error || '') })}</span></div>`)
  if (o.dry_run) out.push(`<div class="banner warn"><b>${th('banner_test_title')}</b><span class="grow">${th('banner_test_text')}</span></div>`)
  if (!o.enabled) out.push(`<div class="banner danger"><b>${th('banner_disabled_title')}</b><span class="grow">${th('banner_disabled_text')}</span></div>`)
  if (o.worker?.last_error) out.push(`<div class="banner danger"><span class="grow">${esc(o.worker.last_error)}</span></div>`)
  return out.join('')
}

function activityList(rows) {
  if (!rows.length) return `<p class="muted small">${th('activity_nothing')}</p>`
  return `<div class="stack" style="gap:6px;margin-bottom:8px">${rows.map((r) => `
    <div class="small"><span class="muted">${when(r.at)}</span> · <b style="color:${r.level === 'error' ? 'var(--danger)' : r.level === 'warn' ? 'var(--warn)' : 'inherit'}">${esc(label(r.action))}</b>
    ${r.account ? `· ${esc(r.account)}` : ''} ${r.phone ? `· <span class="mono">${esc(r.phone)}</span>` : ''}
    <div class="muted">${esc(r.detail)}</div></div>`).join('')}</div>`
}
// Activity names live in texts.js as action_<name>.
const ACTION_LABELS = Object.fromEntries(Object.entries(TEXTS).filter(([k]) => k.startsWith('action_')).map(([k, v]) => [k.slice(7), v]))
const label = (a) => ACTION_LABELS[a] || a.replace(/_/g, ' ')

// ---------- accounts ----------
async function renderAccounts() {
  const data = await api('GET', '/api/accounts')
  const list = data.accounts.filter((a) => a.mode !== 'retired')
  const retired = data.accounts.filter((a) => a.mode === 'retired')
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('acc_title')}</h1>
      <button class="btn primary" id="add">${th('acc_add')}</button></div>
    ${data.gateway.gateway_ok ? '' : `<div class="banner danger"><b>${th('acc_link_down_title')}</b><span class="grow">${th('acc_link_down_text')}</span></div>`}
    <p class="muted">${th('acc_intro')}</p>
    ${list.length ? `<div class="grid g3">${list.map(accountCard).join('')}</div>` : `<div class="card empty">
      <h2>${th('acc_none_title')}</h2><p>${th('acc_none_text')}</p>
      <button class="btn primary" id="add2">${th('acc_add_alt')}</button></div>`}
    ${retired.length ? `<details class="card"><summary><b>${th('acc_removed_list', { n: retired.length })}</b></summary>
      ${retired.map((a) => `<div class="row" style="padding:6px 0"><span class="grow">${esc(a.label)} <span class="muted">${esc(a.phone || '')}</span></span></div>`).join('')}</details>` : ''}`
  $('#add')?.addEventListener('click', addAccount)
  $('#add2')?.addEventListener('click', addAccount)
  $$('[data-acc]').forEach((b) => b.addEventListener('click', () => accountAction(b, b.dataset.acc, b.dataset.do)))
  every(8000, renderAccounts)
}

function accountCard(a) {
  const cap = a.cap_today || 0
  const usage = pct(a.sent_24h, cap)
  const red = a.health === 'red'
  const linked = Boolean(a.linked_at)
  const noteClass = red ? 'bad' : a.health === 'yellow' ? 'warn' : ''
  const status = red ? a.health_reason : !linked ? t('acc_status_not_connected') : a.gate || a.note || t('acc_ready')
  const showStatus = red || !linked || a.plan
  const needsLink = linked
    ? ['logged_out', 'bad_session', 'qr_expired', 'replaced', 'banned'].includes(a.conn_state)
    : !['qr', 'linking', 'connected'].includes(a.conn_state)
  return `<div class="card acc">
    <div class="acc-head"><div class="grow"><div class="acc-name">${esc(a.label)}</div>
      <div class="small muted">${esc(a.phone || t('acc_phone_none'))}</div></div>
      <div style="text-align:right">${connPill(a.conn_state)}<div style="margin-top:4px">${healthPill(a)}</div></div></div>
    ${!a.plan ? `<div class="note warn">${th('acc_no_plan')}
        <button class="btn small primary" data-acc="${esc(a.id)}" data-do="settings" style="margin-left:6px">${th('acc_no_plan_button')}</button></div>` : ''}
    ${linked && a.plan ? `<div><div class="row small"><span class="grow">${th('acc_sent_today', { sent: a.sent_24h, cap })}</span>
        <span class="muted">${th('acc_day', { day: a.age ?? '—' })}${a.next_step ? ` · ${th('acc_next_step', { day: a.next_step.from_day, cap: a.next_step.cap })}` : ''}</span></div>
      <div class="bar ${usage > 85 ? 'warn' : ''}" title="${esc(a.cap_why)}"><i style="width:${usage}%"></i></div></div>
      ${a.rest_today || a.cap_penalty || a.cap_factor < 1 || a.warmup_held ? `<div class="chips">
        ${a.rest_today ? `<span class="chip">${th('acc_chip_rest')}</span>` : ''}
        ${a.cap_penalty || a.cap_factor < 1 ? `<span class="chip" title="${th('acc_chip_slowed_tip')}">${th('acc_chip_slowed')}</span>` : ''}
        ${a.warmup_held ? `<span class="chip" title="${th('acc_chip_held_tip')}">${th('acc_chip_held')}</span>` : ''}</div>` : ''}` : ''}
    ${showStatus ? `<div class="note ${noteClass}">${esc(status)}${a.next_at && !red && linked ? ` · ${th('next_in', { time: until(a.next_at) })}` : ''}</div>` : ''}
    ${a.last_error && !red ? `<div class="small muted">${th('acc_last_error', { error: esc(a.last_error) })}</div>` : ''}
    <div class="row">
      ${needsLink ? `<button class="btn primary small" data-acc="${esc(a.id)}" data-do="link">${linked ? th('acc_connect_again') : th('acc_connect')}</button>` : ''}
      ${['qr', 'linking'].includes(a.conn_state) ? `<button class="btn small" data-acc="${esc(a.id)}" data-do="qr">${th('acc_show_code')}</button>` : ''}
      ${red ? `<button class="btn primary small" data-acc="${esc(a.id)}" data-do="resume">${th('acc_checked_resume')}</button>` : ''}
      ${!red && a.mode === 'active' && linked ? `<button class="btn small" data-acc="${esc(a.id)}" data-do="pause">${th('acc_pause')}</button>` : ''}
      ${!red && a.mode === 'paused' ? `<button class="btn primary small" data-acc="${esc(a.id)}" data-do="unpause">${th('btn_resume')}</button>` : ''}
      <span class="grow"></span>
      <button class="btn ghost small" data-acc="${esc(a.id)}" data-do="settings">${th('btn_settings')}</button>
    </div></div>`
}

function addAccount() {
  modal(`<h2>${th('add_title')}</h2>
    <p class="muted">${th('add_tip')}</p>
    <label class="f">${th('add_name')}<span class="hint">${th('add_name_hint')}</span><input type="text" id="label" maxlength="60"></label>
    <div class="actions"><button class="btn" data-close>${th('btn_cancel')}</button><button class="btn primary" id="go">${th('add_go')}</button></div>`,
  (el, close) => {
    const go = async () => {
      const acc = await act($('#go', el), () => api('POST', '/api/accounts', { label: $('#label', el).value }))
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
        <a href="#" class="connect-link" id="c-help">${th('qr_help')}</a>
        <p class="small muted" id="c-help-text" hidden>${th('qr_help_text')}</p>
      </div>
      <div class="connect-right" id="c-right">
        <div class="qr-box" id="qr"><div class="spinner"></div></div>
      </div>
    </div>
    <p class="small muted connect-state" id="qr-state">${th('qr_getting')}</p>
    <div class="connect-foot">
      <label class="check" title="${th('qr_stay_tip')}"><input type="checkbox" checked disabled> ${th('qr_stay')}</label>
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
  $('#c-help', m.el).addEventListener('click', (e) => { e.preventDefault(); $('#c-help-text', m.el).hidden = !$('#c-help-text', m.el).hidden })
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
    $('#c-right', m.el).innerHTML = '<div class="qr-box"><div style="text-align:center;color:#128c4a;font-size:56px">✓</div></div>'
    $('#qr-state', m.el).innerHTML = th('qr_connected', { phone: esc(phoneNo || '') })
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
      if (d.qr_image && qr) qr.innerHTML = `<img alt="${th('qr_alt')}" src="${d.qr_image}"><span class="qr-logo">${PHONE_ICON}</span>`
      $('#qr-state', m.el).textContent = d.gateway_error ? t('qr_link_error', { error: d.gateway_error }) :
        d.qr_image ? t('qr_changes') : t('qr_starting')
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
  if (what === 'link') {
    const acc = (await api('GET', '/api/accounts')).accounts.find((a) => a.id === id)
    const fresh = Boolean(acc?.linked_at)
    if (fresh && !(await confirmBox(t('relink_title'), th('relink_text'), t('relink_button')))) return
    return linkFlow(id, fresh)
  }
  if (what === 'qr') return showQr(id)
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
  modal(`<h2>${esc(a.label)}</h2>
    <div class="stack">
      <label class="f">${th('as_name')}<input type="text" id="s-label" value="${esc(a.label)}"></label>
      <div><b>${th('as_speed_title')}</b>
        <p class="small muted" style="margin:2px 0 8px">${th('as_speed_text')} ${a.age ? th('as_today', { day: a.age }) : th('as_day1')}</p>
        <button class="btn primary small" id="plan-tpl">${th('as_use_plan')}</button>
        <details class="adv"><summary>${th('as_see_plan')}</summary>
          <p class="small muted">${th('as_limits')}</p>
          <div class="tw"><table><thead><tr><th>${th('as_col_from_day')}</th><th>${th('as_col_per_day')}</th><th></th></tr></thead><tbody id="plan">
            ${(a.plan || []).map(warmRow).join('')}</tbody></table></div>
          <button class="btn small" id="plan-add" style="margin-top:6px">${th('btn_add_step')}</button></details></div>
      <details class="adv"><summary>${th('as_advanced')}</summary><div class="stack">
      <label class="f">${th('as_warmed')}<span class="hint">${th('as_warmed_hint')}</span>
        <input type="number" id="s-off" min="0" max="365" value="${a.warmup_offset}"></label>
      <label class="f">${th('as_proxy')}<span class="hint">${a.proxy ? th('as_proxy_saved', { proxy: esc(a.proxy) }) : th('as_proxy_hint')}</span>
        <input type="text" id="s-proxy" autocomplete="off" placeholder="${a.proxy ? th('as_proxy_keep') : th('as_proxy_none')}"></label>
      ${a.proxy ? `<label class="check small"><input type="checkbox" id="s-noproxy"> ${th('as_proxy_remove')}</label>` : ''}
      <div class="form-grid"><label class="f">${th('as_wait_from')}<input type="number" id="s-lo" min="30" value="${a.delay_min}"></label>
        <label class="f">${th('as_wait_to')}<input type="number" id="s-hi" min="30" value="${a.delay_max}"></label></div>
      <p class="small muted">${th('as_health', { why: esc(a.cap_why), health: esc(a.health_reason || t('as_healthy')) })}</p></div></details>
    </div>
    <hr><div class="row"><button class="btn danger small" id="retire">${th('as_remove')}</button></div>
    <div class="actions"><button class="btn" data-close>${th('btn_cancel')}</button><button class="btn primary" id="save">${th('btn_save')}</button></div>`,
  (el, close) => {
    $('#save', el).addEventListener('click', async (e) => {
      const body = {
        label: $('#s-label', el).value, warmup_offset: $('#s-off', el).value,
        warmup: $$('#plan tr', el).map((tr) => ({ from_day: $('[data-f]', tr).value, cap: $('[data-c]', tr).value }))
          .filter((r) => r.from_day !== '' || r.cap !== ''),
        delay_min: $('#s-lo', el).value, delay_max: $('#s-hi', el).value,
      }
      const proxy = $('#s-proxy', el).value.trim()
      if (proxy) body.proxy = proxy
      else if ($('#s-noproxy', el)?.checked) body.proxy = ''
      const ok = await act(e.target, () => api('POST', `/api/accounts/${encodeURIComponent(id)}`, body), t('as_saved'))
      if (ok) { close(); renderAccounts() }
    })
    const plan = $('#plan', el)
    if (!plan.children.length) plan.insertAdjacentHTML('beforeend', warmRow({ from_day: 1, cap: '' }))
    $('#plan-add', el).addEventListener('click', () => plan.insertAdjacentHTML('beforeend', warmRow({ from_day: '', cap: '' })))
    plan.addEventListener('click', (e) => e.target.matches('[data-rmw]') && e.target.closest('tr').remove())
    $('#plan-tpl', el).addEventListener('click', async () => {
      const tpl = await act(null, () => api('GET', '/api/warmup-template'))
      if (tpl) { plan.innerHTML = tpl.warmup.map(warmRow).join(''); toast(t('as_plan_filled')) }
    })
    $('#retire', el).addEventListener('click', async () => {
      close()
      if (!(await confirmBox(t('remove_title'), th('remove_text'), t('remove_button'), true))) return
      await act(null, () => api('DELETE', `/api/accounts/${encodeURIComponent(id)}`), t('remove_done'))
      renderAccounts()
    })
  })
}

// ---------- campaigns ----------
async function renderCampaigns(id, tab) {
  if (id) return renderCampaign(Number(id), tab || 'overview')
  const { campaigns } = await api('GET', '/api/campaigns')
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('camp_title')}</h1><button class="btn primary" id="new">${th('camp_new')}</button></div>
    ${campaigns.length ? `<div class="card tw"><table><thead><tr><th>${th('camp_col_name')}</th><th>${th('camp_col_status')}</th><th class="num">${th('camp_col_leads')}</th>
      <th class="num hide-sm">${th('camp_col_sent')}</th><th class="num hide-sm">${th('camp_col_waiting')}</th><th class="num hide-sm">${th('camp_col_replied')}</th><th class="num hide-sm">${th('camp_col_rate')}</th><th class="num hide-sm">${th('camp_col_stop')}</th><th></th></tr></thead><tbody>
      ${campaigns.map((c) => `<tr><td><a href="#/campaigns/${c.id}"><b>${esc(c.name)}</b></a>
        ${c.lead_type === 'cold' ? ` <span class="pill plain">${th('camp_cold')}</span>` : ''}
        ${c.template_errors.length ? `<div class="small" style="color:var(--danger)">${th('camp_needs_fixing')}</div>` : ''}</td>
        <td>${c.active ? `<span class="pill ok">${th('camp_running')}</span>` : `<span class="pill plain">${th('camp_stopped')}</span>`}</td>
        <td class="num">${c.total}</td><td class="num hide-sm">${c.sent}</td><td class="num hide-sm">${c.pending}</td>
        <td class="num hide-sm">${c.replied}</td><td class="num hide-sm">${c.reply_rate ?? '—'}${c.reply_rate != null ? '%' : ''}</td><td class="num hide-sm">${c.opted_out}</td>
        <td><button class="btn small danger" data-del-camp="${c.id}" data-name="${esc(c.name)}">${th('btn_delete')}</button></td></tr>`).join('')}
      </tbody></table></div>` : `<div class="card empty"><h2>${th('camp_none_title')}</h2>
      <p>${th('camp_none_text')}</p>
      <button class="btn primary" id="new2">${th('camp_new')}</button></div>`}`
  const create = () => modal(`<h2>${th('new_camp_title')}</h2><div class="stack">
      <label class="f">${th('new_camp_name')}<input type="text" id="c-name" maxlength="80"></label>
      <label class="f">${th('new_camp_who')}
        <select id="c-type"><option value="warm">${th('new_camp_warm')}</option>
        <option value="cold">${th('new_camp_cold')}</option></select></label>
      <p class="small muted">${th('new_camp_law')}</p></div>
      <div class="actions"><button class="btn" data-close>${th('btn_cancel')}</button><button class="btn primary" id="go">${th('new_camp_create')}</button></div>`,
  (el, close) => $('#go', el).addEventListener('click', async (e) => {
    const res = await act(e.target, () => api('POST', '/api/campaigns', { name: $('#c-name', el).value, lead_type: $('#c-type', el).value }))
    if (res) { close(); location.hash = `#/campaigns/${res.id}/messages` }
  }))
  $('#new')?.addEventListener('click', create)
  $('#new2')?.addEventListener('click', create)
  $$('[data-del-camp]').forEach((b) => b.addEventListener('click', async () => {
    if (await deleteCampaign(b.dataset.delCamp, b.dataset.name)) renderCampaigns()
  }))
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
      <div class="small muted">${th('cp_summary', { type: c.lead_type === 'cold' ? th('cp_cold') : th('cp_warm'), total: r.total, followups: c.send_followups ? (c.followup_mode === 'auto' ? th('cp_fu_auto') : th('cp_fu_manual')) : th('cp_fu_off') })}</div></div>
      ${c.active ? `<span class="pill ok">${th('camp_running')}</span>` : `<span class="pill plain">${th('camp_stopped')}</span>`}
      ${c.active ? `<button class="btn toggle-big" id="stop">${th('cp_stop')}</button>`
        : `<button class="btn primary toggle-big" id="run" ${blocked || !r.total ? 'disabled' : ''}>${th('cp_run')}</button>`}
      <button class="btn danger" id="del-camp">${th('btn_delete')}</button></div>
    <div class="stepbar">
      <a href="#/campaigns/${id}/messages" class="${blocked ? 'todo' : 'done'}"><span class="tick ${blocked ? '' : 'done'}">${blocked ? '1' : '✓'}</span><span><b>${th('cp_step1')}</b><br><span class="small muted">${blocked ? th('cp_step1_todo') : th('cp_step1_done', { n: c.templates.first.length })}</span></span></a>
      <a href="#/campaigns/${id}/leads" class="${r.total ? 'done' : 'todo'}"><span class="tick ${r.total ? 'done' : ''}">${r.total ? '✓' : '2'}</span><span><b>${th('cp_step2')}</b><br><span class="small muted">${r.total ? th('cp_step2_done', { n: r.total }) : th('cp_step2_todo')}</span></span></a>
      <a href="#/campaigns/${id}/overview" class="${c.active ? 'done' : ''}"><span class="tick ${c.active ? 'done' : ''}">${c.active ? '✓' : '3'}</span><span><b>${th('cp_step3')}</b><br><span class="small muted">${c.active ? th('cp_step3_running') : blocked || !r.total ? th('cp_step3_wait') : th('cp_step3_ready')}</span></span></a>
    </div>
    ${r.blocks.length ? `<div class="banner danger"><span class="grow">${th('cp_blocked', { n: r.blocks.length, names: r.blocks.map((b) => esc(b.label || b.account_id)).join(', ') })}</span></div>` : ''}
    <nav class="tabs">${tabs.map(([k, name]) => `<a href="#/campaigns/${id}/${k}" class="${k === tab ? 'on' : ''}">${esc(name)}</a>`).join('')}</nav>
    <div id="tab"></div>`
  $('#run')?.addEventListener('click', async (e) => {
    if (await act(e.target, () => api('POST', `/api/campaigns/${id}/run`, {}), t('cp_running_toast'))) renderCampaign(id, tab)
  })
  $('#stop')?.addEventListener('click', async (e) => {
    if (await act(e.target, () => api('POST', `/api/campaigns/${id}/stop`, {}), t('cp_stopped_toast'))) renderCampaign(id, tab)
  })
  $('#del-camp').addEventListener('click', async () => {
    if (await deleteCampaign(id, c.name)) location.hash = '#/campaigns'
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
  box.innerHTML = `
    <div class="stats">
      <div class="stat"><b>${r.sent}</b><span>${th('res_people')}</span></div>
      <div class="stat"><b>${r.pending}</b><span>${th('res_pending')}</span></div>
      <div class="stat"><b>${r.followups_sent}</b><span>${th('res_followups')}</span></div>
      <div class="stat"><b>${r.replied}</b><span>${th('res_replied')}${r.reply_rate != null ? ` (${r.reply_rate}%)` : ''}</span></div>
      <div class="stat"><b>${r.opted_out}</b><span>${th('res_said_stop')}</span></div>
      <div class="stat"><b>${r.delivered}</b><span>${th('res_delivered', { read: r.read })} <span style="color:${r.one_tick > 5 ? 'var(--warn)' : 'inherit'}">${th('res_not_delivered', { n: r.one_tick })}</span></span></div>
      ${r.dry ? `<div class="stat"><b>${r.dry}</b><span>${th('res_test')}</span></div>` : ''}
    </div>
    <div class="grid g2">
      <div class="card"><h2>${th('res_today')}</h2><div class="tw"><table><thead><tr><th>${th('res_col_country')}</th><th class="num">${th('res_col_new')}</th><th class="num">${th('res_col_followups')}</th></tr></thead><tbody>
        ${r.today.map((t) => `<tr><td>${t.country}</td><td class="num">${t.new}/${t.new_cap}</td><td class="num">${t.followup}/${t.followup_cap}</td></tr>`).join('')}
      </tbody></table></div>
      ${c.send_followups && c.followup_mode === 'manual' ? `<hr><div class="row"><span class="grow small muted">${th('res_manual')}</span>
        <button class="btn small" id="release">${th('res_release')}</button></div>` : ''}</div>
      <div class="card"><h2>${th('res_by_account')}</h2>${r.by_account.length ? `<div class="tw"><table><thead><tr><th>${th('res_col_account')}</th><th class="num">${th('res_col_sent')}</th><th class="num">${th('res_col_delivered')}</th></tr></thead><tbody>
        ${r.by_account.map((a) => `<tr><td>${esc(a.label || a.account_id)}</td><td class="num">${a.sent}</td><td class="num">${a.delivered}</td></tr>`).join('')}</tbody></table></div>` : `<p class="muted">${th('res_nothing_sent')}</p>`}
        ${r.blocks.map((b) => `<div class="row" style="margin-top:8px"><span class="grow small" style="color:var(--danger)">${th('res_stopped_on', { name: esc(b.label || b.account_id), reason: esc(b.reason) })}</span>
          <button class="btn small" data-unblock="${esc(b.account_id)}">${th('btn_clear')}</button></div>`).join('')}</div>
    </div>
    <div class="card"><div class="row"><h2 class="grow" style="margin:0">${th('res_preview_title')}</h2><button class="btn small" id="preview">${th('res_preview_button')}</button></div>
      <div id="preview-box" class="small muted" style="margin-top:8px">${th('res_preview_text')}</div></div>
    <div class="card"><h2>${th('res_last30')}</h2>${r.by_day.length ? `<div class="tw"><table><thead><tr><th>${th('res_col_day')}</th><th class="num">${th('res_col_new')}</th><th class="num">${th('res_col_followups')}</th><th class="num">${th('res_col_problems')}</th><th class="num">${th('res_col_test')}</th></tr></thead><tbody>
      ${r.by_day.map((d) => `<tr><td>${esc(d.day)}</td><td class="num">${d.new}</td><td class="num">${d.followup}</td><td class="num">${d.problems}</td><td class="num">${d.dry}</td></tr>`).join('')}</tbody></table></div>` : `<p class="muted">${th('res_no_sends')}</p>`}</div>`
  $('#release')?.addEventListener('click', (e) => act(e.target, () => api('POST', `/api/campaigns/${c.id}/release`, {}), t('res_released')))
  $$('[data-unblock]').forEach((b) => b.addEventListener('click', async () => {
    if (!(await confirmBox(t('unblock_title'), th('unblock_text'), t('btn_clear')))) return
    await act(b, () => api('DELETE', `/api/campaigns/${c.id}/blocks/${encodeURIComponent(b.dataset.unblock)}`), t('unblock_done'))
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
      <div class="card"><h2>${th('msg_tips_title')}</h2><ul class="small muted" style="margin:0;padding-left:18px">
        <li>${th('msg_tip1')}</li>
        <li>${th('msg_tip2')}</li>
        <li>${th('msg_tip3')}</li>
        <li>${th('msg_tip4')}</li></ul></div>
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
        <input type="file" id="file" accept=".csv,text/csv">
        <div class="row" style="margin-top:10px"><button class="btn primary" id="upload">${th('leads_upload')}</button></div>
        <div id="result" style="margin-top:10px"></div></div>
      <div class="card"><h2>${th('leads_format')}</h2>
        <pre class="mono" style="background:var(--surface-2);padding:10px;border-radius:8px;overflow-x:auto;margin:0">name,phone,country,warm,city
Jane's Bakery,+12025550101,US,yes,Austin
Bob Plumbing,07700 900123,UK,,Leeds</pre>
        <ul class="small muted" style="padding-left:18px;margin:10px 0 0">
          <li>${th('leads_col_phone')}</li>
          <li>${th('leads_col_country')}</li>
          <li>${th('leads_col_warm')}</li>
          <li>${th('leads_col_zone')}</li>
          <li>${th('leads_col_other')}</li></ul></div>
    </div>
    <div class="card row"><span class="grow">${th('leads_summary', { total: r.total, warm: r.warm, pending: r.pending, sent: r.sent })}</span>
      <a class="btn" href="/api/campaigns/${c.id}/export">${th('leads_download')}</a></div>`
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
      <label class="f">${th('opt_lead_type')}<select id="lead_type"><option value="warm" ${c.lead_type === 'warm' ? 'selected' : ''}>${th('opt_warm')}</option>
        <option value="cold" ${c.lead_type === 'cold' ? 'selected' : ''}>${th('opt_cold')}</option></select></label>
      <label class="f">${th('opt_gap')}<input type="number" id="gap_days" min="1" value="${c.gap_days}"></label>
      <label class="f">${th('opt_mode')}<select id="followup_mode"><option value="auto" ${c.followup_mode === 'auto' ? 'selected' : ''}>${th('opt_auto')}</option>
        <option value="manual" ${c.followup_mode === 'manual' ? 'selected' : ''}>${th('opt_manual')}</option></select></label></div>
      <div class="row" style="margin-top:12px;gap:20px">
        <label class="check"><input type="checkbox" id="send_new" ${c.send_new ? 'checked' : ''}> ${th('opt_send_new')}</label>
        <label class="check"><input type="checkbox" id="send_followups" ${c.send_followups ? 'checked' : ''}> ${th('opt_send_followups')}</label></div></div>
    <details class="adv"><summary>${th('opt_limits')}</summary>
      <p class="small muted">${th('opt_limits_text')}</p>
      <div class="tw"><table><thead><tr><th>${th('opt_col_country')}</th><th>${th('opt_col_new')}</th><th>${th('opt_col_followups')}</th></tr></thead><tbody>
      ${COUNTRIES.map((k) => `<tr><td>${k}</td><td><input type="number" min="0" data-lim="${k}:new" value="${c.limits[k]?.new ?? 0}"></td>
        <td><input type="number" min="0" data-lim="${k}:followup" value="${c.limits[k]?.followup ?? 0}"></td></tr>`).join('')}</tbody></table></div></details>
    <div class="row" style="margin-bottom:16px"><button class="btn primary" id="save">${th('opt_save')}</button><span class="grow"></span>
      <button class="btn danger" id="delete">${th('opt_delete')}</button></div>`
  $('#save').addEventListener('click', async (e) => {
    const limits = {}
    $$('[data-lim]').forEach((i) => { const [k, kind] = i.dataset.lim.split(':'); (limits[k] ||= {})[kind] = Number(i.value) })
    const body = {
      name: $('#name').value, lead_type: $('#lead_type').value, gap_days: Number($('#gap_days').value),
      followup_mode: $('#followup_mode').value, send_new: $('#send_new').checked ? 1 : 0,
      send_followups: $('#send_followups').checked ? 1 : 0, limits,
    }
    if (await act(e.target, () => api('POST', `/api/campaigns/${c.id}`, body), t('opt_saved'))) renderCampaign(c.id, 'settings')
  })
  $('#delete').addEventListener('click', async () => {
    if (await deleteCampaign(c.id, c.name)) location.hash = '#/campaigns'
  })
}

// ---------- inbox ----------
let inboxV = null   // last seen inbox version
let inflight = 0    // replies still being sent (their "sending…" bubble must not vanish)
async function renderInbox(phone) {
  const draft = $('#reply')?.value || ''
  const typing = document.activeElement?.id === 'reply'
  const searching = document.activeElement?.id === 'q'
  const prevTop = $('#msgs')?.scrollTop ?? 0
  const scrolled = $('#msgs') ? $('#msgs').scrollHeight - $('#msgs').scrollTop - $('#msgs').clientHeight > 40 : false // reading older messages
  const q = sessionStorage.getItem('inbox-q') || ''
  const filter = sessionStorage.getItem('inbox-filter') || 'all'
  const params = new URLSearchParams()
  if (q) params.set('q', q)
  if (filter === 'unread') params.set('unread', '1')
  if (filter === 'fav') params.set('favourites', '1')
  if (filter === 'leads') params.set('leads', '1')
  if (filter === 'archived') params.set('archived', '1')
  if (filter.startsWith('label:')) params.set('label', filter.slice(6))
  const [{ items, archived }, { labels }] = await Promise.all([api('GET', `/api/inbox?${params}`), api('GET', '/api/labels')])
  inboxPhone = phone || ''
  const chips = [['all', t('flt_all')], ['unread', t('flt_unread')], ['fav', t('flt_fav')], ['leads', t('flt_leads')],
    ...labels.map((l) => [`label:${l.id}`, l.name, l.color])]
  view.innerHTML = `
    <div class="card inbox ${phone ? 'has-thread' : ''}">
      <div class="inbox-list"><div class="list-head">
          ${filter === 'archived' ? `<button type="button" class="icon-btn" data-filter="all" aria-label="${th('list_back')}">←</button><h2 class="grow">${th('list_archived')}</h2>`
            : `<h2 class="grow">${th('list_title')}</h2>
              <button type="button" class="icon-btn" id="list-menu-btn" aria-label="${th('list_menu')}" title="${th('list_menu')}"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="12" cy="5" r="1.8" fill="currentColor"/><circle cx="12" cy="12" r="1.8" fill="currentColor"/><circle cx="12" cy="19" r="1.8" fill="currentColor"/></svg></button>
              <button type="button" class="round-btn" id="new-chat-btn" aria-label="${th('list_new_chat')}" title="${th('list_new_chat')}"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M12 5v14M5 12h14" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/></svg></button>`}
        </div><div class="inbox-tools">
        <input type="text" id="q" placeholder="${th('inbox_search')}" value="${esc(q)}">
        ${filter === 'archived' ? '' : `<div class="filter-chips">${chips.map(([k, name, color]) => `<button type="button" class="filter-chip${filter === k ? ' on' : ''}" data-filter="${esc(k)}">${color ? `<span class="dot-color" style="background:${esc(color)}"></span>` : ''}${esc(name)}</button>`).join('')}
          <button type="button" class="filter-chip add" id="new-list" title="${th('flt_new_list')}" aria-label="${th('flt_new_list')}">＋</button></div>`}</div>
        ${filter === 'archived' || q ? '' : `<button type="button" class="archived-row" data-filter="archived"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3.5" y="4" width="17" height="4.5" rx="1"/><path d="M5 8.5V19h14V8.5M10 12.5h4"/></svg><span class="grow">${th('list_archived')}</span>${archived ? `<span class="small muted">${archived}</span>` : ''}</button>`}
        ${items.length ? items.map((i) => `<a class="conv ${i.phone === phone ? 'on' : ''}" href="#/inbox/${encodeURIComponent(i.phone)}">
          ${avatarHtml(i.phone, i.name || i.phone, 46)}<div class="conv-body">
          <div class="conv-top"><b>${esc(i.name || i.phone)}</b><span class="small ${i.unread && !i.muted ? 'new' : 'muted'}">${esc(chatTime(i.last_at || i.last_in_at))}</span></div>
          <div class="conv-text">${i.opted_out ? `<span class="pill bad plain">${th('inbox_said_stop')}</span> ` : ''}${i.last_dir === 'out' && i.last_status ? `${ticksHtml(i.last_status)} ` : ''}${esc(waPlain(i.last_text))}</div>
          <div class="small muted conv-meta">${esc(i.account || '')}${i.campaign ? ` · ${esc(i.campaign)}` : ` · <span class="pill plain">${th('inbox_not_lead')}</span>`}${i.labels.map((l) => ` <span class="list-tag" style="--c:${esc(l.color)}">${esc(l.name)}</span>`).join('')}</div></div>
          <div class="conv-side">${i.pinned ? `<span title="${th('conv_pinned')}">📌</span>` : ''}${i.muted ? `<span title="${th('conv_muted')}">🔇</span>` : ''}${i.unread ? `<span class="badge${i.muted ? ' quiet' : ''}">${i.unread}</span>` : ''}</div>
          <button type="button" class="conv-menu-btn" data-conv-menu="${esc(i.phone)}" aria-label="${th('conv_menu')}"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="m7 10 5 5 5-5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></button></a>`).join('')
          : `<div class="empty">${filter === 'all' && !q ? th('inbox_empty') : th('inbox_none_filter')}</div>`}
      </div>
      <div class="thread" id="thread">${phone ? '<div class="empty"><div class="spinner" style="margin:auto"></div></div>' : `<div class="empty">${th('inbox_pick')}</div>`}</div>
    </div>`
  let searchTimer = null
  $('#q').addEventListener('input', (e) => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { sessionStorage.setItem('inbox-q', e.target.value); renderInbox(phone) }, 350) })
  $$('[data-filter]').forEach((b) => b.addEventListener('click', () => { sessionStorage.setItem('inbox-filter', b.dataset.filter); renderInbox(phone) }))
  $('#new-list')?.addEventListener('click', () => labelsModal(null, []))
  $('#new-chat-btn')?.addEventListener('click', () => newChatModal(items))
  $('#list-menu-btn')?.addEventListener('click', (e) => {
    e.stopPropagation()
    popMenu(e.currentTarget, [['starred', 'list_starred'], ['readall', 'list_mark_all'], ['archived', 'list_archived']], async (what) => {
      if (what === 'starred') starredAllModal()
      else if (what === 'archived') { sessionStorage.setItem('inbox-filter', 'archived'); renderInbox(phone) }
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
  if (phone) await renderThread(phone)
  if (draft && $('#reply')) { $('#reply').value = draft; $('#reply').dispatchEvent(new Event('input')) }
  if (typing) $('#reply')?.focus()
  if (searching) { const q2 = $('#q'); q2.focus(); q2.setSelectionRange(q2.value.length, q2.value.length) }
  if (scrolled && $('#msgs')) $('#msgs').scrollTop = prevTop
  refreshFoot()
  // Live: ask every 1.5 s whether anything changed; redraw only then.
  const hash = location.hash
  clearInterval(timer)
  timer = setInterval(async () => {
    // never redraw while recording a voice message or with a file waiting to be sent
    const busy = $('#rec-bar') && !$('#rec-bar').hidden || $('#attach-preview') && !$('#attach-preview').hidden
    if (location.hash !== hash || inflight || busy || document.querySelector('.modal-bg')) return
    const res = await api('GET', '/api/inbox/version').catch(() => null)
    if (!res) return
    if (inboxV !== null && res.v !== inboxV) { inboxV = res.v; await renderInbox(phone).catch(() => {}) }
    inboxV = res.v
  }, 1500)
}

const EMOJI = ['😀', '😁', '😂', '🤣', '😊', '😇', '🙂', '😉', '😍', '🥰', '😘', '😋', '😎', '🤩', '🥳', '🤔',
  '🤗', '🙄', '😏', '😌', '😴', '😢', '😭', '😤', '😡', '😱', '😳', '🥺', '🙏', '👍', '👎', '👌', '✌️', '🤝',
  '👏', '🙌', '💪', '👋', '👀', '❤️', '🧡', '💛', '💚', '💙', '💜', '🖤', '💯', '🔥', '✨', '⭐', '🎉', '🎁',
  '✅', '❌', '⚠️', '❓', '❗', '💬', '📞', '📍', '📅', '⏰', '💰', '💵', '🛒', '📦', '🚚', '🏠', '🍕', '☕']

// Photo / video / document inside a chat bubble (saved file, or a local file still sending).
function mediaHtml(name, type, localFile) {
  if (localFile) {
    const url = URL.createObjectURL(localFile)
    if (localFile.type.startsWith('image/')) return `<img class="bubble-media" src="${url}" alt="">`
    if (localFile.type.startsWith('video/')) return `<video class="bubble-media" src="${url}" controls></video>`
    if (localFile.type.startsWith('audio/')) return `<audio class="bubble-audio" src="${url}" controls></audio>`
    return `<div class="bubble-doc">📄 ${esc(localFile.name)}</div>`
  }
  if (!name) return ''
  const src = `/api/media/${encodeURIComponent(name)}`
  if (type === 'sticker') return `<img class="bubble-media sticker" src="${src}" alt="${th('media_photo_alt')}">`
  if (type === 'image') return `<a href="${src}" target="_blank" rel="noopener"><img class="bubble-media" src="${src}" alt="${th('media_photo_alt')}"></a>`
  if (type === 'video') return `<video class="bubble-media" src="${src}" controls preload="metadata"></video>`
  if (type === 'voice' || type === 'audio') return `<audio class="bubble-audio" src="${src}" controls preload="metadata"></audio>`
  const shown = name.replace(/^\d{8}-\d{6}-[0-9a-f]{8}-/, '')
  return `<a class="bubble-doc" href="${src}" target="_blank" rel="noopener">📄 ${esc(shown)}</a>`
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
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && location.hash.startsWith('#/inbox/')) renderInbox(inboxPhone || undefined)
})
document.addEventListener('error', (e) => { if (e.target.matches?.('.avatar img')) e.target.remove() }, true) // no picture: keep the initials

const KIND = { bot: t('kind_bot'), phone: t('kind_phone') }

// One chat bubble: text, file, the message it answers, ticks, reaction badge. A call is a centered line.
function bubbleHtml(m) {
  if (m.kind === 'call') return `<div class="call-pill">${esc(m.text)} · ${esc(when(m.at))}</div>`
  const out = m.direction === 'out'
  const reaction = m.reaction_them || m.reaction_me
  const body = m.deleted
    ? `<div class="text deleted">${esc(out ? t('th_deleted_you') : t('th_deleted_them'))}</div>`
    : `${m.quote_text ? `<div class="quote">${esc(m.quote_text)}</div>` : ''}${mediaHtml(m.media, m.media_type)}${m.text ? `<div class="text">${waFormat(m.text)}</div>` : ''}`
  return `<div class="bubble ${out ? 'out' : ''}${reaction ? ' has-reaction' : ''}" data-id="${m.id ?? ''}">
    ${m.id ? `<button type="button" class="bubble-menu-btn" data-menu="${m.id}" aria-label="${esc(t('menu_open'))}"><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="m7 10 5 5 5-5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></button>` : ''}${body}
    <div class="meta">${m.starred ? '<span class="star" aria-hidden="true">★</span> ' : ''}${m.edited && !m.deleted ? `${esc(t('th_edited'))} · ` : ''}${KIND[m.kind] ? `${esc(KIND[m.kind])} · ` : ''}${esc(when(m.at))}${out && !m.deleted ? ticksHtml(m.status) : ''}</div>
    ${reaction ? `<span class="reaction-badge">${esc(m.reaction_them || '')}${esc(m.reaction_me || '')}</span>` : ''}</div>`
}

// ---------- chat actions: pin, mute, archive, lists, clear, delete, block, contact info ----------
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
    [c.archived ? 'unarchive' : 'archive', c.archived ? 'chat_unarchive' : 'chat_archive'],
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

// "+" next to Chats: pick a chat. (New people are messaged by campaigns; this dashboard answers people who wrote.)
function newChatModal(items) {
  modal(`<h2>${th('newchat_title')}</h2><p class="muted">${th('newchat_text')}</p>
    <input type="text" id="nc-q" placeholder="${th('newchat_search')}" autocomplete="off">
    <div class="fw-list">${items.map((i) => `<a class="fw-row" href="#/inbox/${encodeURIComponent(i.phone)}" data-key="${esc(`${i.name || ''} ${i.phone}`.toLowerCase())}">${avatarHtml(i.phone, i.name || i.phone, 34)}<span class="grow">${esc(i.name || i.phone)}<span class="small muted"> ${esc(i.phone)}</span></span></a>`).join('')}</div>
    <div class="actions"><button class="btn" data-close>${th('btn_close')}</button></div>`,
  (el, close) => {
    $('#nc-q', el).addEventListener('input', (e) => {
      const q = e.target.value.trim().toLowerCase()
      $$('.fw-row', el).forEach((row) => { row.hidden = Boolean(q) && !row.dataset.key.includes(q) })
    })
    $$('.fw-row', el).forEach((row) => row.addEventListener('click', close))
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
  modal(`<h2>${th(phone ? 'lists_title' : 'flt_new_list')}</h2>
    ${phone ? `<div class="lists">${labels.length ? labels.map((l) => `<label class="list-row"><input type="checkbox" value="${l.id}" ${current.includes(l.id) ? 'checked' : ''}><span class="dot-color" style="background:${esc(l.color)}"></span><span class="grow">${esc(l.name)}</span>
      <button type="button" class="btn ghost small" data-del-list="${l.id}" data-name="${esc(l.name)}" title="${th('lists_delete')}" aria-label="${th('lists_delete')}">✕</button></label>`).join('') : `<p class="muted">${th('lists_none')}</p>`}</div>` : ''}
    <div class="row" style="gap:8px;margin-top:10px"><input type="text" id="new-list-name" placeholder="${th('lists_new')}" maxlength="30"><input type="color" id="new-list-color" value="#25d366"><button type="button" class="btn small" id="add-list">${th('lists_add')}</button></div>
    <div class="actions"><button class="btn" data-close>${th('btn_cancel')}</button>${phone ? `<button class="btn primary" id="lists-save">${th('btn_save')}</button>` : ''}</div>`,
  (el, close) => {
    const checked = () => $$('.lists input:checked', el).map((c) => Number(c.value))
    $('#add-list', el).addEventListener('click', async (e) => {
      const made = await act(e.target, () => api('POST', '/api/labels', { name: $('#new-list-name', el).value, color: $('#new-list-color', el).value }))
      if (!made) return
      const ids = phone ? [...checked(), made.id] : current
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
  const seen = document.visibilityState === 'visible' ? 1 : 0 // a hidden tab does not read the chat
  const th = await api('GET', `/api/inbox/${encodeURIComponent(phone)}?seen=${seen}`)
  const box = $('#thread')
  const defaultLine = tx('pres_default', { phone: esc(th.phone), account: esc(th.account || '—') })
  const canReply = !th.opted_out && !th.blocked && th.conn_state === 'connected'
  box.innerHTML = `
    <div class="thread-head"><a class="btn ghost small back" href="#/inbox">←</a>${avatarHtml(th.phone, th.name || th.phone, 40)}
      <div class="grow"><b>${esc(th.name || th.phone)}</b><div class="small muted" id="presence-line">${defaultLine}</div></div>
      ${th.opted_out ? `<span class="pill bad">${tx('th_said_stop')}</span>` : ''}
      <button type="button" class="list-btn" id="add-list-btn" aria-haspopup="true"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 4h14v17l-7-4-7 4z"/></svg><span>${tx('add_to_list')}</span><svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="m7 10 5 5 5-5" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg></button>
      <button type="button" class="icon-btn" id="call-video-btn" aria-label="${tx('call_video')}" title="${tx('call_video')}"><svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true"><rect x="3" y="6" width="12" height="12" rx="2.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="m15 10.5 6-3.5v10l-6-3.5z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg></button>
      <button type="button" class="icon-btn" id="call-voice-btn" aria-label="${tx('call_voice')}" title="${tx('call_voice')}"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path d="M6.6 3.5 9 3l1.6 4-1.7 1.4a11 11 0 0 0 5.7 5.7l1.4-1.7 4 1.6-.5 2.4a2.5 2.5 0 0 1-2.5 2A15.5 15.5 0 0 1 4.6 6 2.5 2.5 0 0 1 6.6 3.5z" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"/></svg></button>
      <button type="button" class="icon-btn" id="chat-search-btn" aria-label="${tx('search_chat')}" title="${tx('search_chat')}"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6" fill="none" stroke="currentColor" stroke-width="2"/><path d="m15 15 5 5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg></button>
      <button type="button" class="icon-btn" id="chat-menu-btn" aria-label="${tx('chat_menu')}" title="${tx('chat_menu')}"><svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="12" cy="5" r="1.8" fill="currentColor"/><circle cx="12" cy="12" r="1.8" fill="currentColor"/><circle cx="12" cy="19" r="1.8" fill="currentColor"/></svg></button></div>
    <div class="chat-search" id="chat-search" hidden><input type="text" id="cs-input" placeholder="${tx('search_placeholder')}" autocomplete="off"><span class="small muted" id="cs-count"></span>
      <button type="button" class="icon-btn" id="cs-prev" aria-label="${tx('search_prev')}">↑</button><button type="button" class="icon-btn" id="cs-next" aria-label="${tx('search_next')}">↓</button>
      <button type="button" class="icon-btn" id="cs-close" aria-label="${tx('search_close')}">✕</button></div>
    <div class="msgs" id="msgs">${th.messages.map(bubbleHtml).join('')}</div>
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
        <button type="button" data-extra="poll">${tx('att_poll')}</button>
        <button type="button" data-extra="voice">${tx('att_voice_link')}</button>
        <button type="button" data-extra="video">${tx('att_video_link')}</button></div>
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
  msgs.scrollTop = msgs.scrollHeight
  // pictures and videos load a moment later and push the end down: stay at the end while that happens
  $$('img, video', msgs).forEach((el) => el.addEventListener(el.tagName === 'IMG' ? 'load' : 'loadedmetadata', () => {
    if (msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 600) msgs.scrollTop = msgs.scrollHeight
  }, { once: true }))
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
  const grow = () => { input.style.height = 'auto'; input.style.height = `${Math.min(input.scrollHeight, 140)}px`; swap() }
  input.addEventListener('input', grow)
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
    bubble.innerHTML = `${answering ? `<div class="quote">${esc(answering.text)}</div>` : ''}${localMedia}${text.trim() ? `<div class="text">${waFormat(text)}</div>` : ''}<div class="meta">${esc(when(new Date().toISOString()))}${ticksHtml('pending')}</div>`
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
      .then(() => { $('.ticks', bubble).outerHTML = ticksHtml('server_ack') })
      .catch((err) => {
        $('.meta', bubble).innerHTML = `<span style="color:var(--danger)">${tx('th_not_sent')}</span>`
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
    if (kind === 'voice' || kind === 'video') {
      if (await sendExtra(b, 'call-link', { kind })) toast(t('call_link_sent'))
    } else if (kind === 'place') {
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
    const young = Date.now() - new Date(m.at).getTime() <= 15 * 60 * 1000
    const items = [
      live && ['reply', 'menu_reply'],
      !m.deleted && m.text && ['copy', 'menu_copy'],
      !m.deleted && (m.text || m.media) && ['forward', 'menu_forward'],
      !m.deleted && ['star', m.starred ? 'menu_unstar' : 'menu_star'],
      live && own && !m.media && young && ['edit', 'menu_edit'],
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
      const own = m.direction === 'out' && m.wa_id && canReply && !m.deleted
      modal(`<h2>${tx('del_title')}</h2><p class="muted">${tx('del_text')}</p>
        <div class="actions"><button class="btn" data-close>${tx('btn_cancel')}</button><button class="btn" id="del-me">${tx('del_me')}</button>
        ${own ? `<button class="btn danger solid" id="del-all">${tx('del_everyone')}</button>` : ''}</div>`,
      (el, close) => {
        const go = (everyone) => async (e) => {
          if (await act(e.target, () => api('POST', `/api/messages/${m.id}/delete`, { everyone }))) { close(); refreshChat() }
        }
        $('#del-me', el).addEventListener('click', go(false))
        $('#del-all', el)?.addEventListener('click', go(true))
      })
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
  msgs.addEventListener('click', (e) => {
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
  // Calls cannot be placed from here: offer a call link, or open the chat in the WhatsApp app
  const callWindow = (kind) => modal(`<h2>${tx(kind === 'voice' ? 'call_voice' : 'call_video')}</h2><p class="muted">${tx('call_modal_text')}</p>
    <div class="stack">
      <button type="button" class="btn primary" id="call-link-go" ${canReply ? '' : 'disabled'}>${tx(kind === 'voice' ? 'call_send_voice' : 'call_send_video')}</button>
      <p class="small muted" style="margin:0">${tx('call_send_hint')}</p>
      <a class="btn" id="call-open-wa" href="https://wa.me/${esc(String(th.phone).replace(/\D/g, ''))}" target="_blank" rel="noopener">${tx('call_open_wa')}</a>
      <p class="small muted" style="margin:0">${tx('call_open_wa_hint', { account: esc(th.account_phone || th.account || '') })}</p></div>
    <div class="actions"><button class="btn" data-close>${tx('btn_close')}</button></div>`,
  (el, close) => $('#call-link-go', el).addEventListener('click', async (e) => {
    if (await sendExtra(e.target, 'call-link', { kind }, close)) toast(t('call_link_sent'))
  }))
  $('#call-voice-btn').addEventListener('click', () => callWindow('voice'))
  $('#call-video-btn').addEventListener('click', () => callWindow('video'))
  // "Add to list": tick or untick the lists of this chat right here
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

// ---------- activity ----------
async function renderActivity() {
  const f = JSON.parse(sessionStorage.getItem('act-f') || '{}')
  const accounts = (await api('GET', '/api/accounts')).accounts
  const qs = new URLSearchParams({ limit: 300, ...Object.fromEntries(Object.entries(f).filter(([, v]) => v)) })
  const { rows } = await api('GET', `/api/audit?${qs}`)
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('act_title')}</h1></div>
    <p class="muted">${th('act_intro')}</p>
    <div class="card row">
      <select id="f-level" style="width:auto"><option value="">${th('act_all_levels')}</option>
        ${['info', 'warn', 'error'].map((l) => `<option ${f.level === l ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <select id="f-account" style="width:auto"><option value="">${th('act_all_accounts')}</option>
        ${accounts.map((a) => `<option value="${esc(a.id)}" ${f.account === a.id ? 'selected' : ''}>${esc(a.label)}</option>`).join('')}</select>
      <input type="text" id="f-q" placeholder="${th('act_search')}" value="${esc(f.q || '')}" style="max-width:260px"></div>
    <div class="card tw"><table class="stack-sm"><thead><tr><th>${th('act_col_when')}</th><th>${th('act_col_what')}</th><th>${th('act_col_by')}</th><th>${th('act_col_account')}</th><th>${th('act_col_campaign')}</th><th>${th('act_col_phone')}</th><th>${th('act_col_detail')}</th></tr></thead><tbody>
      ${rows.map((r) => `<tr><td class="nowrap small">${when(r.at)}</td>
        <td class="nowrap"><span class="pill ${r.level === 'error' ? 'bad' : r.level === 'warn' ? 'warn' : 'plain'}">${esc(label(r.action))}</span></td>
        <td class="small">${esc(r.actor || '')}</td><td class="small">${esc(r.account || '')}</td><td class="small">${esc(r.campaign || '')}</td>
        <td class="mono nowrap">${esc(r.phone || '')}</td><td class="small muted">${esc(r.detail)}</td></tr>`).join('') || `<tr><td colspan="7" class="muted">${th('act_nothing')}</td></tr>`}
    </tbody></table></div>`
  const apply = () => {
    sessionStorage.setItem('act-f', JSON.stringify({ level: $('#f-level').value, account: $('#f-account').value, q: $('#f-q').value }))
    renderActivity()
  }
  $('#f-level').addEventListener('change', apply)
  $('#f-account').addEventListener('change', apply)
  let searchTimer = null
  $('#f-q').addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(apply, 400) })
  every(15000, renderActivity)
}

// ---------- calls ----------
const CALL_ICON = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6.6 3.5 9 3l1.6 4-1.7 1.4a11 11 0 0 0 5.7 5.7l1.4-1.7 4 1.6-.5 2.4a2.5 2.5 0 0 1-2.5 2A15.5 15.5 0 0 1 4.6 6 2.5 2.5 0 0 1 6.6 3.5z"/></svg>'
const VIDEO_ICON = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="6" width="12" height="12" rx="2.5"/><path d="m15 10.5 6-3.5v10l-6-3.5z"/></svg>'
async function renderCalls() {
  const { items } = await api('GET', '/api/calls')
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('calls_title')}</h1></div>
    <p class="muted">${th('calls_intro')}</p>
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
    <p class="muted">${th('media_intro')}</p>
    <div class="filter-chips" style="margin-bottom:12px">${tabs.map((k) => `<button type="button" class="filter-chip${kind === k ? ' on' : ''}" data-kind="${k}">${esc(t(`mtab_${k}`))}</button>`).join('')}</div>
    ${items.length ? `<div class="media-grid">${items.map((m) => {
    const src = `/api/media/${encodeURIComponent(m.media)}`
    const shown = m.media_type === 'image' || m.media_type === 'sticker' ? `<a href="${src}" target="_blank" rel="noopener"><img src="${src}" alt="" loading="lazy"></a>`
      : m.media_type === 'video' ? `<video src="${src}" controls preload="metadata"></video>`
        : m.media_type === 'voice' || m.media_type === 'audio' ? `<audio src="${src}" controls preload="none"></audio>`
          : `<a class="bubble-doc" href="${src}" target="_blank" rel="noopener">📄 ${esc(m.media.replace(/^\d{8}-\d{6}-[0-9a-f]{8}-/, ''))}</a>`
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
    <p class="muted">${th('tools_intro')}</p>
    <div class="card"><h2>${th('tools_lists')}</h2><p class="small muted">${th('tools_lists_text')}</p>
      ${labels.length ? labels.map((l) => `<div class="list-row"><span class="dot-color" style="background:${esc(l.color)}"></span><span class="grow">${esc(l.name)}</span>
        <span class="small muted">${th('tools_list_chats', { n: l.chats })}</span>
        <button type="button" class="btn small ghost" data-del-label="${l.id}" data-name="${esc(l.name)}">${th('btn_delete')}</button></div>`).join('') : `<p class="small muted">${th('tools_lists_none')}</p>`}
      <div class="row" style="gap:8px;margin-top:10px"><input type="text" id="tl-name" placeholder="${th('tools_list_name')}" maxlength="30" style="max-width:260px"><input type="color" id="tl-color" value="#25d366"><button type="button" class="btn primary small" id="tl-add">${th('tools_list_add')}</button></div></div>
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
const RISK_FIELDS = [
  [t('rf_spread'), [
    ['per_window_min', t('rf_per_window_min'), t('rf_per_window_min_hint')],
    ['per_window_max', t('rf_per_window_max'), ''],
    ['delay_min', t('rf_delay_min'), t('rf_delay_min_hint')],
    ['delay_max', t('rf_delay_max'), ''],
    ['batch_min', t('rf_batch_min'), ''],
    ['batch_max', t('rf_batch_max'), ''],
    ['break_min', t('rf_break_min'), ''],
    ['break_max', t('rf_break_max'), ''],
    ['jitter_minutes', t('rf_jitter'), t('rf_jitter_hint')],
    ['reconnect_quiet_minutes', t('rf_quiet'), t('rf_quiet_hint')],
    ['cold_factor', t('rf_cold'), t('rf_cold_hint')],
  ]],
  [t('rf_brakes'), [
    ['low_reply_rate', t('rf_low_reply'), t('rf_low_reply_hint')],
    ['reply_min_sends', t('rf_reply_min'), ''],
    ['stuck_hours', t('rf_stuck_hours'), ''],
    ['stuck_min', t('rf_stuck_min'), t('rf_stuck_min_hint')],
    ['stuck_ratio', t('rf_stuck_ratio'), ''],
    ['optout_day_limit', t('rf_optout'), t('rf_optout_hint')],
    ['disconnect_red_minutes', t('rf_disconnect'), ''],
    ['fail_limit', t('rf_fail'), ''],
    ['global_red_accounts', t('rf_global'), ''],
  ]],
]

async function renderSettings() {
  const s = await api('GET', '/api/settings')
  const b = await api('GET', '/api/backups')
  const zones = ['America/New_York', 'America/Chicago', 'America/Denver', 'America/Los_Angeles', 'America/Toronto',
    'America/Vancouver', 'Europe/London', 'Australia/Sydney', 'Australia/Melbourne', 'Australia/Brisbane', 'Australia/Perth', 'UTC']
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('set_title')}</h1></div>
    <p class="muted">${th('set_intro')}</p>
    <details class="adv"><summary>${th('set_safety')}</summary>
    <div class="card"><h2>${th('set_hours')}</h2>
      <p class="small muted">${th('set_hours_text')}</p>
      <div class="tw"><table><thead><tr><th>${th('set_col_country')}</th><th>${th('set_col_start')}</th><th>${th('set_col_end')}</th><th>${th('set_col_zone')}</th></tr></thead><tbody>
      ${COUNTRIES.map((k) => { const w = s.windows[k] || { start: '', end: '', tz: '' }; return `<tr><td><b>${k}</b></td>
        <td><input type="text" data-w="${k}:start" value="${esc(w.start)}" placeholder="13:00" style="width:90px"></td>
        <td><input type="text" data-w="${k}:end" value="${esc(w.end)}" placeholder="16:00" style="width:90px"></td>
        <td><select data-w="${k}:tz">${[...new Set([w.tz, ...zones])].filter(Boolean).map((z) => `<option ${z === w.tz ? 'selected' : ''}>${esc(z)}</option>`).join('')}</select></td></tr>` }).join('')}
      </tbody></table></div>
      <h3>${th('set_days')}</h3>
      <div class="row">${DAYS.map((d, i) => `<label class="check"><input type="checkbox" data-day="${i}" ${s.send_days.includes(i) ? 'checked' : ''}> ${d}</label>`).join('')}</div>
      <div class="row" style="margin-top:12px"><button class="btn primary" id="save-win">${th('set_save_hours')}</button></div></div>

    <div class="card"><h2>${th('set_plan')}</h2>
      <p class="small muted">${th('set_plan_text')}</p>
      <div class="tw"><table><thead><tr><th>${th('set_col_from_day')}</th><th>${th('set_col_cap')}</th><th></th></tr></thead><tbody id="warm">
        ${s.risk.warmup.map((r) => warmRow(r)).join('')}</tbody></table></div>
      <div class="row" style="margin-top:8px"><button class="btn small" id="add-warm">${th('btn_add_step')}</button></div>
      <label class="check" style="margin-top:12px"><input type="checkbox" id="rest_day" ${s.risk.rest_day ? 'checked' : ''}> ${th('set_rest_day')}</label>
      <label class="check" style="margin-top:6px"><input type="checkbox" id="read_receipts" ${s.risk.send_read_receipts ? 'checked' : ''}> ${th('set_read_receipts')}</label>
      <label class="check" style="margin-top:6px"><input type="checkbox" id="require_proxy" ${s.risk.require_proxy ? 'checked' : ''}> ${th('set_require_proxy')}</label>
      ${RISK_FIELDS.map(([title, fields]) => `<h3>${title}</h3><div class="form-grid">${fields.map(([k, l, h]) => `
        <label class="f">${esc(l)}${h ? `<span class="hint">${esc(h)}</span>` : ''}<input type="number" step="any" data-risk="${k}" value="${s.risk[k]}"></label>`).join('')}</div>`).join('')}
      <div class="row" style="margin-top:14px"><button class="btn primary" id="save-risk">${th('set_save_plan')}</button></div></div>

    <div class="card"><h2>${th('set_words')}</h2>
      <div class="form-grid">
        <label class="f">${th('set_stop_words')}<span class="hint">${th('set_stop_words_hint')}</span><textarea rows="7" id="w-opt">${esc(s.opt_out_words.join('\n'))}</textarea></label>
        <label class="f">${th('set_stop_phrases')}<span class="hint">${th('set_stop_phrases_hint')}</span><textarea rows="7" id="w-phr">${esc(s.opt_out_phrases.join('\n'))}</textarea></label>
        <label class="f">${th('set_complaints')}<span class="hint">${th('set_complaints_hint')}</span><textarea rows="7" id="w-neg">${esc(s.negative_words.join('\n'))}</textarea></label></div>
      <div class="row" style="margin-top:12px"><button class="btn primary" id="save-words">${th('set_save_words')}</button></div></div>

    </details>
    <div class="grid g2" id="alerts-backups">
      <div class="card"><h2>${th('set_alerts')}</h2>
        <p class="small muted">${th('set_alerts_text')}</p>
        <div class="stack">
          <label class="f">${th('set_tg_token')}<span class="hint">${s.alerts.telegram_token_set ? th('set_tg_token_saved') : th('set_tg_token_hint')}</span><input type="password" id="tg-token" autocomplete="off"></label>
          <label class="f">${th('set_tg_chat')}<input type="text" id="tg-chat" value="${esc(s.alerts.telegram_chat)}"></label>
          <label class="f">${th('set_ntfy')}<span class="hint">${th('set_ntfy_hint')}</span><input type="url" id="push" value="${esc(s.alerts.push_url)}"></label>
          <label class="check"><input type="checkbox" id="msg-alerts" ${s.alerts.messages ? 'checked' : ''}> ${th('set_msg_alerts')}</label></div>
        <div class="row" style="margin-top:12px"><button class="btn primary" id="save-alerts">${th('btn_save')}</button><button class="btn" id="test-alerts">${th('set_send_test')}</button></div></div>
      <div class="card"><h2>${th('set_backups')}</h2>
        <p class="small muted">${th('set_backups_text', { last: b.last ? when(b.last) : th('set_never'), dir: esc(b.dir) })}</p>
        ${b.items.slice(0, 6).map((i) => `<div class="small row"><span class="mono grow">${esc(i.name)}</span><span class="muted">${i.size_kb} KB</span></div>`).join('') || `<p class="small muted">${th('set_no_backups')}</p>`}
        <div class="row" style="margin-top:12px"><button class="btn" id="backup">${th('set_backup_now')}</button></div></div>
    </div>
    <div class="card" id="team"><h2>${th('team_title')}</h2><p class="small muted">${th('set_loading')}</p></div>
    <div class="card"><h2>${th('set_mode')}</h2><p class="small muted">${th('set_mode_now')} <b>${s.dry_run ? th('set_mode_test') : th('set_mode_live')}</b>${s.enabled ? '' : ` · <b>${th('set_mode_disabled')}</b>`}.
      ${th('set_mode_change')}</p></div>`

  $('#save-win').addEventListener('click', (e) => {
    const windows = {}
    $$('[data-w]').forEach((i) => { const [k, f] = i.dataset.w.split(':'); (windows[k] ||= {})[f] = i.value.trim() })
    const send_days = $$('[data-day]').filter((i) => i.checked).map((i) => Number(i.dataset.day))
    act(e.target, () => api('POST', '/api/settings', { windows, send_days }), t('set_hours_saved'))
  })
  $('#add-warm').addEventListener('click', () => $('#warm').insertAdjacentHTML('beforeend', warmRow({ from_day: '', cap: '' })))
  $('#warm').addEventListener('click', (e) => e.target.matches('[data-rmw]') && e.target.closest('tr').remove())
  $('#save-risk').addEventListener('click', (e) => {
    const risk = { rest_day: $('#rest_day').checked, send_read_receipts: $('#read_receipts').checked, require_proxy: $('#require_proxy').checked, warmup: $$('#warm tr').map((tr) => ({ from_day: Number($('[data-f]', tr).value), cap: Number($('[data-c]', tr).value) })) }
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
    <div class="form-grid" style="margin-top:10px"><label class="f">${th('team_name')}<input type="text" id="u-name" maxlength="32" autocomplete="off"></label>
      <label class="f">${th('team_password')}<span class="hint">${th('team_password_hint')}</span><input type="password" id="u-pw" autocomplete="new-password"></label>
      <label class="f">${th('team_role')}<select id="u-role"><option value="agent">${th('team_role_inbox')}</option><option value="admin">${th('team_role_admin')}</option></select></label></div>
    <div class="row" style="margin-top:10px"><button class="btn primary" id="u-add">${th('team_add')}</button></div>`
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
const warmRow = (r) => `<tr><td><input type="number" min="1" data-f value="${r.from_day}" style="width:100px"></td>
  <td><input type="number" min="1" data-c value="${r.cap}" style="width:100px"></td>
  <td><button class="btn ghost small" data-rmw>${th('btn_remove')}</button></td></tr>`

// ---------- start ----------
applyTexts()
document.title = t('app_name')
refreshFoot().then(route)
