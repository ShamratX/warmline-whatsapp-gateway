// WA gateway entry. Started by the dashboard's launcher (start.py), which
// passes the settings below as environment variables.

import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import pino from 'pino'
import { Outbox } from './outbox.js'
import { Checker } from './checker.js'
import { createServer } from './server.js'
import { SessionManager } from './sessions.js'

const here = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(here, '..')
const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'))

const port = Number(process.env.GATEWAY_PORT || 8790)
const host = '127.0.0.1' // never the internet: a session is full access to that WhatsApp account
const token = process.env.GATEWAY_TOKEN || ''
const webhook = process.env.WEBHOOK_URL || 'http://127.0.0.1:8765/api/gateway/events'
const sessionsDir = path.resolve(process.env.SESSIONS_DIR || path.join(root, 'sessions'))
const outboxFile = path.resolve(process.env.OUTBOX_FILE || path.join(root, 'data', 'outbox.json'))
const mediaDir = process.env.MEDIA_DIR ? path.resolve(process.env.MEDIA_DIR) : null

const log = {
  info: (m) => console.log(`[gateway] ${m}`),
  warn: (m) => console.warn(`[gateway] ${m}`),
  error: (m) => console.error(`[gateway] ${m}`),
}

const outbox = new Outbox({ file: outboxFile, url: webhook, token, log })
const manager = new SessionManager({
  sessionsDir,
  outbox,
  log,
  baileysLogger: pino({ level: process.env.BAILEYS_LOG_LEVEL || 'error' }),
  mediaDir,
})

// The number checker has its own throw-away login. Anything a crash left behind is deleted, never reused.
const checker = new Checker({
  dir: path.resolve(process.env.CHECKER_DIR || path.join(path.dirname(sessionsDir), 'checker-session')),
  log,
  baileysLogger: pino({ level: process.env.BAILEYS_LOG_LEVEL || 'error' }),
})
checker.cleanup()

let server
try {
  server = createServer({ manager, token, version: pkg.version, checker })
} catch (err) {
  log.error(err.message)
  process.exit(2)
}

server.listen(port, host, () => {
  log.info(`listening on http://${host}:${port} (sessions: ${sessionsDir})`)
  outbox.flush()
  manager.resumeAll().catch((e) => log.error(`resume: ${e.message}`))
})

async function shutdown(signal) {
  log.info(`${signal}: closing sessions`)
  server.close()
  await Promise.race([checker.disconnect('shutdown'), new Promise((r) => setTimeout(r, 3000))]).catch(() => {})
  // close sockets but keep sessions linked; never log out on shutdown
  for (const s of manager.sessions.values()) {
    s.wanted = false
    try {
      s.sock?.end(undefined)
    } catch {
      // ignore
    }
  }
  setTimeout(() => process.exit(0), 500).unref()
}
process.on('SIGINT', () => shutdown('SIGINT'))
process.on('SIGTERM', () => shutdown('SIGTERM'))
process.on('unhandledRejection', (err) => log.error(`unhandled: ${err?.message || err}`))
