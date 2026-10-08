// Dashboard page: key numbers, responses over time, countries, funnel, busiest hours, who is waiting.
// Loaded before app.js; uses its helpers ($, api, th, t, esc, banners ...) when the page is drawn.
// All words are in texts.js (dash_*). Charts are plain SVG/HTML, no library.

const DASH_RANGES = [['7', 'dash_r7'], ['30', 'dash_r30'], ['90', 'dash_r90'], ['all', 'dash_rall']]
const DASH_DAYS = ['dash_mon', 'dash_tue', 'dash_wed', 'dash_thu', 'dash_fri', 'dash_sat', 'dash_sun']
const dashStore = {
  get(key, fallback) { try { return localStorage.getItem(key) || fallback } catch { return fallback } },
  set(key, value) { try { localStorage.setItem(key, value) } catch { /* private window: the choice just is not kept */ } },
}
let dashRange = dashStore.get('dash-range', 'all')
let dashAccount = dashStore.get('dash-account', '')
let dashDraw = [] // redraw functions of the charts on the open page (window resize)
let dashCountriesOpen = false

const fmtN = (n) => Number(n || 0).toLocaleString()

function durText(min) {
  if (min === null || min === undefined) return '—'
  if (min < 1) return t('dash_dur_sec', { n: Math.max(1, Math.round(min * 60)) })
  if (min < 60) return t('dash_dur_min', { n: Math.round(min) })
  if (min < 1440) {
    const h = Math.floor(min / 60), m = Math.round(min % 60)
    return m ? t('dash_dur_hm', { h, m }) : t('dash_dur_h', { h })
  }
  const d = Math.floor(min / 1440), h = Math.round((min % 1440) / 60)
  return h ? t('dash_dur_dh', { d, h }) : t('dash_dur_d', { d })
}

function dayLabelShort(iso, weekly = false) {
  const text = new Date(`${iso}T00:00:00`).toLocaleDateString([], { day: 'numeric', month: 'short' })
  return weekly ? t('dash_week_of', { date: text }) : text
}

// ---------- tooltip (one for all charts; text only, never HTML) ----------
const dashTip = (() => {
  let el = null
  const make = () => {
    el = document.createElement('div')
    el.className = 'dash-tip'
    el.setAttribute('role', 'status')
    el.hidden = true
    document.body.append(el)
  }
  return {
    show(x, y, title, rows) {
      if (!el) make()
      el.replaceChildren()
      const head = document.createElement('div')
      head.className = 'tip-title'
      head.textContent = title
      el.append(head)
      for (const r of rows) {
        const line = document.createElement('div')
        line.className = 'tip-row'
        const key = document.createElement('i') // the line key; empty (same width) for rows without one, so values line up
        if (r.color) key.style.background = r.color
        line.append(key)
        const value = document.createElement('b')
        value.textContent = r.value
        const name = document.createElement('span')
        name.textContent = r.name
        line.append(value, name)
        el.append(line)
      }
      el.hidden = false
      const w = el.offsetWidth, h = el.offsetHeight
      el.style.left = `${Math.max(8, Math.min(window.innerWidth - w - 8, x + 14))}px`
      el.style.top = `${Math.max(8, Math.min(window.innerHeight - h - 8, y - h - 10))}px`
    },
    hide() { if (el) el.hidden = true },
  }
})()

// ---------- small pieces ----------
function niceStep(max) {
  const raw = Math.max(1, max) / 4
  const pow = 10 ** Math.floor(Math.log10(raw))
  const f = raw / pow
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * pow
}

function spark(values) {
  const v = values.slice(-14)
  if (v.length < 2 || Math.max(...v) === 0) return ''
  const w = 84, h = 28, max = Math.max(...v)
  const pts = v.map((x, i) => [(i / (v.length - 1)) * (w - 8) + 4, h - 4 - (x / max) * (h - 10)])
  const last = pts[pts.length - 1]
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" aria-hidden="true">
    <polyline points="${pts.map((p) => p.join(',')).join(' ')}" fill="none" stroke="var(--fg-3)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
    <circle cx="${last[0]}" cy="${last[1]}" r="4" fill="var(--dash-s1)" stroke="var(--surface)" stroke-width="2"/></svg>`
}

// Change against the period before, as a small chip. The comparison is in the chip's hover text.
function deltaHtml(cur, prev, upIsGood, days) {
  if (prev === null || prev === undefined || cur === null || cur === undefined) return ''
  const vs = esc(t('dash_vs_prev', { days }))
  if (!prev && !cur) return ''
  if (!prev) return `<span class="chip-delta ${upIsGood ? 'good' : 'bad'}" title="${vs}">▲ ${th('dash_new')}<span class="sr-only"> ${vs}</span></span>`
  const pct = Math.round((100 * (cur - prev)) / prev)
  if (!pct) return `<span class="chip-delta flat" title="${vs}">0%<span class="sr-only"> ${vs}</span></span>`
  const up = pct > 0
  return `<span class="chip-delta ${up === upIsGood ? 'good' : 'bad'}" title="${vs}">${up ? '▲' : '▼'} ${Math.abs(pct)}%<span class="sr-only"> ${vs}</span></span>`
}

const DASH_ICONS = {
  people: '<path d="M16 19v-1.5a3.5 3.5 0 0 0-3.5-3.5h-5A3.5 3.5 0 0 0 4 17.5V19"/><circle cx="10" cy="7.5" r="3.5"/><path d="M20 19v-1.5a3.5 3.5 0 0 0-2.5-3.35M15.5 4.2a3.5 3.5 0 0 1 0 6.6"/>',
  rate: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7v5l3 2"/>',
  sent: '<path d="m21 3-9.5 9.5M21 3l-6.5 18-3-8.5L3 9.5z"/>',
  optout: '<circle cx="12" cy="12" r="8.5"/><path d="m6 6 12 12"/>',
}
function tile(icon, label, value, delta = '', extra = '', hint = '') {
  return `<div class="kpi"${hint ? ` title="${esc(hint)}"` : ''}><div class="kpi-top"><span class="kpi-icon"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${DASH_ICONS[icon]}</svg></span>
    <span class="kpi-label">${esc(label)}</span></div>
    <div class="kpi-main"><b class="kpi-value">${value}</b>${extra}</div><div class="kpi-delta">${delta}</div></div>`
}

// Monotone cubic curve (Fritsch-Carlson): smooth, passes through every point, never overshoots or dips below 0.
function smoothPath(pts) {
  const n = pts.length
  if (n < 3) return pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ')
  const dx = [], m = []
  for (let i = 0; i < n - 1; i++) { dx.push(pts[i + 1][0] - pts[i][0]); m.push((pts[i + 1][1] - pts[i][1]) / dx[i]) }
  const tan = [m[0]]
  for (let i = 1; i < n - 1; i++) tan.push(m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2)
  tan.push(m[n - 2])
  for (let i = 0; i < n - 1; i++) {
    if (!m[i]) { tan[i] = 0; tan[i + 1] = 0; continue }
    const a = tan[i] / m[i], b = tan[i + 1] / m[i], h = a * a + b * b
    if (h > 9) { const k = 3 / Math.sqrt(h); tan[i] = k * a * m[i]; tan[i + 1] = k * b * m[i] }
  }
  let path = `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}`
  for (let i = 0; i < n - 1; i++) {
    const [x0, y0] = pts[i], [x1, y1] = pts[i + 1], third = dx[i] / 3
    path += ` C${(x0 + third).toFixed(1)},${(y0 + tan[i] * third).toFixed(1)} ${(x1 - third).toFixed(1)},${(y1 - tan[i + 1] * third).toFixed(1)} ${x1.toFixed(1)},${y1.toFixed(1)}`
  }
  return path
}

function responsesChart(box, d) {
  const pts = d.series
  const hasSent = pts.some((p) => p.sent > 0)
  const weekly = d.bucket === 'week'
  const W = Math.max(260, box.clientWidth), H = 220
  const m = { l: 34, r: 12, t: 10, b: 28 }
  const pw = W - m.l - m.r, ph = H - m.t - m.b
  const maxV = Math.max(1, ...pts.map((p) => Math.max(p.people, hasSent ? p.sent : 0)))
  const step = niceStep(maxV)
  const top = Math.max(step, Math.ceil(maxV / step) * step)
  const x = (i) => (pts.length === 1 ? m.l + pw / 2 : m.l + (i * pw) / (pts.length - 1))
  const y = (v) => m.t + ph - (v / top) * ph
  const line = (key) => smoothPath(pts.map((p, i) => [x(i), y(p[key])]))
  const ticks = []
  for (let v = 0; v <= top; v += step) ticks.push(v)
  const every = Math.max(1, Math.ceil(pts.length / Math.max(2, Math.floor(pw / 86))))
  const anchor = (cx) => (cx - m.l < 24 ? 'start' : W - m.r - cx < 24 ? 'end' : 'middle') // edge labels stay inside
  const xl = pts.map((p, i) => (i % every === 0 ? `<text x="${x(i)}" y="${H - 8}" text-anchor="${anchor(x(i))}" class="ax">${esc(dayLabelShort(p.day, false))}</text>` : '')).join('')
  const area = `${line('people')} L${x(pts.length - 1).toFixed(1)},${y(0)} L${x(0).toFixed(1)},${y(0)} Z`
  const endDot = (key, color) => `<circle cx="${x(pts.length - 1)}" cy="${y(pts[pts.length - 1][key])}" r="4" fill="${color}" stroke="var(--surface)" stroke-width="2"/>`
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" tabindex="0"
      aria-label="${esc(t('dash_chart_label', { from: dayLabelShort(pts[0].day), to: dayLabelShort(pts[pts.length - 1].day, false) }))}">
    ${ticks.map((v) => `<line x1="${m.l}" x2="${W - m.r}" y1="${y(v)}" y2="${y(v)}" class="grid"/><text x="${m.l - 8}" y="${y(v) + 4}" text-anchor="end" class="ax">${fmtN(v)}</text>`).join('')}
    ${xl}
    <defs><linearGradient id="dash-fade" x1="0" y1="0" x2="0" y2="1"><stop offset="0" style="stop-color:var(--dash-s1);stop-opacity:.22"/><stop offset="1" style="stop-color:var(--dash-s1);stop-opacity:0"/></linearGradient></defs>
    <path d="${area}" fill="url(#dash-fade)"/>
    <path d="${line('people')}" fill="none" stroke="var(--dash-s1)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>
    ${hasSent ? `<path d="${line('sent')}" fill="none" stroke="var(--dash-s2)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>${endDot('sent', 'var(--dash-s2)')}` : ''}
    ${endDot('people', 'var(--dash-s1)')}
    <g class="cross" hidden><line y1="${m.t}" y2="${m.t + ph}" class="cross-line"/>
      <circle r="4" class="m-people" fill="var(--dash-s1)" stroke="var(--surface)" stroke-width="2"/>${hasSent ? '<circle r="4" class="m-sent" fill="var(--dash-s2)" stroke="var(--surface)" stroke-width="2"/>' : ''}</g>
    <rect class="hit" x="${m.l}" y="${m.t}" width="${pw}" height="${ph}" fill="transparent"/></svg>`
  const svg = box.firstElementChild
  const cross = svg.querySelector('.cross')
  let index = pts.length - 1
  const at = (i, clientX, clientY) => {
    index = Math.max(0, Math.min(pts.length - 1, i))
    const p = pts[index], cx = x(index)
    cross.hidden = false
    cross.querySelector('.cross-line').setAttribute('x1', cx)
    cross.querySelector('.cross-line').setAttribute('x2', cx)
    const mp = cross.querySelector('.m-people')
    mp.setAttribute('cx', cx); mp.setAttribute('cy', y(p.people))
    const ms = cross.querySelector('.m-sent')
    if (ms) { ms.setAttribute('cx', cx); ms.setAttribute('cy', y(p.sent)) }
    const r = svg.getBoundingClientRect()
    const rows = [{ color: 'var(--dash-s1)', value: fmtN(p.people), name: t('dash_people_replied') }]
    if (hasSent) rows.push({ color: 'var(--dash-s2)', value: fmtN(p.sent), name: t('dash_msgs_sent') })
    rows.push({ color: '', value: fmtN(p.inbound), name: t('dash_msgs_received') })
    dashTip.show(clientX ?? r.left + cx, clientY ?? r.top + y(p.people), dayLabelShort(p.day, weekly), rows)
  }
  const hit = svg.querySelector('.hit')
  const move = (e) => {
    const r = svg.getBoundingClientRect()
    at(Math.round(((e.clientX - r.left - m.l) / pw) * (pts.length - 1)), e.clientX, e.clientY)
  }
  hit.addEventListener('pointermove', move)
  hit.addEventListener('pointerdown', move)
  hit.addEventListener('pointerleave', () => { cross.hidden = true; dashTip.hide() })
  svg.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowLeft') { e.preventDefault(); at(index - 1) } else if (e.key === 'ArrowRight') { e.preventDefault(); at(index + 1) }
  })
  svg.addEventListener('focus', () => at(index))
  svg.addEventListener('blur', () => { cross.hidden = true; dashTip.hide() })
}

function seriesTable(d) {
  const hasSent = d.series.some((p) => p.sent > 0)
  return `<div class="tw"><table><thead><tr><th>${th('dash_col_date')}</th><th class="num">${th('dash_people_replied')}</th>
    <th class="num">${th('dash_msgs_received')}</th>${hasSent ? `<th class="num">${th('dash_msgs_sent')}</th>` : ''}</tr></thead><tbody>
    ${[...d.series].reverse().map((p) => `<tr><td>${esc(dayLabelShort(p.day, d.bucket === 'week'))}</td><td class="num">${fmtN(p.people)}</td>
      <td class="num">${fmtN(p.inbound)}</td>${hasSent ? `<td class="num">${fmtN(p.sent)}</td>` : ''}</tr>`).join('')}</tbody></table></div>`
}

// ---------- countries ----------
function countriesCard(d) {
  const rows = d.countries
  if (!rows.length) return `<p class="muted">${th('dash_countries_none')}</p>`
  const max = Math.max(1, ...rows.map((r) => r.people))
  const shown = dashCountriesOpen ? rows : rows.slice(0, 6)
  const showRate = rows.some((r) => r.reply_rate !== null)
  return `<div class="clist${dashCountriesOpen ? ' scroll' : ''}"><div class="crow head" aria-hidden="true"><span></span><span></span><span></span><span>${th('dash_col_people')}</span><span title="${esc(t('dash_rate_hint_col'))}">${showRate ? th('dash_col_rate') : ''}</span></div>${shown.map((r) => `<a class="crow" href="#/contacts/${encodeURIComponent(r.country)}" title="${esc(t('dash_country_hint', { n: fmtN(r.inbound) }))}">
      <span class="ctry-code">${esc(r.country)}</span><span class="crow-name">${esc(r.name)}</span>
      <span class="crow-bar"><i style="width:${Math.max(r.people ? 4 : 0, (100 * r.people) / max)}%"></i></span>
      <b class="crow-n">${fmtN(r.people)}</b>${r.reply_rate !== null ? `<span class="crow-rate">${r.reply_rate}%</span>` : ''}</a>`).join('')}</div>
    ${rows.length > 6 ? `<button type="button" class="btn small ghost" id="ctry-more">${dashCountriesOpen ? th('dash_show_less') : th('dash_show_all', { n: rows.length })}</button>` : ''}`
}

function funnelCard(d) {
  const f = d.funnel
  const stages = [['dash_f_contacted', f.contacted], ['dash_f_delivered', f.delivered], ['dash_f_read', f.read], ['dash_f_replied', f.replied]]
  return `<div class="funnel">${stages.map(([key, n], i) => `<div class="f-row"><span class="f-label">${th(key)}</span>
    <span class="f-track"><i style="width:${Math.max(n ? 2 : 0, (100 * n) / f.contacted)}%;background:var(--dash-f${i + 1})"></i></span>
    <span class="f-val"><b>${fmtN(n)}</b><small>${Math.round((100 * n) / f.contacted)}%</small></span></div>`).join('')}</div>`
}

function heatScale() {
  return `<span class="heat-scale small muted">${th('dash_less')} ${[0, 1, 2, 3, 4, 5].map((l) => `<i class="hc l${l}"></i>`).join('')} ${th('dash_more')}</span>`
}

function heatCard(d) {
  const max = Math.max(...d.heat.flat())
  if (!max) return `<p class="muted">${th('dash_heat_none')}</p>`
  const level = (n) => (!n ? 0 : Math.min(5, 1 + Math.floor((4 * n) / max)))
  const hour = (h) => new Date(2000, 0, 1, h).toLocaleTimeString([], { hour: 'numeric' })
  return `<div class="heat" role="img" aria-label="${esc(t('dash_heat_label'))}">
    <div class="heat-hours"><span></span>${[0, 6, 12, 18].map((h) => `<span style="grid-column:${h + 2} / span 6">${esc(hour(h))}</span>`).join('')}</div>
    ${d.heat.map((r, di) => `<div class="heat-row"><span class="heat-day">${th(DASH_DAYS[di])}</span>${r.map((n, h) =>
    `<i class="hc l${level(n)}" tabindex="0" data-d="${di}" data-h="${h}" data-n="${n}"></i>`).join('')}</div>`).join('')}</div>`
}

function bindHeat(root) {
  const show = (cell, x, y) => {
    const n = Number(cell.dataset.n)
    const hour = new Date(2000, 0, 1, Number(cell.dataset.h)).toLocaleTimeString([], { hour: 'numeric' })
    dashTip.show(x, y, `${t(DASH_DAYS[Number(cell.dataset.d)])}, ${hour}`, [{ color: '', value: fmtN(n), name: t('dash_msgs_received') }])
  }
  $$('.hc[data-n]', root).forEach((cell) => {
    cell.addEventListener('pointermove', (e) => show(cell, e.clientX, e.clientY))
    cell.addEventListener('pointerleave', () => dashTip.hide())
    cell.addEventListener('focus', () => { const r = cell.getBoundingClientRect(); show(cell, r.left + r.width / 2, r.top) })
    cell.addEventListener('blur', () => dashTip.hide())
  })
}

// ---------- waiting for you ----------
function waitingCard(d) {
  if (!d.waiting.length) return `<div class="caught-up"><svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>
    <b>${th('dash_waiting_none')}</b></div>`
  return `<div class="wait-list">${d.waiting.map((w) => `<a class="wait" href="#/inbox/${encodeURIComponent(w.phone)}">
    ${avatarHtml(w.phone, w.name || w.phone, 36)}<span class="wait-body"><b>${esc(w.name || w.phone)}</b>
    <span class="small muted wait-text">${esc(waPlain(w.text))}</span></span>
    <span class="small wait-time ${w.minutes >= 720 ? 'late' : 'muted'}">${esc(durText(w.minutes))}</span></a>`).join('')}</div>`
}

// The state of the whole system in one row: what a person selling with this app looks at first.
function statusStrip(o) {
  const online = o.accounts.filter((a) => a.mode !== 'retired')
  const capNow = online.filter((a) => a.conn_state === 'connected').reduce((n, a) => n + (a.cap_today || 0), 0)
  const cell = (label, value, extra = '') => `<div class="dstat"><span class="small muted">${esc(label)}</span><b>${value}</b>${extra}</div>`
  const mode = o.dry_run
    ? `<span class="pill warn" title="${esc(t('dash_st_test_why'))}">${th('dash_st_test')}</span>`
    : `<span class="pill ok">${th('dash_st_live')}</span>`
  const sending = o.kill_switch ? `<span class="pill bad">${th('acc_st_stopped')}</span>`
    : o.worker?.running ? `<span class="pill ok">${th('dash_st_running')}</span>` : `<span class="pill plain">${th('dash_st_idle')}</span>`
  return `<div class="dstatus" role="group" aria-label="${esc(t('ov_title'))}">
    ${cell(t('dash_st_mode'), mode)}
    ${cell(t('dash_st_sending'), sending)}
    ${cell(t('dash_st_numbers'), `${fmtN(o.connected)} / ${fmtN(online.length)}`)}
    ${cell(t('dash_st_today'), `${fmtN(o.sent_24h)}${capNow ? `<span class="muted small"> / ${fmtN(capNow)}</span>` : ''}`)}
    ${cell(t('dash_st_replies'), fmtN(o.replies_24h))}
    ${cell(t('dash_st_unread'), o.unread ? `<a href="#/inbox">${fmtN(o.unread)}</a>` : '0')}
    ${o.history?.total && o.history.done < o.history.total ? cell(t('dash_st_history'), `${fmtN(o.history.done)} / ${fmtN(o.history.total)}`, `<span class="small muted">${th('dash_st_history_hint')}</span>`) : ''}
    ${cell(t('dash_st_backup'), o.last_backup_at ? esc(ago(o.last_backup_at)) : `<span class="muted">${th('dash_st_backup_none')}</span>`)}
  </div>`
}

function quickActions(o) {
  return `<div class="dash-actions">
    <a class="btn primary" href="#/campaigns">${th('dash_qa_campaign')}</a>
    <a class="btn" href="#/accounts">${th('dash_qa_number')}</a>
    <a class="btn" href="#/inbox">${th('dash_qa_inbox')}${o.unread ? ` <span class="count-badge">${fmtN(o.unread)}</span>` : ''}</a>
    <a class="btn" href="#/contacts">${th('dash_qa_contacts')}</a>
  </div>`
}

// Delivery and service quality for the chosen period, from numbers the dashboard already has.
function qualityStrip(d) {
  const f = d.funnel, k = d.kpi
  const share = (n) => (f && f.contacted ? `${Math.round((100 * n) / f.contacted)}%` : '—')
  const of = (n) => (f && f.contacted ? esc(t('dash_q_of', { x: fmtN(n), y: fmtN(f.contacted) })) : '')
  const cell = (label, value, sub = '', hint = '') => `<div class="dstat"${hint ? ` title="${esc(hint)}"` : ''}><span class="small muted">${esc(label)}</span><b>${value}</b><span class="small muted">${sub}</span></div>`
  return `<div class="dstatus quality">
    ${cell(t('dash_q_delivered'), share(f?.delivered), of(f?.delivered))}
    ${cell(t('dash_q_read'), share(f?.read), of(f?.read))}
    ${cell(t('dash_q_reply_time'), esc(durText(k.our_reply_minutes)), '', t('dash_q_reply_time_hint'))}
    ${cell(t('dash_q_optout'), k.contacted ? `${Math.round((100 * k.optouts) / Math.max(1, k.contacted))}%` : '—', k.contacted ? esc(t('dash_q_of', { x: fmtN(k.optouts), y: fmtN(k.contacted) })) : '')}
  </div>`
}

// Each number: how it is doing, how much it sent in the last 24 h against its limit, and when it sends next.
function numbersCard(o, d) {
  const rows = o.accounts.filter((a) => a.mode !== 'retired')
  if (!rows.length) return ''
  const stat = Object.fromEntries((d.accounts || []).map((a) => [a.id, a]))
  const body = `<div class="tw"><table class="dtable">
    <thead><tr><th>${th('dash_nums_col_number')}</th><th>${th('dash_nums_col_state')}</th><th>${th('dash_nums_col_today')}</th>
      <th class="num">${th('dash_nums_col_replies')}</th><th class="num">${th('dash_nums_col_sent')}</th><th>${th('dash_nums_col_next')}</th></tr></thead>
    <tbody>${rows.map((a) => {
    const cap = a.cap_today || 0, used = a.sent_24h || 0, pct = cap ? Math.min(100, Math.round((100 * used) / cap)) : 0
    const s = stat[a.id] || {}
    return `<tr><td data-label="${esc(t('dash_nums_col_number'))}"><a href="#/accounts"><b>${esc(a.phone || a.label)}</b></a><div class="small muted">${esc(a.label)}${a.country_name ? ` · ${esc(a.country_name)}` : ''}</div></td>
      <td data-label="${esc(t('dash_nums_col_state'))}">${accountPill(a)}</td>
      <td data-label="${esc(t('dash_nums_col_today'))}"><div class="bar${pct >= 90 ? ' warn' : ''}"><i style="width:${pct}%"></i></div><span class="small muted">${fmtN(used)} / ${fmtN(cap)}</span></td>
      <td class="num" data-label="${esc(t('dash_nums_col_replies'))}">${fmtN(s.people)}</td><td class="num" data-label="${esc(t('dash_nums_col_sent'))}">${fmtN(s.sent)}</td>
      <td class="small" data-label="${esc(t('dash_nums_col_next'))}">${a.next_at ? esc(clock(a.next_at)) : th('dash_nums_none_next')}</td></tr>`
  }).join('')}</tbody></table></div>`
  return `<div class="card dcard"><div class="dcard-head"><h2>${th('dash_nums_title')}</h2></div>${body}</div>`
}

function campaignsCard(d) {
  const rows = d.campaigns || []
  const body = rows.length ? `<div class="tw"><table class="dtable">
    <thead><tr><th>${th('dash_camps_col_name')}</th><th>${th('dash_camps_col_state')}</th><th class="num">${th('dash_camps_col_leads')}</th>
      <th class="num">${th('dash_camps_col_contacted')}</th><th class="num">${th('dash_camps_col_replied')}</th><th class="num">${th('dash_camps_col_rate')}</th></tr></thead>
    <tbody>${rows.map((c) => `<tr><td data-label="${esc(t('dash_camps_col_name'))}"><a href="#/campaigns"><b>${esc(c.name)}</b></a></td>
      <td data-label="${esc(t('dash_camps_col_state'))}"><span class="pill ${c.active ? 'ok' : 'plain'}">${th(c.active ? 'dash_camps_running' : 'dash_camps_stopped')}</span></td>
      <td class="num" data-label="${esc(t('dash_camps_col_leads'))}">${fmtN(c.leads)}</td><td class="num" data-label="${esc(t('dash_camps_col_contacted'))}">${fmtN(c.contacted)}</td>
      <td class="num" data-label="${esc(t('dash_camps_col_replied'))}">${fmtN(c.replied)}</td>
      <td class="num" data-label="${esc(t('dash_camps_col_rate'))}">${c.reply_rate === null ? '—' : `${c.reply_rate}%`}</td></tr>`).join('')}</tbody></table></div>`
    : `<p class="muted">${th('dash_camps_none')}</p>`
  return `<div class="card dcard"><div class="dcard-head"><h2>${th('dash_camps_title')}</h2></div>${body}</div>`
}

function nextStepCard(o) {
  const linked = o.accounts.filter((a) => a.linked_at).length
  const running = o.campaigns.filter((c) => c.active)
  // [done, title, explanation, button label, link]
  const steps = [
    [o.gateway.gateway_ok, t('step1_title'), t('step1_text'), '', ''],
    [o.accounts.length > 0, t('step2_title'), t('step2_text'), t('step2_button'), '#/accounts'],
    [linked > 0, t('step3_title'), t('step3_text'), t('step3_button'), '#/accounts'],
    [o.accounts.some((a) => a.has_limit), t('step4_title'), t('step4_text'), t('step4_button'), '#/accounts'],
    [o.campaigns.length > 0, t('step5_title'), t('step5_text'), t('step5_button'), '#/campaigns'],
    [running.length > 0, t('step6_title'), t('step6_text'), t('step6_button'), '#/campaigns'],
    [!o.dry_run, t('step7_title'), t('step7_text'), '', ''],
  ]
  const i = steps.findIndex(([done]) => !done)
  if (i === -1 || i === 0) return '' // step 1 (service down) is already shown in the red banner
  return `<div class="card next"><span class="num">${i + 1}</span>
    <div class="grow"><div class="small muted">${th('ov_next_step', { n: i + 1, total: steps.length })}</div>
      <b style="font-size:16px">${esc(steps[i][1])}</b><div class="small muted">${esc(steps[i][2])}</div></div>
    ${steps[i][4] ? `<a class="btn primary" href="${steps[i][4]}">${esc(steps[i][3])}</a>` : ''}</div>`
}

// ---------- the page ----------
async function renderOverview() {
  const query = new URLSearchParams({ range: dashRange })
  if (dashAccount) query.set('account', dashAccount)
  let o, d
  try {
    [o, d] = await Promise.all([api('GET', '/api/overview'), api('GET', `/api/stats?${query}`)])
  } catch (err) {
    if (!dashAccount) throw err
    dashAccount = '' // the number was removed: show all numbers
    dashStore.set('dash-account', '')
    return renderOverview()
  }
  refreshFoot()
  const k = d.kpi, days = Number(d.range) || 0
  const empty = !d.has_inbound && !d.has_sends
  const hasSent = d.series.some((p) => p.sent > 0)
  const card = (title, body, extra = '') => `<div class="card dcard"><div class="dcard-head"><h2>${title}</h2>${extra}</div>${body}</div>`
  view.innerHTML = `
    <div class="dash">
    <div class="page-head dash-head"><h1 class="grow">${th('ov_title')}</h1>
      <div class="seg" role="group" aria-label="${esc(t('dash_period_label'))}">${DASH_RANGES.map(([key, text]) => `<button type="button" class="seg-btn${dashRange === key ? ' on' : ''}" data-range="${key}" aria-pressed="${dashRange === key}">${th(text)}</button>`).join('')}</div>
      ${o.accounts.length > 1 ? `<label class="dash-select"><span class="sr-only">${th('dash_number_label')}</span><select id="dash-acc"><option value="">${th('dash_all_numbers')}</option>
        ${o.accounts.map((a) => `<option value="${esc(a.id)}"${dashAccount === a.id ? ' selected' : ''}>${esc(a.label)}</option>`).join('')}</select></label>` : ''}</div>
    ${banners(o)}
    ${nextStepCard(o)}
    ${statusStrip(o)}
    ${quickActions(o)}
    <div class="kpis">
      ${tile('people', t('dash_people_replied'), fmtN(k.people), deltaHtml(k.people, d.prev?.people, true, days), spark(d.series.map((p) => p.people)))}
      ${tile('rate', t('dash_reply_rate'), k.reply_rate === null ? '—' : `${k.reply_rate}%`, k.contacted ? deltaHtml(k.reply_rate, d.prev?.reply_rate ?? null, true, days) : '', '', k.contacted ? t('dash_x_of_y', { x: k.replied_of_contacted, y: k.contacted }) : t('dash_rate_hint'))}
      ${tile('sent', t('dash_msgs_sent'), fmtN(k.sent), deltaHtml(k.sent, d.prev?.sent, true, days), spark(d.series.map((p) => p.sent)))}
      ${tile('optout', t('dash_optouts'), fmtN(k.optouts), deltaHtml(k.optouts, d.prev?.optouts, false, days))}
    </div>
    ${qualityStrip(d)}
    ${empty ? `<div class="card empty"><h2>${th('dash_empty_title')}</h2></div>` : `
    <div class="dash-cols">
      <div class="dash-col">
        ${card(th('dash_chart_title'), `<div class="chart" id="series-chart"></div><div id="series-table" hidden>${seriesTable(d)}</div>`,
          `<div class="legend">${hasSent ? `<span><i style="background:var(--dash-s1)"></i>${th('dash_people_replied')}</span><span><i style="background:var(--dash-s2)"></i>${th('dash_msgs_sent')}</span>` : ''}</div>
          <button type="button" class="icon-btn small-icon" id="series-toggle" aria-pressed="false" aria-label="${esc(t('dash_table_view'))}" title="${esc(t('dash_table_view'))}"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/></svg></button>`)}
        ${card(th('dash_countries_title'), countriesCard(d))}
        ${d.funnel ? card(th('dash_funnel_title'), funnelCard(d)) : ''}
      </div>
      <div class="dash-col">
        ${card(`${th('dash_waiting_title')}${d.kpi.waiting ? ` <span class="count-badge">${fmtN(d.kpi.waiting)}</span>` : ''}`, waitingCard(d),
          d.kpi.waiting > d.waiting.length ? `<a class="small see-all" href="#/contacts" id="see-waiting">${th('dash_see_all')}</a>` : '')}
        ${card(th('dash_heat_title'), heatCard(d), heatScale())}
      </div>
    </div>`}
    ${numbersCard(o, d)}
    ${campaignsCard(d)}
    </div>`

  dashDraw = []
  const chart = $('#series-chart')
  if (chart) {
    const draw = () => responsesChart(chart, d)
    draw()
    dashDraw.push(draw)
    $('#series-toggle').addEventListener('click', (e) => {
      const on = $('#series-table').hidden
      $('#series-table').hidden = !on
      chart.hidden = on
      e.currentTarget.setAttribute('aria-pressed', String(on))
      if (!on) draw()
    })
  }
  bindHeat(view)
  $('#ctry-more')?.addEventListener('click', () => { dashCountriesOpen = !dashCountriesOpen; renderOverview() })
  $('#see-waiting')?.addEventListener('click', () => { contactsState.status = 'waiting'; contactsState.q = ''; contactsState.limit = 100 })
  $$('.seg-btn').forEach((b) => b.addEventListener('click', () => {
    dashRange = b.dataset.range
    dashStore.set('dash-range', dashRange)
    $('.dash')?.classList.add('loading')
    renderOverview()
  }))
  $('#dash-acc')?.addEventListener('change', (e) => {
    dashAccount = e.target.value
    dashStore.set('dash-account', dashAccount)
    $('.dash')?.classList.add('loading')
    renderOverview()
  })
  $('#kill-resume')?.addEventListener('click', async (e) => {
    await act(e.target, () => api('POST', '/api/kill', { on: false }), t('kill_resumed'))
    renderOverview()
  })
  every(15000, renderOverview)
}

let dashResizeTimer = null
window.addEventListener('resize', () => {
  clearTimeout(dashResizeTimer)
  dashResizeTimer = setTimeout(() => dashDraw.forEach((draw) => draw()), 120)
})
