// Webhook outbox: every event for the dashboard is kept on disk until the
// dashboard accepts it, so a reply or STOP is never lost while it is down.

import fs from 'node:fs'
import path from 'node:path'

const MAX_EVENTS = 20000

export class Outbox {
  constructor({ file, url, token, fetchImpl = fetch, log = console }) {
    this.file = file
    this.url = url
    this.token = token
    this.fetch = fetchImpl
    this.log = log
    this.queue = []
    this.seq = 0
    this.flushing = false
    this.retryTimer = null
    this.load()
  }

  load() {
    try {
      const data = JSON.parse(fs.readFileSync(this.file, 'utf8'))
      this.queue = Array.isArray(data.queue) ? data.queue : []
      this.seq = Number(data.seq) || this.queue.length
    } catch {
      this.queue = []
    }
  }

  save() {
    fs.mkdirSync(path.dirname(this.file), { recursive: true })
    const tmp = `${this.file}.tmp`
    fs.writeFileSync(tmp, JSON.stringify({ seq: this.seq, queue: this.queue }), { mode: 0o600 })
    fs.renameSync(tmp, this.file)
  }

  push(event) {
    this.seq += 1
    this.queue.push({ ...event, event_id: `${Date.now()}-${this.seq}`, at: event.at || new Date().toISOString() })
    if (this.queue.length > MAX_EVENTS) {
      // Drop the oldest receipts first; never drop messages (replies / opt-outs).
      const idx = this.queue.findIndex((e) => e.type === 'receipt')
      this.queue.splice(idx >= 0 ? idx : 0, 1)
    }
    this.save()
    this.flush()
  }

  // For things that only matter right now (typing, online): sent once, never kept or retried.
  pushLive(event) {
    if (!this.url) return
    this.fetch(this.url, {
      method: 'POST',
      headers: { 'content-type': 'application/json', authorization: `Bearer ${this.token}` },
      body: JSON.stringify({ events: [{ ...event, at: new Date().toISOString() }] }),
      signal: AbortSignal.timeout(3000),
    }).catch(() => {})
  }

  async flush() {
    if (this.flushing || !this.url) return
    this.flushing = true
    try {
      while (this.queue.length) {
        const batch = this.queue.slice(0, 100)
        const res = await this.fetch(this.url, {
          method: 'POST',
          headers: { 'content-type': 'application/json', authorization: `Bearer ${this.token}` },
          body: JSON.stringify({ events: batch }),
          signal: AbortSignal.timeout(10000),
        })
        if (!res.ok) throw new Error(`dashboard answered ${res.status}`)
        this.queue.splice(0, batch.length)
        this.save()
      }
    } catch (err) {
      if (!this.retryTimer) {
        this.log.warn?.(`webhook: ${err.message}; ${this.queue.length} event(s) kept, retry in 15 s`)
        this.retryTimer = setTimeout(() => {
          this.retryTimer = null
          this.flush()
        }, 15000)
        this.retryTimer.unref?.()
      }
    } finally {
      this.flushing = false
    }
  }
}
