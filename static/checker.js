// Checker page: load a file of numbers, see which are on WhatsApp, export the result. Words are in texts.js (chk_*).
// Loaded before app.js; uses its helpers ($, $$, api, act, th, t, esc, toast, view, every, fmtN) when the page is drawn.

const CHK_FILTERS = [['all', 'chk_f_all'], ['yes', 'chk_f_yes'], ['no', 'chk_f_no']]
const checkerState = { filter: 'all', last: null, numbers: [] } // numbers: the list loaded from files

const chkDownload = (name, text) => {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }))
  a.download = name
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}

async function renderChecker() {
  const first = await api('GET', '/api/checker')
  refreshFoot()
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('chk_title')}</h1></div>
    <div id="chk-down"></div>
    <div class="card chk-conn">
      <div class="dcard-head"><h2>${th('chk_conn_title')}</h2><span id="chk-pill"></span></div>
      <div id="chk-conn-body"></div>
      <div class="row" style="margin-top:14px"><button class="btn primary" id="chk-connect">${th('chk_connect')}</button>
        <button class="btn" id="chk-disconnect">${th('chk_disconnect')}</button><span class="grow"></span><span class="small muted" id="chk-idle"></span></div>
    </div>
    <div class="card">
      <div class="dcard-head"><h2>${th('chk_paste_title')}</h2><span class="small muted" id="chk-used"></span></div>
      <label class="drop chk-drop" for="chk-file" id="chk-drop"><span class="drop-title">${th('chk_file_pick')}</span><span class="small muted">${th('chk_file_types')}</span></label>
      <input type="file" id="chk-file" class="sr-only" accept=".csv,.tsv,.txt,.xlsx,.xls,.docx,.doc,text/csv,text/plain">
      <div class="row chk-ready" id="chk-ready" hidden><span class="grow" id="chk-ready-text"></span><button type="button" class="btn small ghost" id="chk-clear">${th('chk_clear')}</button></div>
      <p class="small" id="chk-file-note" hidden></p>
      <div class="row" style="margin-top:14px"><button class="btn primary" id="chk-go">${th('chk_go')}</button>
        <button class="btn" id="chk-stop" hidden>${th('chk_stop')}</button><span class="small muted" id="chk-hint"></span></div>
    </div>
    <div class="card" id="chk-results" hidden>
      <div class="dcard-head"><h2>${th('chk_results')}</h2><span class="small muted" id="chk-count"></span></div>
      <div class="chk-bar" id="chk-bar" hidden><i id="chk-bar-fill"></i></div>
      <p class="small" id="chk-error" style="color:var(--danger)" hidden></p>
      <div class="filter-chips" id="chk-chips" style="margin:10px 0"></div>
      <div class="tw scroll-box chk-table"><table><thead><tr><th>${th('chk_col_number')}</th><th>${th('chk_col_wa')}</th></tr></thead><tbody id="chk-rows"></tbody></table></div>
      <div class="row" style="margin-top:14px">
        <button class="btn" id="chk-csv-yes">${th('chk_csv_yes')}</button><button class="btn" id="chk-csv-all">${th('chk_csv_all')}</button></div>
    </div>`

  const paint = (s) => {
    checkerState.last = s
    const down = s.state === 'service_down'
    const job = s.job
    const running = job?.state === 'running'
    $('#chk-down').innerHTML = down ? `<div class="banner danger"><b>${th('banner_link_title')}</b><span class="grow">${th('banner_link_text')}</span></div>` : ''
    const pills = { off: ['plain', 'chk_st_off'], qr: ['info', 'chk_st_qr'], connecting: ['warn', 'chk_st_connecting'], connected: ['ok', 'chk_st_connected'], service_down: ['bad', 'chk_st_down'] }
    const [cls, key] = pills[s.state] || pills.off
    $('#chk-pill').innerHTML = `<span class="pill ${cls}">${th(key)}${s.state === 'connected' && s.phone ? ` · ${esc(s.phone)}` : ''}</span>`
    const body = $('#chk-conn-body')
    if (s.state === 'qr') {
      body.innerHTML = `<div class="chk-qr"><div class="qr-box">${s.qr_image ? `<img alt="${esc(t('chk_qr_alt'))}" src="${s.qr_image}">` : '<div class="spinner"></div>'}</div>
        <ol class="chk-steps"><li>${th('chk_step1')}</li><li>${th('chk_step2')}</li><li>${th('chk_step3')}</li></ol></div>`
    } else if (s.state === 'connecting') body.innerHTML = `<p class="muted">${th('chk_connecting')}</p>`
    else if (s.state === 'connected') body.innerHTML = `<p class="muted">${th('chk_connected_text')}</p>`
    else body.innerHTML = `<p class="muted">${s.error === 'idle' ? th('chk_idle_off') : s.error ? th('chk_closed', { error: esc(s.error) }) : th('chk_off_text')}</p>`
    $('#chk-connect').hidden = !['off', 'service_down'].includes(s.state)
    $('#chk-connect').disabled = down
    $('#chk-disconnect').hidden = ['off', 'service_down'].includes(s.state)
    $('#chk-idle').textContent = s.state === 'connected' && s.idle_in_s != null ? t('chk_idle_in', { m: Math.max(1, Math.ceil(s.idle_in_s / 60)) }) : ''
    $('#chk-used').textContent = t('chk_used', { used: fmtN(s.used_today || 0), limit: fmtN(s.daily_limit || 0) })
    $('#chk-go').disabled = s.state !== 'connected' || running || !checkerState.numbers.length
    $('#chk-stop').hidden = !running
    $('#chk-hint').textContent = s.state !== 'connected' ? t('chk_connect_first') : checkerState.numbers.length ? '' : t('chk_pick_first')
    $('#chk-ready').hidden = !checkerState.numbers.length
    $('#chk-ready-text').textContent = checkerState.numbers.length ? t('chk_ready', { n: fmtN(checkerState.numbers.length) }) : ''
    // results
    $('#chk-results').hidden = !job
    if (!job) return
    const rows = job.results || []
    const yes = rows.filter((r) => r.whatsapp).length
    $('#chk-count').textContent = running ? t('chk_progress', { done: job.done, total: job.total }) : t('chk_summary', { yes, no: rows.length - yes, total: job.total })
    $('#chk-bar').hidden = !running
    $('#chk-bar-fill').style.width = `${job.total ? Math.round((job.done / job.total) * 100) : 0}%`
    const err = $('#chk-error')
    err.hidden = job.state !== 'error'
    err.textContent = job.state === 'error' ? t('chk_error', { error: job.error || '' }) : ''
    $('#chk-chips').innerHTML = CHK_FILTERS.map(([k, key]) => `<button type="button" class="filter-chip${checkerState.filter === k ? ' on' : ''}" data-f="${k}">${th(key)} <span class="small">${k === 'all' ? rows.length : k === 'yes' ? yes : rows.length - yes}</span></button>`).join('')
    const shown = rows.filter((r) => checkerState.filter === 'all' || (checkerState.filter === 'yes') === r.whatsapp)
    $('#chk-rows').innerHTML = shown.map((r) => `<tr><td class="mono">${esc(r.phone)}</td><td><span class="pill ${r.whatsapp ? 'ok' : 'plain'}">${th(r.whatsapp ? 'chk_yes' : 'chk_no')}</span></td></tr>`).join('') || `<tr><td colspan="2" class="muted">${th('chk_none')}</td></tr>`
    $$('#chk-chips [data-f]').forEach((b) => b.addEventListener('click', () => { checkerState.filter = b.dataset.f; paint(checkerState.last) }))
  }

  const poll = async () => paint(await api('GET', '/api/checker'))
  const yesList = () => (checkerState.last?.job?.results || []).filter((r) => r.whatsapp).map((r) => r.phone)

  $('#chk-connect').addEventListener('click', (e) => act(e.target, () => api('POST', '/api/checker/connect', {})).then(poll))
  $('#chk-disconnect').addEventListener('click', (e) => act(e.target, () => api('POST', '/api/checker/disconnect', {}), t('chk_disconnected')).then(poll))
  $('#chk-go').addEventListener('click', async (e) => {
    checkerState.filter = 'all'
    const res = await act(e.target, () => api('POST', '/api/checker/check', { numbers: checkerState.numbers.join('\n') }))
    if (!res) return
    await poll()
  })
  $('#chk-stop').addEventListener('click', (e) => act(e.target, () => api('POST', '/api/checker/stop', {})).then(poll))
  $('#chk-csv-yes').addEventListener('click', () => {
    const list = yesList()
    if (!list.length) { toast(t('chk_no_yes'), true); return }
    chkDownload('whatsapp-numbers.csv', `phone\n${list.join('\n')}\n`)
  })
  $('#chk-csv-all').addEventListener('click', () => {
    const rows = checkerState.last?.job?.results || []
    chkDownload('check-results.csv', `phone,whatsapp\n${rows.map((r) => `${r.phone},${r.whatsapp ? 'yes' : 'no'}`).join('\n')}\n`)
  })

  const loadFile = async (file) => {
    if (!file) return
    const note = $('#chk-file-note')
    const form = new FormData()
    form.append('file', file)
    try {
      const r = await api('POST', '/api/checker/upload', form, true)
      checkerState.numbers = [...new Set([...checkerState.numbers, ...r.numbers.split('\n').filter(Boolean)])]
      note.style.color = ''
      note.textContent = [r.skipped ? t('chk_file_skipped', { k: r.skipped, name: r.filename || file.name }) : '', r.found > r.count ? t('chk_file_more', { found: fmtN(r.found), n: fmtN(r.count) }) : ''].filter(Boolean).join(' ')
      note.classList.add('muted')
      note.hidden = !note.textContent
      $('#chk-file').value = ''
      paint(checkerState.last)
      return
    } catch (err) {
      note.classList.remove('muted')
      note.style.color = 'var(--danger)'
      note.textContent = err.message
    }
    note.hidden = false
    $('#chk-file').value = ''
    paint(checkerState.last)
  }
  $('#chk-clear').addEventListener('click', () => { checkerState.numbers = []; $('#chk-file-note').hidden = true; paint(checkerState.last) })
  $('#chk-file').addEventListener('change', (e) => loadFile(e.target.files[0]))
  const drop = $('#chk-drop')
  ;['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over') }))
  ;['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('over') }))
  drop.addEventListener('drop', (e) => loadFile(e.dataTransfer.files[0]))

  paint(first)
  every(1500, poll)
}
