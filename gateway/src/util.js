// Pure helpers: no sockets, no disk. Unit-tested in test/util.test.js.

export const ACCOUNT_ID_RE = /^[a-z0-9_-]{1,40}$/i

export function validAccountId(id) {
  return typeof id === 'string' && ACCOUNT_ID_RE.test(id)
}

// '+1 (555) 123-4567' -> '15551234567'; null when it cannot be a phone number.
export function phoneDigits(phone) {
  const digits = String(phone || '').replace(/\D/g, '')
  return digits.length >= 8 && digits.length <= 15 ? digits : null
}

export function phoneToJid(phone) {
  const digits = phoneDigits(phone)
  return digits ? `${digits}@s.whatsapp.net` : null
}

// '15551234567:12@s.whatsapp.net' -> '+15551234567'. Only phone-number JIDs.
export function jidToPhone(jid) {
  if (!jid || typeof jid !== 'string') return null
  const [user, server] = jid.split('@')
  if (server !== 's.whatsapp.net') return null
  const digits = phoneDigits(user.split(':')[0])
  return digits ? `+${digits}` : null
}

// Chats the gateway ignores: groups, status, broadcast lists, channels.
export function isIgnoredJid(jid) {
  if (!jid) return true
  return /@(g\.us|broadcast|newsletter)$/.test(jid) || jid === 'status@broadcast'
}

// Reconnect wait: 5 s doubling to 10 min, with +-20% jitter so accounts never retry together.
export function backoffMs(attempt, random = Math.random) {
  const base = Math.min(5000 * 2 ** Math.max(0, attempt), 10 * 60 * 1000)
  return Math.round(base * (0.8 + random() * 0.4))
}

// proto.WebMessageInfo.Status -> the dashboard's delivery words.
const STATUS_WORDS = { 0: 'error', 1: 'pending', 2: 'server_ack', 3: 'delivered', 4: 'read', 5: 'read' }
export function statusWord(status) {
  return STATUS_WORDS[status] || null
}

// The real content of a message: peel off the "disappearing" / "view once" / "document with caption" wrappers.
export function unwrapMessage(message) {
  let m = message
  for (let i = 0; i < 5 && m; i++) {
    const inner =
      m.ephemeralMessage?.message ||
      m.viewOnceMessage?.message ||
      m.viewOnceMessageV2?.message ||
      m.viewOnceMessageV2Extension?.message ||
      m.documentWithCaptionMessage?.message
    if (!inner) break
    m = inner
  }
  return m
}

// Text of an incoming message; media, places, contacts and polls get a readable line.
export function messageText(message) {
  if (!message) return null
  const m = unwrapMessage(message)
  if (!m) return null
  if (m.conversation) return m.conversation
  if (m.extendedTextMessage?.text) return m.extendedTextMessage.text
  for (const kind of ['imageMessage', 'videoMessage', 'documentMessage']) {
    if (m[kind]) return m[kind].caption || `[${kind.replace('Message', '')}]`
  }
  if (m.audioMessage) return '[voice note]'
  if (m.stickerMessage) return '[sticker]'
  const place = m.locationMessage || m.liveLocationMessage
  if (place) {
    const where = [place.name, place.address].filter(Boolean).join(', ')
    const map = Number.isFinite(place.degreesLatitude) ? `https://maps.google.com/?q=${place.degreesLatitude},${place.degreesLongitude}` : ''
    return `📍 ${[where, map].filter(Boolean).join(' ') || '[location]'}`
  }
  if (m.contactMessage) return `👤 ${m.contactMessage.displayName || '[contact]'}${vcardNumber(m.contactMessage.vcard)}`
  if (m.contactsArrayMessage) {
    const names = (m.contactsArrayMessage.contacts || []).map((c) => c.displayName).filter(Boolean)
    return `👤 ${names.join(', ') || '[contacts]'}`
  }
  const poll = m.pollCreationMessage || m.pollCreationMessageV2 || m.pollCreationMessageV3
  if (poll) return `📊 ${poll.name || ''}\n${(poll.options || []).map((o) => `• ${o.optionName}`).join('\n')}`.trim()
  if (m.buttonsResponseMessage?.selectedDisplayText) return m.buttonsResponseMessage.selectedDisplayText
  if (m.listResponseMessage?.title) return m.listResponseMessage.title
  return null // protocol messages, key distribution
}

function vcardNumber(vcard) {
  const hit = String(vcard || '').match(/TEL[^:]*:([+\d][\d\s()-]*)/)
  return hit ? ` ${hit[1].trim()}` : ''
}

// Photo / video / voice note / audio / document / sticker inside a message, or null.
const MEDIA_KINDS = [
  ['imageMessage', 'image'],
  ['videoMessage', 'video'],
  ['audioMessage', 'audio'],
  ['documentMessage', 'document'],
  ['stickerMessage', 'sticker'],
]
export function mediaOf(message) {
  const m = unwrapMessage(message)
  for (const [key, kind] of MEDIA_KINDS) {
    const x = m?.[key]
    if (!x) continue
    return {
      kind: key === 'audioMessage' && x.ptt ? 'voice' : kind,
      mimetype: x.mimetype || '',
      fileName: x.fileName || '',
      caption: x.caption || '',
      size: Number(x.fileLength) || 0,
    }
  }
  return null
}

// The message this one answers ("reply" in WhatsApp): { id, text } or null.
export function quotedOf(message) {
  const m = unwrapMessage(message)
  if (!m) return null
  for (const content of Object.values(m)) {
    const info = content && typeof content === 'object' ? content.contextInfo : null
    if (info?.stanzaId) return { id: info.stanzaId, text: (messageText(info.quotedMessage) || '').slice(0, 300) }
  }
  return null
}

const EXT = {
  'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp', 'image/gif': 'gif',
  'video/mp4': 'mp4', 'video/3gpp': '3gp', 'video/quicktime': 'mov',
  'audio/ogg': 'ogg', 'audio/mpeg': 'mp3', 'audio/mp4': 'm4a', 'audio/aac': 'aac', 'audio/amr': 'amr',
  'application/pdf': 'pdf',
}

// A file name that is safe on disk and in a URL: 20261006-124300-1a2b3c4d-name.ext
export function safeMediaName(kind, fileName, mimetype, now = new Date(), random = () => Math.random().toString(16).slice(2, 10).padEnd(8, '0')) {
  const stamp = now.toISOString().replace(/\.\d+Z$/, '').replace(/[-:]/g, '').replace('T', '-')
  let base = String(fileName || '').replace(/[^A-Za-z0-9._-]+/g, '_').replace(/\.{2,}/g, '.').replace(/^\.+/, '').slice(0, 60)
  const mime = String(mimetype || '').split(';')[0].trim().toLowerCase()
  const ext = EXT[mime] || (base.includes('.') ? '' : 'bin')
  if (!base) base = kind
  if (ext && !base.toLowerCase().endsWith(`.${ext}`)) base = `${base.replace(/\.[A-Za-z0-9]{1,5}$/, '')}.${ext}`
  return `${stamp}-${random().slice(0, 8)}-${base}`
}

// "Reply to this message": the options Baileys needs to quote a message we only know by id and text.
export function quoteOptions(jid, quote) {
  if (!quote || typeof quote.wa_id !== 'string' || !quote.wa_id) return undefined
  return {
    quoted: {
      key: { remoteJid: jid, fromMe: Boolean(quote.from_me), id: quote.wa_id },
      message: { conversation: String(quote.text || '').slice(0, 300) },
    },
  }
}

// A contact card (vCard 3.0) for a name and a phone number.
export function vcardFor(name, number) {
  const clean = (v) => String(v || '').replace(/[\r\n;,\\]+/g, ' ').replace(/\s+/g, ' ').trim()
  const digits = String(number || '').replace(/\D/g, '')
  return `BEGIN:VCARD\nVERSION:3.0\nFN:${clean(name)}\nTEL;type=CELL;waid=${digits}:+${digits}\nEND:VCARD`
}

// A reaction is not a chat message: it belongs to the message it points at.
// emoji '' = the reaction was taken back.
export function reactionOf(message) {
  const m = message?.ephemeralMessage?.message || message?.viewOnceMessage?.message || message
  const r = m?.reactionMessage
  if (!r?.key?.id) return null
  return { target: r.key.id, emoji: typeof r.text === 'string' ? r.text : '' }
}

// Typing time before a send: ~35 ms per character, clamped to 2-12 s.
export function typingMs(text, requested) {
  if (Number.isFinite(requested) && requested >= 0) return Math.min(requested, 15000)
  return Math.max(2000, Math.min(12000, String(text || '').length * 35))
}

// Disconnect code -> what the gateway does next.
//   reconnect: try again with backoff   restart: reconnect now (normal after pairing)
//   stop: stay down and report state    (never re-link automatically)
export function closeAction(code, everLinked) {
  if (code === 515) return { action: 'restart', state: 'connecting' }
  if (code === 401) return { action: 'stop', state: 'logged_out' }
  if (code === 403) return { action: 'stop', state: 'banned' }
  if (code === 440) return { action: 'stop', state: 'replaced' }
  if (code === 500) return { action: 'stop', state: 'bad_session' }
  if (code === 411) return { action: 'stop', state: 'bad_session' }
  if (!everLinked) return { action: 'stop', state: 'qr_expired' }
  return { action: 'reconnect', state: 'reconnecting' }
}

// Account proxy URL -> { url, label } (label hides the user name and password).
// null/'' -> null (direct connection). Anything malformed throws: a session
// with a bad proxy must never fall back to the computer's own IP.
export const PROXY_SCHEMES = ['http', 'https', 'socks4', 'socks4a', 'socks5', 'socks5h']
export function parseProxy(raw) {
  if (raw === null || raw === undefined || String(raw).trim() === '') return null
  let u
  try {
    u = new URL(String(raw).trim())
  } catch {
    throw new Error('invalid proxy URL')
  }
  const scheme = u.protocol.replace(/:$/, '').toLowerCase()
  if (!PROXY_SCHEMES.includes(scheme)) throw new Error(`proxy scheme must be one of ${PROXY_SCHEMES.join(', ')}`)
  if (!u.hostname || !u.port) throw new Error('proxy needs a host and a port')
  return { url: u.toString(), label: `${scheme}://${u.hostname}:${u.port}`, scheme }
}
