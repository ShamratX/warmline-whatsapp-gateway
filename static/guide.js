// Setup guide page: one card per block, in the order a new user does things.
// Loaded before app.js; uses TEXTS, th, t, esc and view when the page is drawn.

const GUIDE_BLOCKS = [
  {
    title: 'Start the app',
    steps: [
      'Open a terminal in the project folder and run `.venv/bin/python3 wa.py start`.',
      'Open `http://localhost:8765` in your browser and log in.',
      'The WhatsApp service (the part that talks to WhatsApp) starts together with the app. If the Dashboard says it is not running, restart the app.',
    ],
    warn: true,
    note: 'Keep the terminal open. Closing it stops the app and all sending.',
  },
  {
    title: 'Add and connect a number',
    link: ['#/accounts', 'Open Numbers'],
    steps: [
      'Go to *Numbers* and press *Add a number*. One number = one WhatsApp Business number (one SIM).',
      'On that phone open WhatsApp Business > Linked devices > Link a device.',
      'Press *Connect* on the number card and scan the QR code. The card turns *Healthy* when it is linked.',
      'Repeat for every number you want to send from.',
    ],
    note: 'Link only numbers you own. Each number keeps its own limits, so more numbers = more messages per day.',
  },
  {
    title: 'Set the daily limits',
    link: ['#/accounts', 'Open Numbers'],
    steps: [
      'Open the number\'s settings (the gear icon on its card).',
      '*Messages per day* is the most this number sends in 24 hours, first messages and follow-ups together.',
      '*Follow-ups per day* is the most follow-ups inside that total. Leave it empty for no extra limit.',
      'A brand new number should start low. Turn on *Warm-up* to start low and grow slowly, or edit the *Warm-up calendar* day by day.',
    ],
    note: 'Each day the app uses a random 80-100% of your limit, so a limit of 20 may send 16 to 20. This is on purpose: it keeps the number from looking like a robot. Only messages sent by campaigns count. Messages you type yourself in the Inbox never count.',
  },
  {
    title: 'Check sending hours',
    link: ['#/settings', 'Open Settings'],
    steps: [
      'Go to *Settings* > *Sending hours*.',
      'Messages go out only inside these hours, in each person\'s own local time, and only on the days you tick.',
      'The defaults are safe. Change them only if your audience needs different hours.',
    ],
  },
  {
    title: 'Prepare your list (CSV)',
    steps: [
      'Make a CSV file with a header row. Suggested columns: `business_name,phone,country,search_location,review_count,star_rating`.',
      '*phone* is the only required column. Use the full number with country code. The `+` is optional: `12025550101` and `+12025550101` both work.',
      '*country* is optional for full numbers (it is read from the number). It is needed for local numbers like `07700 900123`. Supported: US, CA, UK, AU, NL, IE, DK, SE, BE, FI, SG.',
      'Every other column can be used inside your messages, like `{{business_name}}` or `{{search_location}}`.',
    ],
    note: 'Rows with a bad phone, an unsupported country, or a number already in the list are skipped. The upload result shows how many were added and why others were skipped.',
  },
  {
    title: 'Create a campaign',
    link: ['#/campaigns', 'Open Campaigns'],
    steps: [
      'Go to *Campaigns* > *New campaign*, type a name, press *Create*.',
      'In *Leads* upload your CSV file.',
      'In *Messages* write the *First message*. Add 3-5 *versions*: each number takes turns using them.',
      'Add up to 3 follow-ups with *+ Add follow-up*. A follow-up is sent after the number of days you set, only if the person has not replied.',
      'Use your CSV columns like `Hi {{business_name}}, ...?`. If a lead has no value for a field you used, that lead is skipped, never half-filled.',
      'Press *Save messages*.',
    ],
    note: 'No links or files in automatic messages. Short, human, ends with a question. Send links from the Inbox after the person replies.',
  },
  {
    title: 'Campaign options',
    steps: [
      'Open the campaign > *Options*.',
      '*Days between follow-ups*: the wait after the last message before the next follow-up.',
      '*Follow-up mode*: *Automatic when due*, or *Manual* where you press a button to release follow-ups.',
      '*Send first messages to new leads* and *Send follow-ups* switch each part on or off.',
    ],
    note: 'A person who replied, opted out, or whom you messaged yourself never gets a follow-up.',
  },
  {
    title: 'Test first, then run',
    link: ['#/campaigns', 'Open Campaigns'],
    steps: [
      'While `dry_run: true` is set in `config.yaml` (test mode), nothing is sent to real people.',
      'Press *Run campaign*, then open *Results* and press *Show what sends next* to see what would go out and why something waits.',
      'Check the message text, the number it comes from and the time.',
    ],
    note: 'Test mode blocks automatic campaign sending only. Replies you type yourself in the Inbox are real messages.',
  },
  {
    title: 'Go live',
    steps: [
      'When the test looks right, open `config.yaml` and set `dry_run: false`.',
      'Restart the app. Campaigns now send real messages, each number at its own pace.',
      'Watch the first day: check *Dashboard* and *Results*.',
    ],
    warn: true,
    note: 'This sends real messages to real people. Do it only when your messages and list are final.',
  },
  {
    title: 'Run and stop campaigns',
    link: ['#/campaigns', 'Open Campaigns'],
    steps: [
      '*Run campaign* starts sending. *Stop campaign* stops that campaign only. The Stop button is also on each running campaign row in the list.',
      '*Pause* on a number card stops one number, for example after a warning.',
      'If many numbers have problems at once, the app stops all sending by itself. The Dashboard shows a red banner with *Resume sending* when you are ready.',
    ],
  },
  {
    title: 'Answer replies in the Inbox',
    link: ['#/inbox', 'Open Inbox'],
    steps: [
      'Replies arrive in *Inbox*, on the number that started the chat. You always answer from that same number.',
      'You can send text, files, voice, location and more from the chat, and use *Business tools* for quick replies and your own lists (Hot leads, Follow up...).',
      'Messages you send here do not count toward the daily limits.',
      'People who say "stop" are marked as opted out and never get another campaign message.',
    ],
  },
  {
    title: 'Contacts',
    link: ['#/contacts', 'Open Contacts'],
    steps: [
      '*Contacts* lists everyone you have talked to, by country and status (*Needs reply*, *Replied* and more).',
      'Search by name, number or message, and download the list as a CSV.',
    ],
  },
  {
    title: 'Checker',
    link: ['#/checker', 'Open Checker'],
    steps: [
      'Use a spare number to find out which numbers in a file are on WhatsApp, before you upload them to a campaign.',
      'Press *Connect*, scan the QR code, choose or drop a file (CSV, Excel, Word or text) and run the check.',
      'Download only the numbers that have WhatsApp, ready for a campaign.',
    ],
    warn: true,
    note: 'Do not use a number you need for sending. The login is deleted when you disconnect, or after 10 minutes without a check.',
  },
  {
    title: 'Daily routine',
    steps: [
      'Morning: open *Dashboard*. Check that every number is *Healthy* and nothing is stopped.',
      'During the day: answer replies in the *Inbox*.',
      'If a number shows a warning, press *Pause* on it and let it rest. Do not raise limits to catch up.',
      'Add new leads to a campaign when *Waiting* is nearly empty.',
    ],
    warn: true,
    note: 'Slow and steady is safe. Higher limits and more sending mean more ban risk.',
  },
]

// Which blocks belong to which part (indexes into GUIDE_BLOCKS).
const GUIDE_PARTS = [
  { title: 'Get ready', text: 'Do this once, before the first message.', from: 0, to: 5 },
  { title: 'Launch a campaign', text: 'Write the messages, test, then go live.', from: 5, to: 10 },
  { title: 'Every day', text: 'Replies, contacts, checking numbers and a short routine.', from: 10, to: 14 },
]
const GUIDE_QUICK = [
  ['Connect a number', 2], ['Set its limit', 3], ['Upload your list', 5], ['Write messages', 6], ['Test', 8], ['Go live', 9],
]

function guideDone() {
  try { return new Set(JSON.parse(localStorage.getItem('guide-done') || '[]')) } catch { return new Set() }
}
function guideSave(set) {
  try { localStorage.setItem('guide-done', JSON.stringify([...set])) } catch { /* private window: progress just isn't kept */ }
}

async function renderGuide() {
  let n = 0
  const mark = (text) => { const key = `_guide_${n++}`; TEXTS[key] = text; return th(key) }
  const done = guideDone()
  const block = (b, i) => `
    <article class="gb${done.has(i) ? ' is-done' : ''}" id="guide-${i + 1}" data-block="${i}">
      <div class="gb-num" aria-hidden="true"><span>${i + 1}</span></div>
      <div class="gb-body">
        <header class="gb-head"><h3>${esc(b.title)}</h3>
          <button type="button" class="gb-check" data-done="${i}" aria-pressed="${done.has(i)}">${done.has(i) ? 'Done' : 'Mark as done'}</button></header>
        <ol class="gb-steps">${b.steps.map((s) => `<li>${mark(s)}</li>`).join('')}</ol>
        ${b.note ? `<div class="gb-note ${b.warn ? 'warn' : 'tip'}"><b>${b.warn ? 'Careful' : 'Good to know'}</b><span>${mark(b.note)}</span></div>` : ''}
        ${b.link ? `<a class="btn gb-open" href="${b.link[0]}">${esc(b.link[1])} &rarr;</a>` : ''}
      </div>
    </article>`
  const parts = GUIDE_PARTS.map((p, pi) => `
    <section class="gp" id="guide-part-${pi + 1}">
      <header class="gp-head"><span class="gp-label">Part ${pi + 1}</span><h2>${esc(p.title)}</h2><p>${esc(p.text)}</p></header>
      ${GUIDE_BLOCKS.slice(p.from, p.to).map((b, k) => block(b, p.from + k)).join('')}
    </section>`).join('')
  const toc = GUIDE_PARTS.map((p) => `
    <div class="gt-part"><div class="gt-title">${esc(p.title)}</div>
      ${GUIDE_BLOCKS.slice(p.from, p.to).map((b, k) => { const i = p.from + k; return `<a href="#/guide" data-jump="guide-${i + 1}" data-toc="${i}" class="${done.has(i) ? 'is-done' : ''}"><span class="gt-n">${i + 1}</span>${esc(b.title)}</a>` }).join('')}
    </div>`).join('')
  view.innerHTML = `
    <div class="guide-page">
      <header class="guide-hero">
        <h1>${th('nav_guide')}</h1>
        <p>${th('guide_intro')}</p>
        <div class="guide-quick" aria-label="Quick path">${GUIDE_QUICK.map(([text, i], k) => `<a href="#/guide" data-jump="guide-${i + 1}"><span>${k + 1}</span>${esc(text)}</a>`).join('<i aria-hidden="true"></i>')}</div>
        <div class="guide-progress"><div class="guide-bar"><div id="guide-fill"></div></div><span id="guide-count" class="small muted"></span></div>
      </header>
      <div class="guide-layout">
        <nav class="guide-toc" aria-label="Guide contents">${toc}</nav>
        <div class="guide-main">${parts}</div>
      </div>
    </div>`

  const paint = () => {
    $('#guide-fill').style.width = `${Math.round((done.size / GUIDE_BLOCKS.length) * 100)}%`
    $('#guide-count').textContent = `${done.size} of ${GUIDE_BLOCKS.length} blocks done`
  }
  paint()
  $$('[data-jump]').forEach((a) => a.addEventListener('click', (e) => {
    e.preventDefault()
    document.getElementById(a.dataset.jump)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }))
  $$('[data-done]').forEach((btn) => btn.addEventListener('click', () => {
    const i = Number(btn.dataset.done)
    if (done.has(i)) done.delete(i); else done.add(i)
    guideSave(done)
    const on = done.has(i)
    btn.setAttribute('aria-pressed', String(on))
    btn.textContent = on ? 'Done' : 'Mark as done'
    $(`[data-block="${i}"]`).classList.toggle('is-done', on)
    $(`[data-toc="${i}"]`).classList.toggle('is-done', on)
    paint()
  }))

  // Highlight the block being read in the contents list.
  if ('IntersectionObserver' in window) {
    const links = new Map($$('[data-toc]').map((a) => [a.dataset.toc, a]))
    const io = new IntersectionObserver((entries) => {
      entries.forEach((en) => {
        if (!en.isIntersecting) return
        links.forEach((a) => a.classList.remove('on'))
        links.get(en.target.dataset.block)?.classList.add('on')
      })
    }, { rootMargin: '-15% 0px -70% 0px' })
    $$('[data-block]').forEach((el) => io.observe(el))
    window.addEventListener('hashchange', () => io.disconnect(), { once: true })
  }
}
