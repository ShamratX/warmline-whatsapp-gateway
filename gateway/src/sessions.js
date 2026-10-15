// One isolated Baileys session per account, each in its own folder.
// Never re-links by itself: a logged-out, banned or replaced session stays
// down until the dashboard asks for a new QR.

import fs from 'node:fs'
import https from 'node:https'
import path from 'node:path'
import { pipeline } from 'node:stream/promises'
import makeWASocket, {
  ALL_WA_PATCH_NAMES,
  Browsers,
  downloadMediaMessage,
  WAMessageStubType,
  proto,
  isLidUser,
  makeCacheableSignalKeyStore,
  useMultiFileAuthState,
} from 'baileys'
import { execFile } from 'node:child_process'
import { promisify } from 'node:util'
import ffmpegPath from 'ffmpeg-static'
import { HttpsProxyAgent } from 'https-proxy-agent'
import QRCode from 'qrcode'
import { SocksProxyAgent } from 'socks-proxy-agent'
import {
  backoffMs,
  closeAction,
  isIgnoredJid,
  jidToPhone,
  mediaOf,
  messageText,
  parseProxy,
  phoneToJid,
  quoteOptions,
  vcardFor,
  quotedOf,
  reactionOf,
  safeMediaName,
  statusWord,
  typingMs,
  validAccountId,
} from './util.js'

const SENT_MEMORY = 2000 // ids of our own sends kept to tell bot sends from hand-typed ones
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const PROXY_FILE = 'proxy.json'
const MAX_DOWNLOAD = 2 * 1024 ** 3 // WhatsApp's own limit for a file; saved to disk as it arrives, never held in memory
const HISTORY_WORKERS = 3 // old files downloaded at the same time
const MAX_AVATAR = 2 * 1024 * 1024
const PRESENCE_LOOK_MS = 90 * 1000 // shown online this long after the last "a chat is open" ask (the page asks every minute)
const run = promisify(execFile)

// Browser recordings (WebM / MP4) -> OGG Opus mono, the only format WhatsApp plays as a voice note.
export async function toVoiceNote(input) {
  if (!ffmpegPath) throw httpError(500, 'ffmpeg missing: run npm install in gateway/')
  const out = `${input}.ogg`
  await run(ffmpegPath, ['-y', '-loglevel', 'error', '-i', input, '-vn', '-ac', '1', '-ar', '48000',
    '-c:a', 'libopus', '-b:a', '32k', '-application', 'voip', out], { timeout: 60000 })
  return out
}
const DEVICE_CACHE_MS = 30 * 60 * 1000 // Baileys' default is 5 min; each miss costs a server round trip per send

// Minimal TTL cache for Baileys' recipient device lists (get/set/del/flushAll interface).
class TtlCache {
  constructor(ttlMs) {
    this.ttl = ttlMs
    this.map = new Map()
  }

  get(key) {
    const hit = this.map.get(key)
    if (!hit) return undefined
    if (hit.until < Date.now()) {
      this.map.delete(key)
      return undefined
    }
    return hit.value
  }

  set(key, value) {
    this.map.set(key, { value, until: Date.now() + this.ttl })
    return true
  }

  del(key) {
    return this.map.delete(key)
  }

  flushAll() {
    this.map.clear()
  }
}

// The account's own proxy lives next to its session (owner-only file), so a
// gateway restart reconnects through the same IP before the dashboard is up.
function readProxy(dir) {
  try {
    return parseProxy(JSON.parse(fs.readFileSync(path.join(dir, PROXY_FILE), 'utf8')).url)
  } catch (err) {
    if (err.code === 'ENOENT') return null
    throw err
  }
}

export function saveProxy(dir, raw) {
  const proxy = parseProxy(raw)
  const file = path.join(dir, PROXY_FILE)
  if (!proxy) {
    fs.rmSync(file, { force: true })
    return null
  }
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 })
  fs.writeFileSync(file, JSON.stringify({ url: proxy.url }), { mode: 0o600 })
  return proxy
}

function fetchBuffer(url, agent, limit) {
  return new Promise((resolve, reject) => {
    const req = https.get(url, { agent, timeout: 8000 }, (res) => {
      if (res.statusCode !== 200) { res.resume(); return reject(httpError(404, 'no picture')) }
      const chunks = []
      let size = 0
      res.on('data', (c) => {
        size += c.length
        if (size > limit) { req.destroy(); reject(httpError(413, 'picture too big')) } else chunks.push(c)
      })
      res.on('end', () => resolve(Buffer.concat(chunks)))
      res.on('error', reject)
    })
    req.on('timeout', () => req.destroy(new Error('picture timeout')))
    req.on('error', reject)
  })
}

function proxyAgent(proxy) {
  if (!proxy) return undefined
  return proxy.scheme.startsWith('socks') ? new SocksProxyAgent(proxy.url) : new HttpsProxyAgent(proxy.url)
}

class Session {
  constructor(manager, id) {
    this.manager = manager
    this.id = id
    this.dir = path.join(manager.sessionsDir, id)
    this.sock = null
    this.state = 'stopped'
    this.qr = null
    this.phone = null
    this.connectedAt = null
    this.lastError = null
    this.restrictedUntil = null
    this.attempt = 0
    this.everLinked = fs.existsSync(path.join(this.dir, 'creds.json'))
    this.wanted = false // true while the session should stay up
    this.timer = null
    this.sent = new Map() // message id -> proto message (for retries) / bot-send marker
    this.watched = new Set() // chats whose online / typing status we follow (WhatsApp forgets them on every reconnect)
    this.sentAt = new Map() // message id -> real send time of a message the phone has to resend (see onMessages)
    this.sendChain = Promise.resolve()
    this.devices = new TtlCache(DEVICE_CACHE_MS)
    try {
      this.proxy = readProxy(this.dir)
      this.proxyError = null
    } catch (err) {
      this.proxy = null
      this.proxyError = err.message // connect() refuses to run until it is fixed
    }
  }

  info() {
    return {
      id: this.id,
      state: this.state,
      phone: this.phone,
      connected_at: this.connectedAt,
      last_error: this.lastError,
      restricted_until: this.restrictedUntil,
      has_qr: Boolean(this.qr),
      linked: this.everLinked,
      proxy: this.proxy?.label || null,
    }
  }

  setState(state, extra = {}) {
    this.state = state
    this.manager.emit({ type: 'connection', account: this.id, state, phone: this.phone, ...extra })
  }

  async start() {
    this.wanted = true
    if (this.sock || this.timer) return
    await this.connect()
  }

  async connect() {
    this.timer = null
    if (!this.wanted) return
    if (this.proxyError) throw new Error(`proxy setting is broken: ${this.proxyError}`)
    fs.mkdirSync(this.dir, { recursive: true, mode: 0o700 })
    const { state, saveCreds } = await useMultiFileAuthState(this.dir)
    const logger = this.manager.baileysLogger
    const agent = proxyAgent(this.proxy) // never undefined when a proxy is set: no direct fallback
    const sock = makeWASocket({
      agent,
      fetchAgent: agent,
      userDevicesCache: this.devices,
      auth: { creds: state.creds, keys: makeCacheableSignalKeyStore(state.keys, logger) },
      logger,
      // Linked like WhatsApp Web (Chrome). Measured on real numbers (2026-10-08): the phone answers "send me older
      // messages" only for a web-type link; links of the desktop type (Mac OS / Ubuntu 'Desktop') got no answer at
      // all, and their full-history part came empty. Mac OS or Windows 'Desktop' with full sync is refused (428).
      browser: Browsers.macOS('Chrome'),
      markOnlineOnConnect: false,
      // The phone sends all its chat history once, when the number is first linked. Every part is accepted.
      syncFullHistory: true,
      shouldSyncHistoryMessage: () => true,
      getMessage: async (key) => this.sent.get(key.id)?.message || undefined,
    })
    this.sock = sock
    this.setState(this.everLinked ? 'connecting' : 'linking')

    sock.ev.on('creds.update', saveCreds)
    sock.ev.on('connection.update', (u) => this.onConnection(sock, u))
    sock.ev.on('messages.upsert', (u) => this.onMessages(sock, u).catch((e) => this.manager.log.error(`[${this.id}] upsert: ${e.message}`)))
    sock.ev.on('messages.update', (updates) => this.onUpdates(updates))
    // WhatsApp's own time comes with every login: how far this computer's clock is off, so messages sent from
    // here are stamped in WhatsApp's time and sort right next to the ones that come in, even with a wrong clock.
    sock.ws.on('CB:success', (node) => {
      const t = Number(node?.attrs?.t)
      if (t > 0) this.manager.emit({ type: 'clock', account: this.id, offset_ms: t * 1000 - Date.now() })
    })
    sock.ev.on('chats.update', (updates) => this.onChatsUpdate(sock, updates).catch(() => {}))
    sock.ev.on('messaging-history.set', (h) => this.onHistory(sock, h).catch((e) => this.manager.log.error(`[${this.id}] history: ${e.message}`)))
    sock.ev.on('contacts.upsert', (list) => this.onContacts(sock, list).catch((e) => this.manager.log.error(`[${this.id}] contacts: ${e.message}`)))
    sock.ev.on('contacts.update', (list) => this.onContacts(sock, list).catch((e) => this.manager.log.error(`[${this.id}] contacts: ${e.message}`)))
    sock.ev.on('presence.update', (u) => this.onPresence(sock, u).catch(() => {}))
    sock.ev.on('call', (calls) => this.onCalls(sock, calls).catch((e) => this.manager.log.error(`[${this.id}] call: ${e.message}`)))
  }

  async onConnection(sock, update) {
    if (sock !== this.sock) return
    const { connection, lastDisconnect, qr, reachoutTimeLock } = update
    if (qr) {
      this.qr = qr
      this.setState('qr')
    }
    if (reachoutTimeLock) {
      const active = Boolean(reachoutTimeLock.isActive)
      this.restrictedUntil = active ? (reachoutTimeLock.timeEnforcementEnds?.toISOString?.() || null) : null
      this.manager.emit({
        type: 'restriction',
        account: this.id,
        active,
        until: this.restrictedUntil,
        kind: reachoutTimeLock.enforcementType || null,
      })
    }
    if (connection === 'open') {
      this.qr = null
      this.attempt = 0
      this.everLinked = true
      this.lastError = null
      this.phone = jidToPhone(sock.user?.id?.replace(/:\d+@/, '@')) || this.phone
      this.connectedAt = new Date().toISOString()
      this.setState('connected', { connected_at: this.connectedAt })
      // Follow the same chats again, so online / typing keeps working after a reconnect or restart.
      for (const jid of this.watched) sock.presenceSubscribe(jid).catch(() => {})
    }
    if (connection === 'close') {
      const code = lastDisconnect?.error?.output?.statusCode
      this.lastError = `${lastDisconnect?.error?.message || 'closed'}${code ? ` (${code})` : ''}`
      this.sock = null
      this.qr = null
      this.connectedAt = null
      if (!this.wanted) {
        this.setState('stopped')
        return
      }
      const next = closeAction(code, this.everLinked)
      this.manager.log.warn(`[${this.id}] closed: ${this.lastError} -> ${next.state}`)
      if (next.action === 'stop') {
        this.wanted = false
        this.setState(next.state, { error: this.lastError, code })
        return
      }
      const wait = next.action === 'restart' ? 1000 : backoffMs(this.attempt++)
      this.setState(next.state, { error: this.lastError, code, retry_in_ms: wait })
      this.timer = setTimeout(() => this.connect().catch((e) => this.fail(e)), wait)
      this.timer.unref?.()
    }
  }

  fail(err) {
    this.lastError = err.message
    this.sock = null
    this.manager.log.error(`[${this.id}] connect failed: ${err.message}`)
    const wait = backoffMs(this.attempt++)
    this.setState('reconnecting', { error: err.message, retry_in_ms: wait })
    this.timer = setTimeout(() => this.connect().catch((e) => this.fail(e)), wait)
    this.timer.unref?.()
  }

  // A chat JID -> '+phone'. New WhatsApp addressing uses LIDs; map them back.
  async phoneOf(sock, key) {
    const jid = key.remoteJid
    if (!isLidUser(jid)) return jidToPhone(jid)
    if (key.remoteJidAlt) return jidToPhone(key.remoteJidAlt)
    try {
      const pn = await sock.signalRepository?.lidMapping?.getPNForLID(jid)
      return jidToPhone(pn)
    } catch {
      return null
    }
  }

  async onMessages(sock, { messages, type }) {
    if (type !== 'notify' && type !== 'append') return
    for (const msg of messages) {
      const key = msg.key || {}
      if (isIgnoredJid(key.remoteJid)) continue
      // Could not be read yet (after time offline): the phone resends it later, stamped with the resend
      // time. Keep the real send time from this placeholder so the chat stays in the right order.
      if (msg.messageStubType === WAMessageStubType.CIPHERTEXT && key.id) {
        const ts = Number(msg.messageTimestamp) || Math.floor(Date.now() / 1000)
        this.sentAt.set(key.id, ts)
        if (this.sentAt.size > 5000) this.sentAt.delete(this.sentAt.keys().next().value)
        // Like WhatsApp Web: the chat shows "waiting for this message" until it can be read.
        if (!key.fromMe) {
          const phone = await this.phoneOf(sock, key)
          if (phone) this.manager.emit({ type: 'message_waiting', account: this.id, phone, wa_id: key.id, at: new Date(ts * 1000).toISOString() })
        }
        continue
      }
      const reaction = reactionOf(msg.message)
      const text = reaction ? null : messageText(msg.message)
      if (!reaction && text === null) continue
      const phone = await this.phoneOf(sock, key)
      if (!phone) continue
      const sentAt = this.sentAt.get(key.id)
      if (sentAt) this.sentAt.delete(key.id)
      const ts = sentAt || Number(msg.messageTimestamp) || 0
      const at = ts ? new Date(ts * 1000).toISOString() : new Date().toISOString()
      if (reaction) {
        // Shown as a badge on the reacted message, like in WhatsApp (by them, or by a person on the phone).
        this.manager.emit({ type: 'reaction', account: this.id, phone, wa_id: reaction.target, emoji: reaction.emoji, from_me: Boolean(key.fromMe), at })
        continue
      }
      if (key.fromMe && this.sent.has(key.id)) continue // our own send echoing back
      // Photos, videos, voice notes, documents, stickers: saved to the media folder. 'append' = sent from
      // your phone or caught up after time offline; those need their file too.
      const media = mediaOf(msg.message)
      let file = null
      if (media) file = await this.saveMedia(sock, msg, media).catch((e) => { this.manager.log.warn(`[${this.id}] media: ${e.message}`); return null })
      const body = file ? media.caption : text
      const quoted = quotedOf(msg.message)
      const extra = {
        ...(file ? { media: file, media_type: media.kind } : {}),
        ...(quoted ? { quote_id: quoted.id, quote_text: quoted.text } : {}),
      }
      if (key.fromMe) {
        // Typed on the phone or WhatsApp Web by a person: the chat is theirs now.
        this.manager.emit({ type: 'outgoing_manual', account: this.id, phone, text: body, wa_id: key.id, at, ...extra })
      } else {
        const name = typeof msg.pushName === 'string' ? msg.pushName.slice(0, 80) : null
        this.manager.emit({ type: 'message', account: this.id, phone, text: body, wa_id: key.id, at, name, jid: key.remoteJid, ...extra })
      }
    }
  }

  async saveMedia(sock, msg, media) {
    const dir = this.manager.mediaDir
    if (!dir || (media.size && media.size > MAX_DOWNLOAD)) return null
    fs.mkdirSync(dir, { recursive: true, mode: 0o700 })
    const name = safeMediaName(media.kind, media.fileName, media.mimetype)
    const file = path.join(dir, name)
    const part = `${file}.part` // the dashboard and the cloud copy only ever see finished files
    try {
      const stream = await (this.manager.downloadMedia || downloadMediaMessage)(msg, 'stream', {}, { logger: this.manager.baileysLogger, reuploadRequest: sock.updateMediaMessage })
      await pipeline(stream, fs.createWriteStream(part, { mode: 0o600 }))
      if (!fs.statSync(part).size) throw new Error('empty file')
      fs.renameSync(part, file)
    } catch (err) {
      fs.rmSync(part, { force: true }) // never leave half a file
      throw err
    }
    return name
  }

  // Typing / online / last seen of someone we subscribed to (live only, never queued).
  async onPresence(sock, { id, presences }) {
    if (isIgnoredJid(id)) return
    const phone = await this.phoneOf(sock, { remoteJid: id })
    if (!phone) return
    for (const p of Object.values(presences || {})) {
      this.manager.emitLive({ type: 'presence', account: this.id, phone, state: p?.lastKnownPresence || 'unavailable', last_seen: p?.lastSeen || null })
    }
  }

  // Calls cannot be answered here; the chat only gets a line "missed call" and the dashboard can alert you.
  async onCalls(sock, calls) {
    for (const c of calls || []) {
      if (c.isGroup) continue
      const phone = await this.phoneOf(sock, { remoteJid: c.chatId || c.from })
      if (!phone) continue
      this.manager.emit({
        type: 'call', account: this.id, phone, call_id: c.id, status: c.status, video: Boolean(c.isVideo),
        at: c.date ? new Date(c.date).toISOString() : undefined,
      })
    }
  }

  // "Load older messages": ask the phone for the messages before the oldest one we have in this chat.
  // The answer comes later through onHistory.
  async loadOlder(phone, jid, oldest, count) {
    const sock = this.needLive()
    const chat = typeof jid === 'string' && /@(s\.whatsapp\.net|lid)$/.test(jid) ? jid : phoneToJid(phone)
    if (!chat) throw httpError(400, 'invalid phone')
    if (!oldest || typeof oldest.id !== 'string' || !(Number(oldest.ts) > 0)) throw httpError(400, 'no message to start from')
    const n = Math.max(1, Math.min(50, Number(count) || 50))
    // The phone keeps many chats under their new "LID" address and does not answer for the plain phone address.
    let target = chat
    if (/@s\.whatsapp\.net$/.test(chat)) {
      const lid = await sock.signalRepository?.lidMapping?.getLIDForPN?.(chat).catch(() => null)
      if (lid) target = lid.replace(/:\d+@/, '@')
    }
    await sock.fetchMessageHistory(n, { remoteJid: target, id: oldest.id, fromMe: Boolean(oldest.from_me) }, Number(oldest.ts) * 1000)
    return { ok: true, count: n }
  }

  // Older messages from the phone: the answer to "Load older messages" (ON_DEMAND), or the whole history it
  // sends once when the number is first linked. Saved quietly: no alerts, no unread.
  async onHistory(sock, { messages, chats, contacts, syncType, lidPnMappings }) {
    if (contacts?.length) await this.onContacts(sock, contacts)
    const onDemand = syncType === proto.HistorySync.HistorySyncType.ON_DEMAND
    const names = new Map((chats || []).map((c) => [c.id, c.name || c.displayName || '']))
    const unread = new Map((chats || []).map((c) => [c.id, Math.max(0, Number(c.unreadCount) || 0)])) // what the phone has not read yet
    const pnOfLid = new Map((lidPnMappings || []).map((m) => [m.lid, m.pn]))
    for (const c of chats || []) if (c.pnJid && /@lid$/.test(c.id)) pnOfLid.set(c.id, c.pnJid)
    const seen = { messages: (messages || []).length, chats: (chats || []).length, saved: 0, noText: 0, noNumber: 0, ignored: 0 } // for the log: what the phone sent, what we kept
    if (onDemand) {
      // The phone answered for these chats (even when the answer holds no text): the dashboard knows it can stop waiting.
      const ids = new Set([...(chats || []).map((c) => c.id), ...(messages || []).map((m) => m.key?.remoteJid)].filter(Boolean))
      const phones = new Set()
      for (const jid of ids) { if (!isIgnoredJid(jid)) { const phone = await this.phoneOf(sock, { remoteJid: jid }); if (phone) phones.add(phone) } }
      if (phones.size) this.manager.emit({ type: 'history_answered', account: this.id, phones: [...phones] })
    }
    const byChat = new Map()
    const files = [] // old photos, videos and documents: their files are fetched after the texts are saved
    // The oldest message of each chat, of any kind (a "missed call" or "messages are encrypted" note included): where the
    // next ask for older messages starts, even for a chat with no text at all yet.
    const anchors = new Map()
    const resolve = (key) => this.phoneOf(sock, key.remoteJidAlt || !pnOfLid.has(key.remoteJid) ? key : { ...key, remoteJidAlt: pnOfLid.get(key.remoteJid) })
    const entry = (phone, jid) => {
      if (!byChat.has(phone)) byChat.set(phone, { jid, name: names.get(jid) || '', unread: unread.get(jid) || 0, messages: [] })
      return byChat.get(phone)
    }
    for (const msg of messages || []) {
      const key = msg.key || {}
      if (!key.id || isIgnoredJid(key.remoteJid)) { seen.ignored += 1; continue }
      const ts = Number(msg.messageTimestamp) || 0
      if (ts && key.remoteJid) {
        const known = anchors.get(key.remoteJid)
        if (!known || ts < known.ts) anchors.set(key.remoteJid, { id: key.id, from_me: Boolean(key.fromMe), ts, alt: key.remoteJidAlt })
      }
      const text = messageText(msg.message)
      if (text === null || reactionOf(msg.message)) { seen.noText += 1; continue }
      const phone = await resolve(key)
      if (!phone) { seen.noNumber += 1; continue }
      if (!ts) continue
      seen.saved += 1
      const media = mediaOf(msg.message)
      const quoted = quotedOf(msg.message)
      const event = {
        type: 'history_message', account: this.id, phone, wa_id: key.id, from_me: Boolean(key.fromMe),
        text: media ? media.caption || '' : text, at: new Date(ts * 1000).toISOString(),
        ...(key.fromMe && statusWord(msg.status) ? { status: statusWord(msg.status) } : {}), // the phone's tick for it
        ...(media ? { media_type: media.kind } : {}),
        ...(media?.fileName ? { file_name: media.fileName.slice(0, 120) } : {}),
        ...(quoted ? { quote_id: quoted.id, quote_text: quoted.text } : {}),
      }
      if (media) files.push({ msg, media, phone, wa_id: key.id, ts })
      if (onDemand) { this.manager.emit(event); continue }
      entry(phone, key.remoteJid).messages.push(event)
    }
    // Every chat the phone listed, also the ones with nothing to show yet (only a call or a note in this part, or no
    // message at all): the chat list then matches the phone, and old messages can still be asked for each one.
    const stamps = new Map((chats || []).map((c) => [c.id, Number(c.conversationTimestamp) || 0]))
    const anchorOf = (a) => (a ? { id: a.id, from_me: a.from_me, at: new Date(a.ts * 1000).toISOString() } : undefined)
    for (const jid of new Set([...stamps.keys(), ...anchors.keys()])) {
      if (isIgnoredJid(jid)) continue
      const phone = await resolve({ remoteJid: jid, remoteJidAlt: anchors.get(jid)?.alt })
      if (!phone) continue
      const anchor = anchors.get(jid)
      if (onDemand) {
        if (anchor) this.manager.emit({ type: 'history_anchor', account: this.id, phone, anchor: anchorOf(anchor) })
        continue
      }
      const chat = entry(phone, jid)
      if (anchor && (!chat.anchor || anchor.ts < chat.anchor.ts)) chat.anchor = anchor
      const stamp = stamps.get(jid) || 0
      if (stamp > (chat.stamp || 0)) chat.stamp = stamp
    }
    // The first-link history can be tens of thousands of messages: sent as a few big events, not one each.
    for (const [phone, chat] of byChat) {
      const extra = {
        ...(chat.unread ? { unread: chat.unread } : {}),
        ...(chat.anchor ? { anchor: anchorOf(chat.anchor) } : {}),
        ...(chat.stamp ? { last_at: new Date(chat.stamp * 1000).toISOString() } : {}),
      }
      for (let i = 0; i < Math.max(1, chat.messages.length); i += 200) {
        this.manager.emit({
          type: 'history_batch', account: this.id, phone, jid: chat.jid, name: chat.name, ...extra,
          messages: chat.messages.slice(i, i + 200).map(({ type, account, phone: _p, ...rest }) => rest),
        })
      }
    }
    this.manager.log.info(`[${this.id}] history ${proto.HistorySync.HistorySyncType[syncType] ?? syncType}: ${seen.chats} chats, ${seen.messages} messages sent by the phone, ${seen.saved} kept, ${seen.noText} not text (system notes), ${seen.noNumber} without a phone number, ${seen.ignored} groups/broadcasts`)
    this.queueHistoryFiles(sock, files)
  }

  // The files of old messages, every one, newest first, a few at a time in the background (the texts are already
  // saved). A file WhatsApp no longer has is skipped after two tries: that message keeps its label.
  queueHistoryFiles(sock, files) {
    this.fileQueue = [...(this.fileQueue || []), ...files].sort((a, b) => b.ts - a.ts)
    this.fileWorkers ||= 0
    while (this.fileWorkers < HISTORY_WORKERS && this.fileQueue.length) {
      this.fileWorkers += 1
      this.runFileWorker(sock).catch((e) => this.manager.log.warn(`[${this.id}] history files: ${e.message}`)).finally(() => { this.fileWorkers -= 1 })
    }
  }

  async runFileWorker(sock) {
    for (let f = this.fileQueue.shift(); f; f = this.fileQueue.shift()) {
      if (sock !== this.sock) { this.fileQueue = []; return } // the number reconnected: the next history sync fills it again
      let name = null
      for (let attempt = 0; attempt < 2 && !name; attempt += 1) name = await this.saveMedia(sock, f.msg, f.media).catch(() => null)
      if (name) this.manager.emit({ type: 'history_media', account: this.id, phone: f.phone, wa_id: f.wa_id, media: name, media_type: f.media.kind, text: f.media.caption || '' })
    }
  }

  // Names from the phone's address book (the name you saved) and the name they set themselves, like the contact
  // card in WhatsApp. The dashboard keeps them for chats that exist now or are imported later.
  async onContacts(sock, list) {
    const items = []
    for (const c of list || []) {
      const jid = c.phoneNumber || c.id
      if (!jid || isIgnoredJid(jid)) continue
      const saved = String(c.name || '').trim().slice(0, 120)
      const own = String(c.notify || c.verifiedName || '').trim().slice(0, 120)
      const user = String(c.username || '').trim().replace(/^@/, '').slice(0, 60)
      if (!saved && !own && !user) continue
      const phone = await this.phoneOf(sock, { remoteJid: jid, remoteJidAlt: c.phoneNumber })
      if (phone) items.push({ phone, ...(saved ? { name: saved } : {}), ...(own ? { notify: own } : {}), ...(user ? { username: user } : {}) })
    }
    for (let i = 0; i < items.length; i += 200) this.manager.emit({ type: 'contact_names', account: this.id, items: items.slice(i, i + 200) })
  }

  // A chat read on another device (phone, WhatsApp Web, desktop): WhatsApp tells every linked device.
  async onChatsUpdate(sock, updates) {
    for (const u of updates || []) {
      if (u?.unreadCount !== 0 || !u.id || isIgnoredJid(u.id)) continue
      const phone = await this.phoneOf(sock, { remoteJid: u.id })
      this.manager.emit({ type: 'chat_read', account: this.id, jid: u.id, ...(phone ? { phone } : {}) }) // the dashboard finds it by address too
    }
  }

  onUpdates(updates) {
    for (const { key, update } of updates) {
      if (!key) continue
      if (update?.messageStubType === WAMessageStubType.REVOKE) {
        this.manager.emit({ type: 'message_deleted', account: this.id, wa_id: key.id, from_me: Boolean(key.fromMe) })
        continue
      }
      const edited = update?.message?.editedMessage?.message
      if (edited) {
        const text = messageText(edited)
        if (text !== null) this.manager.emit({ type: 'message_edited', account: this.id, wa_id: key.id, text, from_me: Boolean(key.fromMe) })
        continue
      }
      // Their message read on another of your devices (phone, WhatsApp Web): WhatsApp sends a read-self receipt.
      if (!key.fromMe && statusWord(update?.status) === 'read') {
        this.manager.emit({ type: 'read_self', account: this.id, wa_id: key.id })
        continue
      }
      if (!key.fromMe || update?.status === undefined || update.status === null) continue
      const status = statusWord(update.status)
      if (status) this.manager.emit({ type: 'receipt', account: this.id, wa_id: key.id, status })
    }
  }

  // A new WhatsApp group from this number. People whose privacy settings refuse it are left out by WhatsApp.
  async createGroup(subject, phones) {
    const sock = this.needLive()
    const name = String(subject || '').trim().slice(0, 100)
    const jids = [...new Set((Array.isArray(phones) ? phones : []).map((p) => phoneToJid(p)).filter(Boolean))]
    if (!name || !jids.length) throw httpError(400, 'a group needs a name and people')
    const meta = await sock.groupCreate(name, jids)
    return { ok: true, id: meta.id, subject: meta.subject, added: Math.max(0, (meta.participants || []).length - 1) }
  }

  needLive() {
    if (this.state !== 'connected' || !this.sock) throw httpError(409, `account is ${this.state}`)
    return this.sock
  }

  // "Sync": ask WhatsApp for what changed in the phone's lists since the last time (saved names, chats read, pinned,
  // muted). The answers arrive as the usual events. Old messages are asked separately by the dashboard.
  async resync() {
    const sock = this.needLive()
    await Promise.race([
      sock.resyncAppState(ALL_WA_PATCH_NAMES, false),
      new Promise((_, reject) => setTimeout(() => reject(httpError(504, 'the phone did not answer in time')), 45000)),
    ])
    return { ok: true }
  }

  // "typing…" in their chat while a person types here (on = false: stopped).
  async typing(phone, on) {
    const sock = this.needLive()
    const jid = phoneToJid(phone)
    if (!jid) throw httpError(400, 'invalid phone')
    await sock.sendPresenceUpdate(on ? 'composing' : 'paused', jid)
    return { ok: true }
  }

  async subscribePresence(phone) {
    const sock = this.needLive()
    const jid = phoneToJid(phone)
    if (!jid) throw httpError(400, 'invalid phone')
    // WhatsApp only tells online / typing / last seen to a device that is online itself. Like WhatsApp Web with
    // its tab open: online while a chat of this number is being looked at (the page asks again every minute),
    // offline again a little after it stops asking.
    if (!this.lookingUntil) await sock.sendPresenceUpdate('available').catch(() => {})
    this.lookingUntil = Date.now() + PRESENCE_LOOK_MS
    clearTimeout(this.lookingTimer)
    this.lookingTimer = setTimeout(() => {
      this.lookingUntil = 0
      this.sock?.sendPresenceUpdate('unavailable').catch(() => {})
    }, PRESENCE_LOOK_MS)
    // Many chats now live under WhatsApp's "LID" address: watch both it and the phone address.
    const lid = await sock.signalRepository?.lidMapping?.getLIDForPN?.(jid).catch(() => null)
    for (const target of [jid, lid ? lid.replace(/:\d+@/, '@') : null].filter(Boolean)) {
      this.watched.add(target)
      if (this.watched.size > 200) this.watched.delete(this.watched.values().next().value)
      await sock.presenceSubscribe(target)
    }
    return { ok: true }
  }

  // Is this number on WhatsApp? (The account's own connection asks; nothing is sent to the person.)
  async onWhatsApp(phone) {
    const sock = this.needLive()
    const jid = phoneToJid(phone)
    if (!jid) throw httpError(400, 'invalid phone')
    const [hit] = (await sock.onWhatsApp(jid)) || []
    return { exists: Boolean(hit?.exists) }
  }

  // Profile picture, fetched through the account's own proxy and saved as avatar-<digits>.jpg.
  async avatar(phone) {
    const sock = this.needLive()
    const jid = phoneToJid(phone)
    if (!jid || !this.manager.mediaDir) throw httpError(400, 'invalid request')
    let url
    try {
      url = await sock.profilePictureUrl(jid, 'preview')
    } catch {
      throw httpError(404, 'no picture')
    }
    if (!url) throw httpError(404, 'no picture')
    const data = await fetchBuffer(url, proxyAgent(this.proxy), MAX_AVATAR)
    fs.mkdirSync(this.manager.mediaDir, { recursive: true, mode: 0o700 })
    const name = `avatar-${jid.split('@')[0]}.jpg`
    fs.writeFileSync(path.join(this.manager.mediaDir, name), data, { mode: 0o600 })
    return { file: name }
  }

  async about(phone) {
    const sock = this.needLive()
    const jid = phoneToJid(phone)
    if (!jid) throw httpError(400, 'invalid phone')
    const list = await sock.fetchStatus(jid).catch(() => null)
    const status = list?.[0]?.status
    return { about: typeof status?.status === 'string' ? status.status : '', set_at: status?.setAt ? new Date(status.setAt).toISOString() : null }
  }

  // Block or unblock a contact on WhatsApp.
  async block(phone, on) {
    const sock = this.needLive()
    const jid = phoneToJid(phone)
    if (!jid) throw httpError(400, 'invalid phone')
    await sock.updateBlockStatus(jid, on ? 'block' : 'unblock')
    return { ok: true }
  }

  // The chat was read: blue ticks for the customer, and the chat is marked read on the phone and
  // WhatsApp Web too. jid = the exact address the messages came from (phone numbers and LIDs differ).
  async markRead(phone, ids, jid, last) {
    const sock = this.needLive()
    const chat = typeof jid === 'string' && /@(s\.whatsapp\.net|lid)$/.test(jid) ? jid : phoneToJid(phone)
    if (!chat) throw httpError(400, 'invalid phone')
    const keys = (Array.isArray(ids) ? ids : []).slice(0, 100).filter((id) => typeof id === 'string').map((id) => ({ remoteJid: chat, id, fromMe: false }))
    if (keys.length) await sock.readMessages(keys)
    let synced = false
    if (last && typeof last.id === 'string' && Number(last.ts) > 0) {
      try {
        await sock.chatModify({ markRead: true, lastMessages: [{ key: { remoteJid: chat, id: last.id, fromMe: Boolean(last.from_me) }, messageTimestamp: Number(last.ts) }] }, chat)
        synced = true
      } catch (err) {
        this.manager.log.warn(`[${this.id}] mark chat read on the phone failed: ${err.message}`)
      }
    }
    return { ok: true, count: keys.length, synced }
  }

  // Photo / video / document from the dashboard's media folder (never any other path).
  async sendMedia({ phone, file, kind, mimetype, filename, caption, quote = null, viewOnce = false }) {
    if (this.state !== 'connected' || !this.sock) throw httpError(409, `account is ${this.state}`)
    const jid = phoneToJid(phone)
    if (!jid) throw httpError(400, 'invalid phone')
    const dir = this.manager.mediaDir
    if (!dir) throw httpError(400, 'media folder not configured')
    const full = path.resolve(dir, String(file || ''))
    if (path.dirname(full) !== path.resolve(dir) || !fs.existsSync(full)) throw httpError(400, 'file not found')
    const text = typeof caption === 'string' && caption.trim() ? caption : undefined
    let content
    if (kind === 'voice') {
      const ogg = await toVoiceNote(full)
      content = { audio: fs.readFileSync(ogg), mimetype: 'audio/ogg; codecs=opus', ptt: true }
      fs.rmSync(ogg, { force: true })
    } else if (kind === 'audio') content = { audio: fs.readFileSync(full), mimetype: mimetype || 'audio/mpeg' }
    else if (kind === 'sticker') content = { sticker: fs.readFileSync(full), mimetype: 'image/webp' }
    else if (kind === 'image') content = { image: fs.readFileSync(full), caption: text, mimetype, viewOnce: Boolean(viewOnce) }
    else if (kind === 'video') content = { video: fs.readFileSync(full), caption: text, mimetype, viewOnce: Boolean(viewOnce) }
    else content = { document: fs.readFileSync(full), mimetype: mimetype || 'application/octet-stream', fileName: filename || 'file', caption: text }
    const msg = await this.sock.sendMessage(jid, content, quoteOptions(jid, quote))
    const id = msg?.key?.id
    if (!id) throw httpError(502, 'WhatsApp returned no message id')
    this.remember(id, msg.message)
    return { wa_id: id, at: new Date().toISOString() }
  }

  async sendPlace(phone, { lat, lng, name, address }, quote = null) {
    const sock = this.needLive()
    const jid = phoneToJid(phone)
    if (!jid || !Number.isFinite(lat) || !Number.isFinite(lng)) throw httpError(400, 'invalid location')
    const msg = await sock.sendMessage(jid, { location: { degreesLatitude: lat, degreesLongitude: lng, name: name || undefined, address: address || undefined } }, quoteOptions(jid, quote))
    return this.sentResult(msg)
  }

  async sendContact(phone, name, number, quote = null) {
    const sock = this.needLive()
    const jid = phoneToJid(phone)
    if (!jid || !String(name || '').trim() || !phoneToJid(number)) throw httpError(400, 'invalid contact')
    const msg = await sock.sendMessage(jid, { contacts: { displayName: String(name).trim().slice(0, 60), contacts: [{ vcard: vcardFor(name, number) }] } }, quoteOptions(jid, quote))
    return this.sentResult(msg)
  }

  async sendPoll(phone, question, options, multiple, quote = null) {
    const sock = this.needLive()
    const jid = phoneToJid(phone)
    const values = Array.isArray(options) ? options.map((o) => String(o).trim()).filter(Boolean) : []
    if (!jid || !String(question || '').trim() || values.length < 2 || values.length > 12) throw httpError(400, 'invalid poll')
    const msg = await sock.sendMessage(jid, { poll: { name: String(question).trim().slice(0, 255), values, selectableCount: multiple ? values.length : 1 } }, quoteOptions(jid, quote))
    return this.sentResult(msg)
  }

  sentResult(msg) {
    const id = msg?.key?.id
    if (!id) throw httpError(502, 'WhatsApp returned no message id')
    this.remember(id, msg.message)
    return { wa_id: id, at: new Date().toISOString() }
  }

  // React to a message with an emoji ('' takes the reaction back).
  // The address of the chat a message lives in: the one the dashboard knows (often the new "LID" address), else
  // the plain phone address. A delete / edit / reaction with the wrong address is ignored by WhatsApp.
  chatJid(phone, jid) {
    return typeof jid === 'string' && /@(s\.whatsapp\.net|lid)$/.test(jid) ? jid : phoneToJid(phone)
  }

  async react(phone, waId, fromMe, emoji, jid) {
    const sock = this.needLive()
    const chat = this.chatJid(phone, jid)
    if (!chat || typeof waId !== 'string' || !waId) throw httpError(400, 'invalid request')
    await sock.sendMessage(chat, { react: { text: String(emoji || '').slice(0, 16), key: { remoteJid: chat, fromMe: Boolean(fromMe), id: waId } } })
    return { ok: true }
  }

  async edit(phone, waId, text, jid) {
    const sock = this.needLive()
    const chat = this.chatJid(phone, jid)
    if (!chat || typeof waId !== 'string' || !waId || typeof text !== 'string' || !text.trim()) throw httpError(400, 'invalid request')
    await sock.sendMessage(chat, { text, edit: { remoteJid: chat, fromMe: true, id: waId } })
    return { ok: true }
  }

  async revoke(phone, waId, jid) {
    const sock = this.needLive()
    const chat = this.chatJid(phone, jid)
    if (!chat || typeof waId !== 'string' || !waId) throw httpError(400, 'invalid request')
    try {
      await sock.sendMessage(chat, { delete: { remoteJid: chat, fromMe: true, id: waId } })
    } catch (err) {
      this.manager.log.warn(`[${this.id}] delete for everyone ${waId} via ${chat} failed: ${err.message}`)
      throw err
    }
    // The same chat under its other address: WhatsApp ignores the copy that does not match the message.
    const plain = phoneToJid(phone)
    if (plain && plain !== chat) await sock.sendMessage(plain, { delete: { remoteJid: plain, fromMe: true, id: waId } }).catch(() => {})
    this.manager.log.info(`[${this.id}] delete for everyone ${waId} sent via ${chat}${plain && plain !== chat ? ` and ${plain}` : ''}`)
    return { ok: true }
  }

  remember(id, message) {
    this.sent.set(id, { message })
    if (this.sent.size > SENT_MEMORY) this.sent.delete(this.sent.keys().next().value)
  }

  // priority = a person replying from the dashboard: no typing delay, never waits
  // behind automatic campaign sends (those stay one at a time with typing shown).
  send(phone, text, typing, priority = false, quote = null) {
    const run = async () => {
      if (this.state !== 'connected' || !this.sock) throw httpError(409, `account is ${this.state}`)
      if (this.restrictedUntil && new Date(this.restrictedUntil) > new Date()) {
        throw httpError(409, `account is restricted by WhatsApp until ${this.restrictedUntil}`)
      }
      const jid = phoneToJid(phone)
      if (!jid) throw httpError(400, 'invalid phone')
      const sock = this.sock
      const wait = typingMs(text, typing)
      if (wait > 0) {
        try {
          await sock.presenceSubscribe(jid)
          await sock.sendPresenceUpdate('composing', jid)
          await sleep(wait)
          await sock.sendPresenceUpdate('paused', jid)
        } catch {
          // presence is cosmetic; the send below decides success
        }
      }
      if (sock !== this.sock) throw httpError(409, 'connection dropped before send')
      const started = Date.now()
      // linkPreview: null = never download a web page to build a preview first (that can take seconds)
      const msg = await sock.sendMessage(jid, { text, linkPreview: null }, quoteOptions(jid, quote))
      this.manager.log.info(`[${this.id}] ${priority ? 'reply' : 'campaign'} sent in ${Date.now() - started} ms` +
        (wait ? ` after ${wait} ms typing` : ''))
      const id = msg?.key?.id
      if (!id) throw httpError(502, 'WhatsApp returned no message id')
      this.remember(id, msg.message)
      return { wa_id: id, at: new Date().toISOString(), typing_ms: wait }
    }
    if (priority) return run()
    const result = this.sendChain.then(run, run)
    this.sendChain = result.catch(() => {})
    return result
  }

  // "Connect with phone number": WhatsApp shows an 8-character code to type on the phone.
  async pairingCode(phone) {
    if (this.everLinked) throw httpError(409, 'this number is already connected')
    if (!this.sock || this.state !== 'qr') throw httpError(409, 'wait until the code is ready, then try again')
    const digits = String(phone || '').replace(/\D/g, '')
    if (digits.length < 8 || digits.length > 15) throw httpError(400, 'invalid phone number')
    const code = await this.sock.requestPairingCode(digits)
    return { code: code.length === 8 ? `${code.slice(0, 4)}-${code.slice(4)}` : code }
  }

  // New proxy: save it, and reconnect through it if the session is up.
  async setProxy(raw) {
    this.proxy = saveProxy(this.dir, raw)
    this.proxyError = null
    if (!this.wanted) return
    if (this.timer) clearTimeout(this.timer)
    this.timer = null
    const sock = this.sock
    this.sock = null // the old socket's close event is ignored
    try {
      sock?.end(undefined)
    } catch {
      // already closed
    }
    this.setState(this.everLinked ? 'connecting' : 'linking')
    this.timer = setTimeout(() => this.connect().catch((e) => this.fail(e)), 2000)
    this.timer.unref?.()
  }

  async stop() {
    this.wanted = false
    if (this.timer) clearTimeout(this.timer)
    this.timer = null
    const sock = this.sock
    this.sock = null
    this.qr = null
    this.connectedAt = null
    if (sock) {
      try {
        sock.end(undefined)
      } catch {
        // already closed
      }
    }
    this.setState('stopped')
  }

  async wipe() {
    // Log out of WhatsApp (the device disappears from the phone's Linked Devices) before deleting locally
    const sock = this.sock
    if (sock) {
      try {
        await Promise.race([sock.logout(), new Promise((r) => setTimeout(r, 4000))])
      } catch {
        // already logged out or unreachable
      }
    }
    await this.stop()
    fs.rmSync(this.dir, { recursive: true, force: true })
    this.everLinked = false
    this.phone = null
    this.restrictedUntil = null
    this.lastError = null
  }
}

export function httpError(status, message) {
  const err = new Error(message)
  err.status = status
  return err
}

export class SessionManager {
  constructor({ sessionsDir, outbox, log = console, baileysLogger, mediaDir = null }) {
    this.sessionsDir = sessionsDir
    this.mediaDir = mediaDir
    this.outbox = outbox
    this.log = log
    this.baileysLogger = baileysLogger
    this.sessions = new Map()
    fs.mkdirSync(sessionsDir, { recursive: true, mode: 0o700 })
  }

  emit(event) {
    this.outbox?.push(event)
  }

  emitLive(event) {
    this.outbox?.pushLive(event)
  }

  get(id, create = false) {
    if (!validAccountId(id)) throw httpError(400, 'invalid account id')
    let s = this.sessions.get(id)
    if (!s && create) {
      s = new Session(this, id)
      this.sessions.set(id, s)
    }
    if (!s) throw httpError(404, 'unknown account')
    return s
  }

  list() {
    return [...this.sessions.values()].map((s) => s.info())
  }

  async qrImage(id) {
    const s = this.get(id)
    return s.qr ? QRCode.toDataURL(s.qr, { margin: 1, width: 600, errorCorrectionLevel: 'H' }) : null
  }

  // Resume every account that was linked before the gateway restarted.
  async resumeAll() {
    for (const name of fs.readdirSync(this.sessionsDir)) {
      if (!validAccountId(name)) continue
      if (!fs.existsSync(path.join(this.sessionsDir, name, 'creds.json'))) continue
      const s = this.get(name, true)
      s.start().catch((e) => s.fail(e))
      await sleep(3000 + Math.random() * 4000) // never connect every account at once
    }
  }

  // proxy: undefined = keep the saved one, null = direct, string = that proxy.
  async start(id, proxy) {
    const s = this.get(id, true)
    if (proxy !== undefined && !s.wanted) {
      s.proxy = saveProxy(s.dir, proxy)
      s.proxyError = null
    }
    await s.start()
    return s.info()
  }

  async relink(id, proxy) {
    const s = this.get(id, true)
    const keep = proxy === undefined ? s.proxy?.url ?? null : proxy
    await s.wipe()
    s.proxy = saveProxy(s.dir, keep)
    s.proxyError = null
    await s.start()
    return s.info()
  }

  async setProxy(id, proxy) {
    if (!validAccountId(id)) throw httpError(400, 'invalid account id')
    try {
      parseProxy(proxy)
    } catch (err) {
      throw httpError(400, err.message)
    }
    const s = this.sessions.get(id)
    if (s) await s.setProxy(proxy)
    else saveProxy(path.join(this.sessionsDir, id), proxy)
    return { ok: true, proxy: parseProxy(proxy)?.label || null }
  }

  async stop(id) {
    const s = this.get(id)
    await s.stop()
    return s.info()
  }

  async remove(id) {
    const s = this.get(id, true)
    await s.wipe()
    this.sessions.delete(id)
  }

  async stopAll() {
    await Promise.all([...this.sessions.values()].map((s) => s.stop()))
  }
}
