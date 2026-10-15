// HTTP API for the dashboard. Listens on 127.0.0.1 only; every call needs the token.

import crypto from 'node:crypto'
import http from 'node:http'
import { httpError } from './sessions.js'
import { parseProxy } from './util.js'

const MAX_BODY = 64 * 1024
const MAX_TEXT = 4096

function tokenOk(header, token) {
  const given = Buffer.from(String(header || '').replace(/^Bearer\s+/i, ''))
  const want = Buffer.from(token)
  return given.length === want.length && crypto.timingSafeEqual(given, want)
}

function readJson(req) {
  return new Promise((resolve, reject) => {
    let size = 0
    const chunks = []
    req.on('data', (c) => {
      size += c.length
      if (size > MAX_BODY) {
        reject(httpError(413, 'body too large'))
        req.destroy()
      } else chunks.push(c)
    })
    req.on('end', () => {
      if (!chunks.length) return resolve({})
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString('utf8')))
      } catch {
        reject(httpError(400, 'invalid JSON'))
      }
    })
    req.on('error', reject)
  })
}

// Proxy in a start/relink body: absent = keep the saved one. Bad URLs are a 400.
function proxyArg(body) {
  if (!('proxy' in body)) return undefined
  try {
    parseProxy(body.proxy)
  } catch (err) {
    throw httpError(400, err.message)
  }
  return body.proxy ?? null
}

function reply(res, status, body) {
  res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store' })
  res.end(JSON.stringify(body))
}

export function createServer({ manager, token, version, checker = null }) {
  if (!token || token.length < 16) throw new Error('GATEWAY_TOKEN must be at least 16 characters')

  const needChecker = () => {
    if (!checker) throw httpError(503, 'checker is not available')
    return checker
  }
  const routes = [
    ['GET', /^\/checker$/, async () => needChecker().status()],
    ['POST', /^\/checker\/connect$/, async () => needChecker().connect()],
    ['POST', /^\/checker\/disconnect$/, async () => needChecker().disconnect('manual')],
    ['POST', /^\/checker\/check$/, async (m, body) => needChecker().startJob(body.phones)],
    ['POST', /^\/checker\/stop$/, async () => needChecker().stopJob()],
    ['GET', /^\/health$/, async () => ({ ok: true, version, accounts: manager.list().length })],
    ['GET', /^\/accounts$/, async () => ({ accounts: manager.list() })],
    ['GET', /^\/accounts\/([^/]+)$/, async (m) => {
      const info = manager.get(m[1]).info()
      return { ...info, qr_image: await manager.qrImage(m[1]) }
    }],
    ['POST', /^\/accounts\/([^/]+)\/start$/, async (m, body) => manager.start(m[1], proxyArg(body))],
    ['POST', /^\/accounts\/([^/]+)\/relink$/, async (m, body) => manager.relink(m[1], proxyArg(body))],
    ['POST', /^\/accounts\/([^/]+)\/send-media$/, async (m, body) => manager.get(m[1]).sendMedia({
      phone: body.to, file: body.file, kind: body.kind, mimetype: body.mimetype, filename: body.filename,
      caption: typeof body.caption === 'string' ? body.caption.slice(0, MAX_TEXT) : '', quote: body.quote,
      viewOnce: body.view_once === true,
    })],
    ['POST', /^\/accounts\/([^/]+)\/send-place$/, async (m, body) => manager.get(m[1]).sendPlace(body.to, { lat: Number(body.lat), lng: Number(body.lng), name: String(body.name || '').slice(0, 100), address: String(body.address || '').slice(0, 200) }, body.quote)],
    ['POST', /^\/accounts\/([^/]+)\/send-contact$/, async (m, body) => manager.get(m[1]).sendContact(body.to, body.name, body.number, body.quote)],
    ['POST', /^\/accounts\/([^/]+)\/send-poll$/, async (m, body) => manager.get(m[1]).sendPoll(body.to, body.question, body.options, body.multiple === true, body.quote)],
    ['POST', /^\/accounts\/([^/]+)\/react$/, async (m, body) => manager.get(m[1]).react(body.phone, body.wa_id, body.from_me, body.emoji, body.jid)],
    ['POST', /^\/accounts\/([^/]+)\/edit$/, async (m, body) => manager.get(m[1]).edit(body.phone, body.wa_id, body.text, body.jid)],
    ['POST', /^\/accounts\/([^/]+)\/delete$/, async (m, body) => manager.get(m[1]).revoke(body.phone, body.wa_id, body.jid)],
    ['POST', /^\/accounts\/([^/]+)\/block$/, async (m, body) => manager.get(m[1]).block(body.phone, body.on === true)],
    ['POST', /^\/accounts\/([^/]+)\/presence$/, async (m, body) => manager.get(m[1]).subscribePresence(body.phone)],
    ['POST', /^\/accounts\/([^/]+)\/typing$/, async (m, body) => manager.get(m[1]).typing(body.phone, body.on === true)],
    ['POST', /^\/accounts\/([^/]+)\/exists$/, async (m, body) => manager.get(m[1]).onWhatsApp(body.phone)],
    ['POST', /^\/accounts\/([^/]+)\/avatar$/, async (m, body) => manager.get(m[1]).avatar(body.phone)],
    ['POST', /^\/accounts\/([^/]+)\/about$/, async (m, body) => manager.get(m[1]).about(body.phone)],
    ['POST', /^\/accounts\/([^/]+)\/load-older$/, async (m, body) => manager.get(m[1]).loadOlder(body.phone, body.jid, body.oldest, body.count)],
    ['POST', /^\/accounts\/([^/]+)\/resync$/, async (m) => manager.get(m[1]).resync()],
    ['POST', /^\/accounts\/([^/]+)\/groups$/, async (m, body) => manager.get(m[1]).createGroup(body.subject, body.phones)],
    ['POST', /^\/accounts\/([^/]+)\/read$/, async (m, body) => manager.get(m[1]).markRead(body.phone, body.ids, body.jid, body.last)],
    ['POST', /^\/accounts\/([^/]+)\/pair$/, async (m, body) => manager.get(m[1]).pairingCode(body.phone)],
    ['POST', /^\/accounts\/([^/]+)\/proxy$/, async (m, body) => manager.setProxy(m[1], body.proxy ?? null)],
    ['POST', /^\/accounts\/([^/]+)\/stop$/, async (m) => manager.stop(m[1])],
    ['DELETE', /^\/accounts\/([^/]+)$/, async (m) => {
      await manager.remove(m[1])
      return { ok: true }
    }],
    ['POST', /^\/accounts\/([^/]+)\/send$/, async (m, body) => {
      const text = typeof body.text === 'string' ? body.text : ''
      if (!text.trim()) throw httpError(400, 'text is required')
      if (text.length > MAX_TEXT) throw httpError(400, 'text too long')
      const typing = body.typing_ms === undefined ? undefined : Number(body.typing_ms)
      return manager.get(m[1]).send(body.to, text, typing, body.priority === true, body.quote)
    }],
  ]

  return http.createServer(async (req, res) => {
    try {
      if (!tokenOk(req.headers.authorization, token)) throw httpError(401, 'unauthorized')
      const url = new URL(req.url, 'http://localhost')
      for (const [method, re, handler] of routes) {
        const match = url.pathname.match(re)
        if (match && req.method === method) {
          const body = method === 'POST' ? await readJson(req) : {}
          return reply(res, 200, await handler(match, body))
        }
      }
      throw httpError(404, 'not found')
    } catch (err) {
      reply(res, err.status || 500, { error: err.message || 'internal error' })
    }
  })
}
