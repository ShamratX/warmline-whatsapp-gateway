'use strict'

// ---------- simulate (connection warming) ----------
const simState = { logLimit: 25 }

async function renderSimulate() {
  const d = await api('GET', `/api/simulate?limit=${simState.logLimit}`)
  const accounts = d.accounts.filter((a) => a.mode !== 'retired')
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('sim_title')}</h1>
      <label class="check"><input type="checkbox" id="sim-on" ${d.status.enabled ? 'checked' : ''}> ${th('sim_enable')}</label></div>
    <p class="small muted">${th('sim_intro')}</p>

    <div class="card"><h2>${th('sim_interval')}</h2>
      <div class="row" style="gap:16px">
        <label class="f">${th('sim_min')}<input type="number" id="sim-min" min="1" value="${d.min_seconds}" style="width:100px"></label>
        <label class="f">${th('sim_max')}<input type="number" id="sim-max" min="1" value="${d.max_seconds}" style="width:100px"></label>
      </div>
      <h3>${th('sim_pool')}</h3>
      <p class="small muted">${th('sim_pool_hint')}</p>
      <div class="row" style="gap:16px">
        <label class="f">${th('sim_pool_min')}<input type="number" id="sim-pool-min" min="2" value="${d.pool_min}" style="width:100px"></label>
        <label class="f">${th('sim_pool_max')}<input type="number" id="sim-pool-max" min="2" value="${d.pool_max}" style="width:100px"></label>
      </div>
      <h3>${th('sim_cap')}</h3>
      <p class="small muted">${th('sim_cap_hint')}</p>
      <div class="row">
        <label class="f">${th('sim_cap_label')}<input type="number" id="sim-cap" min="1" value="${d.daily_cap}" style="width:100px"></label>
      </div>
      <div class="row" style="margin-top:14px"><button class="btn primary" id="sim-save">${th('sim_save')}</button></div></div>

    <div class="card"><h2>${th('sim_accounts')}</h2>
      <p class="small muted">${th('sim_accounts_hint')}</p>
      ${accounts.length ? accounts.map((a) => `
        <label class="check" data-aid="${esc(a.id)}"><input type="checkbox" class="sim-flag" data-aid="${esc(a.id)}" ${a.is_test ? 'checked' : ''}>
          ${esc(a.label || a.phone || a.id)} <span class="small muted">${a.conn_state === 'connected' ? th('sim_connected') : esc(a.conn_state)}</span></label>`).join('')
        : `<p class="small muted">${th('sim_no_accounts')}</p>`}</div>

    <div class="card"><h2>${th('sim_log')}</h2>
      ${d.log.length ? `<table class="hours"><thead><tr><th>${th('sim_col_from')}</th><th>${th('sim_col_to')}</th><th>${th('sim_col_text')}</th><th>${th('sim_col_state')}</th><th>${th('sim_col_when')}</th></tr></thead><tbody>
        ${d.log.map((m) => `<tr><td>${esc(m.from_id)}</td><td>${esc(m.to_id)}</td><td>${esc(m.text)}</td>
          <td><span class="pill ${m.state === 'sent' ? 'ok' : 'bad'}">${esc(m.state)}</span></td><td class="small muted">${when(m.created_at)}</td></tr>`).join('')}
        </tbody></table>
        ${d.log_total > d.log.length ? `<div style="text-align:center;margin-top:10px"><button type="button" class="btn" id="sim-more">${th('sim_log_more', { n: fmtN(d.log_total - d.log.length) })}</button></div>` : ''}`
        : `<p class="small muted">${th('sim_no_log')}</p>`}</div>`

  $('#sim-on').addEventListener('change', async (e) => {
    await act(e.target, () => api('POST', '/api/simulate/toggle', { on: e.target.checked }), e.target.checked ? t('sim_now_on') : t('sim_now_off'))
  })
  $('#sim-save').addEventListener('click', async (e) => {
    const min_seconds = Number($('#sim-min').value)
    const max_seconds = Number($('#sim-max').value)
    const pool_min = Number($('#sim-pool-min').value)
    const pool_max = Number($('#sim-pool-max').value)
    const daily_cap = Number($('#sim-cap').value)
    await act(e.target, () => api('POST', '/api/simulate/settings',
      { min_seconds, max_seconds, pool_min, pool_max, daily_cap }), t('sim_saved'))
  })
  $$('.sim-flag').forEach((cb) => cb.addEventListener('change', async () => {
    await act(cb, () => api('POST', `/api/simulate/accounts/${encodeURIComponent(cb.dataset.aid)}`, { is_test: cb.checked }))
  }))
  $('#sim-more')?.addEventListener('click', () => { simState.logLimit += 25; renderSimulate() })
  every(15000, renderSimulate)
}
