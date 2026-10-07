// "Is this number on WhatsApp?" checker. It has its own temporary WhatsApp login (a spare number, scanned by QR),
// completely separate from the sending accounts. Nothing is saved: Disconnect, 10 idle minutes, a crash or a
// restart all log it out and delete its session folder.

import fs from 'node:fs'
import makeWASocket, { Browsers, makeCacheableSignalKeyStore, useMultiFileAuthState } from 'baileys'
import QRCode from 'qrcode'
import { backoffMs, closeAction, phoneToJid } from './util.js'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
export const MAX_PER_JOB = 500
const MAX_RECONNECTS = 5

// Real WhatsApp socket. Tests pass their own `open` instead.
async function openSocket(dir, logger) {
  const { state, saveCreds } = await useMultiFileAuthState(dir)
  const sock = makeWASocket({
    auth: { creds: state.creds, keys: makeCacheableSignalKeyStore(state.keys, logger) },
    logger,
    browser: Browsers.macOS('Desktop'),
    markOnlineOnConnect: false,
    syncFullHistory: false,
    shouldSyncHistoryMessage: () => false,
  })
  sock.ev.on('creds.update', saveCreds)
  return sock
}

function fail(status, message) {
  const err = new Error(message)
  err.status = status
  return err
}

export class Checker {
  constructor({ dir, log = console, baileysLogger, idleMs = 10 * 60 * 1000, batch = 10, gapMs = [2000, 5000], open = openSocket, wait = sleep }) {
    this.dir = dir
    this.log = log
    this.baileysLogger = baileysLogger
    this.idleMs = idleMs
    this.batch = batch
    this.gapMs = gapMs
    this.open = open
    this.wait = wait
    this.sock = null
    this.state = 'off' // off | qr | connecting | connected
    this.qr = null
    this.phone = null
    this.error = null
    this.linked = false
    this.wanted = false
    this.attempt = 0
    this.idleTimer = null
    this.retryTimer = null
    this.idleAt = null
    this.job = null
  }

  // A session left behind by a crash is never reused: remove it when the gateway starts.
  cleanup() {
    fs.rmSync(this.dir, { recursive: true, force: true })
  }

  touch() {
    clearTimeout(this.idleTimer)
    this.idleAt = Date.now() + this.idleMs
    this.idleTimer = setTimeout(() => {
      if (this.job?.state === 'running') return this.touch() // never cut a check in the middle
      this.disconnect('idle').catch(() => {})
    }, this.idleMs)
    this.idleTimer.unref?.()
  }

  async connect() {
    this.touch()
    if (this.wanted && (this.sock || this.retryTimer)) return this.summary()
    this.wanted = true
    this.error = null
    await this.start()
    return this.summary()
  }

  async start() {
    this.retryTimer = null
    if (!this.wanted) return
    fs.mkdirSync(this.dir, { recursive: true, mode: 0o700 })
    const sock = await this.open(this.dir, this.baileysLogger)
    this.sock = sock
    this.state = this.linked ? 'connecting' : 'qr'
    sock.ev.on('connection.update', (u) => this.onConnection(sock, u))
  }

  onConnection(sock, update) {
    if (sock !== this.sock) return
    const { connection, lastDisconnect, qr } = update
    if (qr) {
      this.qr = qr
      this.state = 'qr'
    }
    if (connection === 'open') {
      this.qr = null
      this.attempt = 0
      this.linked = true
      this.error = null
      this.state = 'connected'
      this.phone = sock.user?.id ? `+${String(sock.user.id).split(/[:@]/)[0]}` : null
    }
    if (connection === 'close') {
      const code = lastDisconnect?.error?.output?.statusCode
      this.sock = null
      this.qr = null
      this.phone = null
      if (!this.wanted) return
      const next = closeAction(code, this.linked)
      if (next.action === 'stop' || this.attempt >= MAX_RECONNECTS) {
        this.error = `${lastDisconnect?.error?.message || 'closed'}${code ? ` (${code})` : ''}`
        this.disconnect('closed').catch(() => {})
        return
      }
      const delay = next.action === 'restart' ? 1000 : backoffMs(this.attempt++)
      this.state = 'connecting'
      this.retryTimer = setTimeout(() => this.start().catch((e) => this.onFailed(e)), delay)
      this.retryTimer.unref?.()
    }
  }

  onFailed(err) {
    this.error = err.message
    this.sock = null
    this.log.error(`[checker] connect failed: ${err.message}`)
    if (this.attempt >= MAX_RECONNECTS) return this.disconnect('failed').catch(() => {})
    this.retryTimer = setTimeout(() => this.start().catch((e) => this.onFailed(e)), backoffMs(this.attempt++))
    this.retryTimer.unref?.()
  }

  // Log out of WhatsApp (the device disappears from the phone's Linked devices) and delete the session.
  async disconnect(reason = 'manual') {
    this.wanted = false
    clearTimeout(this.idleTimer)
    clearTimeout(this.retryTimer)
    this.idleTimer = this.retryTimer = null
    this.idleAt = null
    if (this.job?.state === 'running') this.job.cancel = true
    const sock = this.sock
    this.sock = null
    if (sock) {
      try {
        await Promise.race([sock.logout(), sleep(4000)])
      } catch {
        // already logged out
      }
      try {
        sock.end(undefined)
      } catch {
        // already closed
      }
    }
    fs.rmSync(this.dir, { recursive: true, force: true })
    this.state = 'off'
    this.qr = null
    this.phone = null
    this.linked = false
    this.attempt = 0
    if (reason === 'idle') this.error = 'idle'
    return this.summary()
  }

  summary() {
    const j = this.job
    return {
      state: this.state,
      phone: this.phone,
      error: this.error,
      idle_in_s: this.idleAt ? Math.max(0, Math.round((this.idleAt - Date.now()) / 1000)) : null,
      job: j && { id: j.id, state: j.state, total: j.total, done: j.done, error: j.error, results: j.results },
    }
  }

  async status() {
    return { ...this.summary(), qr_image: this.qr ? await QRCode.toDataURL(this.qr, { margin: 1, width: 360, errorCorrectionLevel: 'M' }) : null }
  }

  // Check a list of '+digits' numbers in small groups with short random waits. Only the state of the job is kept.
  startJob(phones) {
    if (this.state !== 'connected' || !this.sock) throw fail(409, `checker is ${this.state}`)
    if (this.job?.state === 'running') throw fail(409, 'a check is already running')
    const list = [...new Set((Array.isArray(phones) ? phones : []).map((p) => String(p)))]
    const jids = list.map((p) => ({ phone: p, jid: phoneToJid(p) }))
    if (!jids.length) throw fail(400, 'no numbers')
    if (jids.length > MAX_PER_JOB) throw fail(400, `at most ${MAX_PER_JOB} numbers at a time`)
    if (jids.some((x) => !x.jid)) throw fail(400, 'invalid number in the list')
    this.touch()
    const job = { id: Date.now().toString(36), state: 'running', total: jids.length, done: 0, error: null, results: [], cancel: false }
    this.job = job
    this.run(job, jids, this.sock).catch((err) => {
      job.state = 'error'
      job.error = err.message
    })
    return this.summary()
  }

  async run(job, items, sock) {
    for (let i = 0; i < items.length; i += this.batch) {
      if (job.cancel) break
      const group = items.slice(i, i + this.batch)
      let found
      try {
        found = (await sock.onWhatsApp(...group.map((g) => g.jid))) || []
      } catch (err) {
        job.state = 'error' // stop at the first error instead of asking again and again
        job.error = err.message || 'check failed'
        this.touch()
        return
      }
      const yes = new Set(found.filter((r) => r?.exists).map((r) => String(r.jid).split('@')[0].split(':')[0]))
      for (const g of group) job.results.push({ phone: g.phone, whatsapp: yes.has(g.jid.split('@')[0]) })
      job.done = job.results.length
      if (i + this.batch < items.length && !job.cancel) {
        const [lo, hi] = this.gapMs
        await this.wait(lo + Math.random() * (hi - lo))
      }
    }
    job.state = job.cancel ? 'stopped' : 'done'
    this.touch()
  }

  stopJob() {
    if (this.job?.state === 'running') this.job.cancel = true
    return this.summary()
  }
}
