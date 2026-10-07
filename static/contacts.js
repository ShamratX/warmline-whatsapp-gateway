// Contacts page: everyone you have talked to, by country and status. Words are in texts.js (contacts_*).
// Loaded before app.js; uses its helpers ($, api, th, t, esc, when, avatarHtml, waPlain) when the page is drawn.

const CONTACT_STATUS = [['all', 'contacts_s_all'], ['waiting', 'contacts_s_waiting'], ['replied', 'contacts_s_replied'], ['quiet', 'contacts_s_quiet'], ['optout', 'contacts_s_optout']]
const CONTACT_PILL = { waiting: 'warn', replied: 'ok', quiet: 'plain', optout: 'bad' }
const contactsState = { q: '', status: 'all', account: '', limit: 100 }

function contactsQuery(country, extra = {}) {
  const p = new URLSearchParams()
  if (contactsState.q) p.set('q', contactsState.q)
  if (country) p.set('country', country)
  if (contactsState.status !== 'all') p.set('status', contactsState.status)
  if (contactsState.account) p.set('account', contactsState.account)
  for (const [k, v] of Object.entries(extra)) p.set(k, v)
  return p.toString()
}

// country = the part after #/contacts/ (the address is the source of truth for the country)
async function renderContacts(country) {
  country = (country || '').toUpperCase()
  const [d, o] = await Promise.all([api('GET', `/api/contacts?${contactsQuery(country, { limit: contactsState.limit })}`), api('GET', '/api/accounts')])
  refreshFoot()
  const accounts = o.accounts.filter((a) => a.mode !== 'retired')
  const typing = document.activeElement?.id === 'ct-q'
  view.innerHTML = `
    <div class="page-head"><h1 class="grow">${th('contacts_title')}</h1>
      <a class="btn" id="ct-csv" href="/api/contacts.csv?${contactsQuery(country)}" download>${th('contacts_download')}</a></div>
    <div class="dash-filters">
      <input type="search" id="ct-q" class="ct-search" placeholder="${esc(t('contacts_search'))}" value="${esc(contactsState.q)}" aria-label="${esc(t('contacts_search'))}">
      <label class="dash-select"><span class="sr-only">${th('dash_col_country')}</span><select id="ct-country"><option value="">${th('contacts_all_countries')}</option>
        ${d.countries.map((c) => `<option value="${esc(c.country)}"${c.country === country ? ' selected' : ''}>${esc(c.name)} (${fmtN(c.n)})</option>`).join('')}
        ${country && !d.countries.some((c) => c.country === country) ? `<option value="${esc(country)}" selected>${esc(country)}</option>` : ''}</select></label>
      ${accounts.length > 1 ? `<label class="dash-select"><span class="sr-only">${th('dash_number_label')}</span><select id="ct-acc"><option value="">${th('dash_all_numbers')}</option>
        ${accounts.map((a) => `<option value="${esc(a.id)}"${contactsState.account === a.id ? ' selected' : ''}>${esc(a.label)}</option>`).join('')}</select></label>` : ''}
    </div>
    <div class="filter-chips" style="margin-bottom:12px">${CONTACT_STATUS.map(([k, key]) => `<button type="button" class="filter-chip${contactsState.status === k ? ' on' : ''}" data-status="${k}">${th(key)} <span class="small">${fmtN(d.statuses[k] || 0)}</span></button>`).join('')}</div>
    ${d.items.length ? `<div class="card contact-list">
      <div class="contact-head"><span>${th('contacts_col_contact')}</span><span>${th('dash_col_country')}</span><span>${th('contacts_col_status')}</span><span class="hide-sm">${th('contacts_col_from')}</span><span class="num hide-sm">${th('contacts_col_msgs')}</span><span>${th('contacts_col_last')}</span></div>
      ${d.items.map((c) => `<a class="contact-row" href="#/inbox/${encodeURIComponent(c.phone)}">
        <span class="contact-who">${avatarHtml(c.phone, c.name || c.phone, 38)}<span class="contact-name"><b>${esc(c.name || c.phone)}</b>${c.name ? `<span class="small muted mono">${esc(c.phone)}</span>` : ''}</span></span>
        <span><span class="ctry-code" title="${esc(c.country_name)}">${esc(c.country)}</span><span class="small muted hide-sm">${esc(c.country_name)}</span></span>
        <span><span class="pill ${CONTACT_PILL[c.status]}">${th(`contacts_s_${c.status}`)}</span></span>
        <span class="small hide-sm">${c.campaign ? esc(c.campaign) : `<span class="muted">${th('inbox_not_lead')}</span>`}<div class="muted">${esc(c.account)}</div></span>
        <span class="num small hide-sm">${fmtN(c.inbound)} / ${fmtN(c.outbound)}</span>
        <span class="small"><span class="muted">${esc(c.last_at ? when(c.last_at) : '')}</span><div class="contact-text">${esc(waPlain(c.last_text))}</div></span></a>`).join('')}
    </div>
    ${d.total > d.items.length ? `<div style="text-align:center"><button type="button" class="btn" id="ct-more">${th('contacts_more', { n: fmtN(d.total - d.items.length) })}</button></div>` : ''}`
      : `<div class="card empty"><p class="muted">${th('contacts_none')}</p></div>`}`

  let timer = null
  $('#ct-q').addEventListener('input', (e) => {
    clearTimeout(timer)
    timer = setTimeout(() => { contactsState.q = e.target.value.trim(); contactsState.limit = 100; renderContacts(country) }, 300)
  })
  if (typing) { const box = $('#ct-q'); box.focus(); box.setSelectionRange(box.value.length, box.value.length) }
  $('#ct-country').addEventListener('change', (e) => { contactsState.limit = 100; location.hash = `#/contacts${e.target.value ? `/${encodeURIComponent(e.target.value)}` : ''}` })
  $('#ct-acc')?.addEventListener('change', (e) => { contactsState.account = e.target.value; contactsState.limit = 100; renderContacts(country) })
  $$('[data-status]').forEach((b) => b.addEventListener('click', () => { contactsState.status = b.dataset.status; contactsState.limit = 100; renderContacts(country) }))
  $('#ct-more')?.addEventListener('click', () => { contactsState.limit += 100; renderContacts(country) })
  every(20000, () => renderContacts(country))
}
