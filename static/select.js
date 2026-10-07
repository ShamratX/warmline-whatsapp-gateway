// Dropdowns: every <select> gets a solid list in the app's colors instead of the system one (which is
// see-through on macOS dark mode and cannot be styled). The real <select> stays in the page, hidden, so
// forms keep reading .value and listening to 'change'. New selects are picked up by themselves.
(() => {
  const SEARCH_FROM = 12 // lists longer than this get a search box
  const CHEVRON = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m7 10 5 5 5-5"/></svg>'
  const CHECK = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>'
  let open = null // the dropdown that is open: { select, button, list, search, items, active }
  let uid = 0
  const LIST_MAX = 360 // widest an open list gets (px); longer items wrap
  // Filter dropdowns (not form fields) size to their longest option.
  const FIT_IN = '.dash-select, .dash-filters, .dash-head, .row, .page-head'
  let ruler = null
  const textWidth = (text, font) => {
    ruler ||= document.createElement('canvas').getContext('2d')
    ruler.font = font
    return ruler.measureText(text).width
  }

  const labelText = (select) => {
    const lab = select.closest('label')
    if (select.getAttribute('aria-label')) return select.getAttribute('aria-label')
    if (!lab) return ''
    return [...lab.childNodes].filter((n) => !(n.nodeType === 1 && (n.contains(select) || n.classList.contains('dd') || n.classList.contains('hint'))))
      .map((n) => n.textContent).join(' ').replace(/\s+/g, ' ').trim()
  }

  function refresh(select) {
    const button = select._ddButton
    if (!button) return
    const opt = select.options[select.selectedIndex]
    button.querySelector('.dd-value').textContent = opt ? opt.textContent : ''
    button.disabled = select.disabled
    const name = labelText(select)
    button.setAttribute('aria-label', name ? `${name}: ${opt ? opt.textContent : ''}` : (opt ? opt.textContent : ''))
    const wrap = button.parentElement
    if (wrap.classList.contains('dd-fit') && button.isConnected) {
      const cs = getComputedStyle(button)
      const widest = Math.max(0, ...[...select.options].map((o) => textWidth(o.textContent, cs.font)))
      // text + side padding + gap + arrow + border
      const extra = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight) + 8 + 16 + 2
      wrap.style.width = `${Math.ceil(widest + extra)}px`
    }
  }

  function enhance(select) {
    if (select._ddButton || select.multiple || select.size > 1) return
    const wrap = document.createElement('span')
    wrap.className = 'dd'
    if (select.style.width) wrap.style.width = select.style.width
    if (select.style.width === 'auto') wrap.classList.add('dd-auto')
    if ((select.style.width === 'auto' || select.closest(FIT_IN)) && !select.closest('label.f')) wrap.classList.add('dd-fit')
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'dd-btn'
    button.setAttribute('aria-haspopup', 'listbox')
    button.setAttribute('aria-expanded', 'false')
    button.innerHTML = `<span class="dd-value"></span>${CHEVRON}`
    select.before(wrap)
    wrap.append(button, select)
    select.classList.add('dd-native')
    select.tabIndex = -1
    select.setAttribute('aria-hidden', 'true')
    select._ddButton = button
    refresh(select)
    if (wrap.classList.contains('dd-fit') && !button.isConnected) requestAnimationFrame(() => refresh(select))
    button.addEventListener('click', () => (open?.select === select ? close(true) : show(select)))
    button.addEventListener('keydown', (e) => {
      if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(e.key)) { e.preventDefault(); show(select) }
    })
    select.addEventListener('change', () => refresh(select))
    new MutationObserver(() => refresh(select)).observe(select, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled'] })
  }

  function render(filter = '') {
    const { select, list, search } = open
    const needle = filter.trim().toLowerCase()
    list.querySelectorAll('.dd-opt, .dd-group, .dd-empty').forEach((n) => n.remove())
    const items = []
    const addOption = (o) => {
      if (o.hidden || (needle && !o.textContent.toLowerCase().includes(needle))) return
      const item = document.createElement('div')
      item.className = 'dd-opt'
      item.id = `dd-${uid}-${items.length}`
      item.setAttribute('role', 'option')
      const chosen = o.index === select.selectedIndex
      item.setAttribute('aria-selected', String(chosen))
      if (o.disabled) item.setAttribute('aria-disabled', 'true')
      item.innerHTML = `<span class="dd-check">${chosen ? CHECK : ''}</span>`
      const text = document.createElement('span')
      text.textContent = o.textContent
      item.append(text)
      item._option = o
      item.addEventListener('pointerenter', () => setActive(items.indexOf(item)))
      item.addEventListener('click', () => choose(item))
      list.append(item)
      items.push(item)
    }
    for (const child of select.children) {
      if (child.tagName === 'OPTGROUP') {
        const before = items.length
        const head = document.createElement('div')
        head.className = 'dd-group'
        head.textContent = child.label
        list.append(head)
        ;[...child.children].forEach(addOption)
        if (items.length === before) head.remove()
      } else addOption(child)
    }
    if (!items.length) {
      const none = document.createElement('div')
      none.className = 'dd-empty'
      none.textContent = t('dd_none')
      list.append(none)
    }
    open.items = items
    const current = items.findIndex((i) => i.getAttribute('aria-selected') === 'true')
    setActive(current >= 0 ? current : 0, !search)
  }

  function setActive(i, scroll = true) {
    const { items, list, search } = open
    if (!items.length) return
    open.active = Math.max(0, Math.min(items.length - 1, i))
    items.forEach((item, n) => item.classList.toggle('active', n === open.active))
    const item = items[open.active]
    ;(search || list).setAttribute('aria-activedescendant', item.id)
    if (scroll) item.scrollIntoView({ block: 'nearest' })
  }

  function place() {
    const { button, list } = open
    const r = button.getBoundingClientRect()
    const vw = window.innerWidth, vh = window.innerHeight
    // as wide as the longest item (never narrower than the button), within the screen
    list.style.minWidth = `${Math.min(vw - 16, r.width)}px`
    list.style.maxWidth = `${Math.min(vw - 16, Math.max(r.width, LIST_MAX))}px`
    list.style.width = 'max-content'
    const width = list.offsetWidth
    list.style.left = `${Math.max(8, Math.min(vw - width - 8, r.left))}px`
    const below = vh - r.bottom - 12, above = r.top - 12
    const up = below < 220 && above > below
    list.style.maxHeight = `${Math.max(140, Math.min(340, up ? above : below))}px`
    list.style.top = up ? '' : `${r.bottom + 6}px`
    list.style.bottom = up ? `${vh - r.top + 6}px` : ''
  }

  function show(select) {
    close(false)
    if (select.disabled) return
    uid += 1
    const button = select._ddButton
    const list = document.createElement('div')
    list.className = 'dd-list'
    list.setAttribute('role', 'listbox')
    list.id = `dd-list-${uid}`
    list.tabIndex = -1
    const name = labelText(select)
    if (name) list.setAttribute('aria-label', name)
    let search = null
    if (select.options.length > SEARCH_FROM) {
      search = document.createElement('input')
      search.type = 'search'
      search.className = 'dd-search'
      search.placeholder = t('dd_search')
      search.setAttribute('aria-controls', list.id)
      search.setAttribute('aria-label', t('dd_search'))
      list.append(search)
      search.addEventListener('input', () => render(search.value))
    }
    document.body.append(list)
    open = { select, button, list, search, items: [], active: 0 }
    button.setAttribute('aria-expanded', 'true')
    button.setAttribute('aria-controls', list.id)
    render()
    place()
    ;(search || list).focus({ preventScroll: true })
    const keys = (e) => onKey(e)
    list.addEventListener('keydown', keys)
  }

  function choose(item) {
    if (!item || item.getAttribute('aria-disabled') === 'true') return
    const { select } = open
    const changed = select.value !== item._option.value || select.selectedIndex !== item._option.index
    select.selectedIndex = item._option.index
    close(true)
    if (changed) {
      select.dispatchEvent(new Event('input', { bubbles: true }))
      select.dispatchEvent(new Event('change', { bubbles: true }))
    }
    refresh(select)
  }

  function close(focusButton) {
    if (!open) return
    const { button, list } = open
    list.remove()
    button.setAttribute('aria-expanded', 'false')
    button.removeAttribute('aria-controls')
    open = null
    if (focusButton) button.focus({ preventScroll: true })
  }

  let typed = '', typedAt = 0
  function onKey(e) {
    if (!open) return
    const { items, search } = open
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive(open.active + 1) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(open.active - 1) }
    else if (e.key === 'Home' && !search) { e.preventDefault(); setActive(0) }
    else if (e.key === 'End' && !search) { e.preventDefault(); setActive(items.length - 1) }
    else if (e.key === 'Enter') { e.preventDefault(); choose(items[open.active]) }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true) }
    else if (e.key === 'Tab') close(false)
    else if (!search && e.key.length === 1 && !e.metaKey && !e.ctrlKey) {
      // type a letter to jump, like a normal dropdown
      typed = Date.now() - typedAt > 700 ? e.key.toLowerCase() : typed + e.key.toLowerCase()
      typedAt = Date.now()
      const hit = items.findIndex((i) => i.textContent.trim().toLowerCase().startsWith(typed))
      if (hit >= 0) setActive(hit)
    }
  }

  document.addEventListener('pointerdown', (e) => {
    if (open && !open.list.contains(e.target) && !open.button.contains(e.target)) close(false)
  }, true)
  window.addEventListener('resize', () => close(false))
  document.addEventListener('scroll', (e) => { if (open && !open.list.contains(e.target)) close(false) }, true)

  const scan = (root) => {
    if (root.nodeType !== 1) return
    if (root.tagName === 'SELECT') enhance(root)
    else root.querySelectorAll('select').forEach(enhance)
  }
  new MutationObserver((muts) => {
    for (const m of muts) m.addedNodes.forEach(scan)
    if (open && !document.body.contains(open.button)) close(false) // the page under it was redrawn
  }).observe(document.body, { childList: true, subtree: true })
  scan(document.body)
})()
