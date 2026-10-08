import assert from 'node:assert/strict'
import fs from 'node:fs'
import { Readable } from 'node:stream'
import os from 'node:os'
import path from 'node:path'
import { EventEmitter } from 'node:events'
import { test } from 'node:test'
import { Checker } from '../src/checker.js'
import { Outbox } from '../src/outbox.js'
import { createServer } from '../src/server.js'
import { httpError, saveProxy, SessionManager } from '../src/sessions.js'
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
  quotedOf,
  reactionOf,
  safeMediaName,
  statusWord,
  typingMs,
  vcardFor,
  validAccountId,
} from '../src/util.js'

test('phone and jid helpers', () => {
  assert.equal(phoneToJid('+1 (555) 123-4567'), '15551234567@s.whatsapp.net')
  assert.equal(phoneToJid('123'), null)
  assert.equal(jidToPhone('447700900001:12@s.whatsapp.net'), '+447700900001')
  assert.equal(jidToPhone('123456789@lid'), null)
  assert.equal(jidToPhone(undefined), null)
  assert.ok(isIgnoredJid('123-456@g.us'))
  assert.ok(isIgnoredJid('status@broadcast'))
  assert.ok(!isIgnoredJid('15551234567@s.whatsapp.net'))
  assert.ok(validAccountId('acc_1') && !validAccountId('../x') && !validAccountId(''))
})

test('backoff grows, caps at 10 min, jitters', () => {
  assert.equal(backoffMs(0, () => 0.5), 5000)
  assert.equal(backoffMs(1, () => 0.5), 10000)
  assert.equal(backoffMs(50, () => 0.5), 600000)
  assert.equal(backoffMs(0, () => 0), 4000)
  assert.equal(backoffMs(0, () => 1), 6000)
})

test('close codes never auto re-link', () => {
  assert.equal(closeAction(401, true).state, 'logged_out')
  assert.equal(closeAction(401, true).action, 'stop')
  assert.equal(closeAction(403, true).state, 'banned')
  assert.equal(closeAction(440, true).state, 'replaced')
  assert.equal(closeAction(515, false).action, 'restart')
  assert.equal(closeAction(408, true).action, 'reconnect')
  assert.equal(closeAction(408, false).state, 'qr_expired')
})

test('message text and status words', () => {
  assert.equal(messageText({ conversation: 'hi' }), 'hi')
  assert.equal(messageText({ extendedTextMessage: { text: 'yo' } }), 'yo')
  assert.equal(messageText({ imageMessage: {} }), '[image]')
  assert.equal(messageText({ ephemeralMessage: { message: { conversation: 'eph' } } }), 'eph')
  assert.equal(messageText({ protocolMessage: {} }), null)
  assert.equal(statusWord(2), 'server_ack')
  assert.equal(statusWord(3), 'delivered')
  assert.equal(statusWord(4), 'read')
  assert.equal(statusWord(0), 'error')
  assert.equal(typingMs('x'.repeat(10)), 2000)
  assert.equal(typingMs('x'.repeat(1000)), 12000)
  assert.equal(typingMs('hi', 99999), 15000)
})

test('outbox keeps events until the dashboard accepts them', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'outbox-'))
  const file = path.join(dir, 'outbox.json')
  let up = false
  const got = []
  const fetchImpl = async (_url, opts) => {
    if (!up) throw new Error('down')
    assert.equal(opts.headers.authorization, 'Bearer tok')
    got.push(...JSON.parse(opts.body).events)
    return { ok: true, status: 200 }
  }
  const quiet = { warn() {}, error() {} }
  const box = new Outbox({ file, url: 'http://x', token: 'tok', fetchImpl, log: quiet })
  box.push({ type: 'message', account: 'a', phone: '+1', text: 'STOP' })
  await new Promise((r) => setTimeout(r, 20))
  assert.equal(box.queue.length, 1)
  clearTimeout(box.retryTimer)
  box.retryTimer = null
  // survives a restart
  const again = new Outbox({ file, url: 'http://x', token: 'tok', fetchImpl, log: quiet })
  assert.equal(again.queue.length, 1)
  up = true
  await again.flush()
  assert.equal(again.queue.length, 0)
  assert.equal(got[0].text, 'STOP')
  assert.ok(got[0].event_id)
  fs.rmSync(dir, { recursive: true, force: true })
})

test('server: token required, routes, validation', async () => {
  const sent = []
  const fake = {
    list: () => [{ id: 'a1', state: 'connected' }],
    get: (id) => {
      if (id !== 'a1') throw httpError(404, 'unknown account')
      return {
        info: () => ({ id, state: 'connected' }),
        send: async (to, text) => {
          sent.push({ to, text })
          return { wa_id: 'W1' }
        },
      }
    },
    qrImage: async () => null,
    start: async (id, proxy) => ({ id, state: 'linking', proxy }),
  }
  const token = 'x'.repeat(32)
  const server = createServer({ manager: fake, token, version: 't' })
  await new Promise((r) => server.listen(0, '127.0.0.1', r))
  const base = `http://127.0.0.1:${server.address().port}`
  const auth = { authorization: `Bearer ${token}`, 'content-type': 'application/json' }
  try {
    assert.equal((await fetch(`${base}/health`)).status, 401)
    assert.equal((await fetch(`${base}/health`, { headers: { authorization: 'Bearer wrong' } })).status, 401)
    const health = await (await fetch(`${base}/health`, { headers: auth })).json()
    assert.equal(health.ok, true)
    const acct = await (await fetch(`${base}/accounts/a1`, { headers: auth })).json()
    assert.equal(acct.state, 'connected')
    assert.equal((await fetch(`${base}/accounts/zz`, { headers: auth })).status, 404)
    const bad = await fetch(`${base}/accounts/a1/send`, { method: 'POST', headers: auth, body: '{"to":"+1"}' })
    assert.equal(bad.status, 400)
    const ok = await fetch(`${base}/accounts/a1/send`, {
      method: 'POST', headers: auth, body: JSON.stringify({ to: '+15551234567', text: 'Hi' }),
    })
    assert.equal(ok.status, 200)
    assert.equal((await ok.json()).wa_id, 'W1')
    assert.deepEqual(sent, [{ to: '+15551234567', text: 'Hi' }])
    const badProxy = await fetch(`${base}/accounts/a1/start`, { method: 'POST', headers: auth, body: '{"proxy":"ftp://x:1"}' })
    assert.equal(badProxy.status, 400)
    const withProxy = await fetch(`${base}/accounts/a1/start`, {
      method: 'POST', headers: auth, body: JSON.stringify({ proxy: 'socks5://h:1080' }),
    })
    assert.equal((await withProxy.json()).proxy, 'socks5://h:1080')
    const keep = await (await fetch(`${base}/accounts/a1/start`, { method: 'POST', headers: auth })).json()
    assert.equal(keep.proxy, undefined)
  } finally {
    server.close()
  }
  assert.throws(() => createServer({ manager: fake, token: 'short' }))
})

test('proxy: parsed, label hides the password, bad URLs throw', () => {
  assert.equal(parseProxy(''), null)
  assert.equal(parseProxy(null), null)
  const p = parseProxy('socks5://user:secret@10.0.0.1:1080')
  assert.equal(p.label, 'socks5://10.0.0.1:1080')
  assert.equal(p.scheme, 'socks5')
  assert.ok(!p.label.includes('secret'))
  assert.throws(() => parseProxy('ftp://h:21'))
  assert.throws(() => parseProxy('socks5://hostonly'))
  assert.throws(() => parseProxy('not a url'))
})

test('proxy: saved owner-only next to the session, read back by a new session', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gw-proxy-'))
  const manager = new SessionManager({ sessionsDir: dir, outbox: null, log: { info() {}, warn() {}, error() {} } })
  const res = await manager.setProxy('acc1', 'http://u:p@1.2.3.4:8080')
  assert.equal(res.proxy, 'http://1.2.3.4:8080')
  const file = path.join(dir, 'acc1', 'proxy.json')
  assert.equal(fs.statSync(file).mode & 0o777, 0o600)
  const s = manager.get('acc1', true)
  assert.equal(s.info().proxy, 'http://1.2.3.4:8080')
  await assert.rejects(manager.setProxy('acc1', 'bogus://x'), (e) => e.status === 400)
  saveProxy(path.join(dir, 'acc1'), null)
  assert.ok(!fs.existsSync(file))
  // A broken proxy file blocks connecting instead of falling back to a direct connection.
  fs.writeFileSync(file, '{"url":"bogus://x"}')
  const broken = new SessionManager({ sessionsDir: dir, outbox: null, log: { info() {}, warn() {}, error() {} } })
  const b = broken.get('acc1', true)
  b.wanted = true
  await assert.rejects(b.connect(), /proxy setting is broken/)
  fs.rmSync(dir, { recursive: true, force: true })
})

test('media: only files inside the media folder can be sent', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gw-media-'))
  const media = path.join(dir, 'media')
  fs.mkdirSync(media)
  fs.writeFileSync(path.join(media, 'a.png'), 'x')
  fs.writeFileSync(path.join(dir, 'secret.txt'), 'nope')
  const manager = new SessionManager({ sessionsDir: path.join(dir, 's'), outbox: null, mediaDir: media,
    log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const sent = []
  s.state = 'connected'
  s.sock = { sendMessage: async (jid, content) => { sent.push({ jid, content }); return { key: { id: 'X1' }, message: {} } } }
  await assert.rejects(s.sendMedia({ phone: '+15551234567', file: '../secret.txt', kind: 'document' }), (e) => e.status === 400)
  await assert.rejects(s.sendMedia({ phone: '+15551234567', file: 'missing.png', kind: 'image' }), (e) => e.status === 400)
  const res = await s.sendMedia({ phone: '+15551234567', file: 'a.png', kind: 'image', mimetype: 'image/png', caption: 'hi' })
  assert.equal(res.wa_id, 'X1')
  assert.equal(sent[0].content.caption, 'hi')
  assert.ok(Buffer.isBuffer(sent[0].content.image))
  fs.rmSync(dir, { recursive: true, force: true })
})

test('voice: a browser WebM recording is sent as an OGG Opus voice note', async () => {
  const { execFileSync } = await import('node:child_process')
  const ffmpeg = (await import('ffmpeg-static')).default
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gw-voice-'))
  const media = path.join(dir, 'media')
  fs.mkdirSync(media)
  execFileSync(ffmpeg, ['-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1', '-c:a', 'libopus',
    path.join(media, 'voice.webm')])
  const manager = new SessionManager({ sessionsDir: path.join(dir, 's'), outbox: null, mediaDir: media,
    log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const sent = []
  s.state = 'connected'
  s.sock = { sendMessage: async (jid, content) => { sent.push(content); return { key: { id: 'V1' }, message: {} } } }
  await s.sendMedia({ phone: '+15551234567', file: 'voice.webm', kind: 'voice', mimetype: 'audio/webm' })
  assert.equal(sent[0].ptt, true)
  assert.equal(sent[0].mimetype, 'audio/ogg; codecs=opus')
  assert.equal(sent[0].audio.subarray(0, 4).toString(), 'OggS') // a real Ogg file
  assert.ok(!fs.existsSync(path.join(media, 'voice.webm.ogg'))) // temporary file cleaned up
  fs.rmSync(dir, { recursive: true, force: true })
})

test('reaction: points at the reacted message, never shows as chat text', () => {
  const r = { reactionMessage: { key: { id: 'MSG1' }, text: '😂' } }
  assert.deepEqual(reactionOf(r), { target: 'MSG1', emoji: '😂' })
  assert.deepEqual(reactionOf({ ephemeralMessage: { message: r } }), { target: 'MSG1', emoji: '😂' })
  assert.deepEqual(reactionOf({ reactionMessage: { key: { id: 'MSG1' }, text: '' } }), { target: 'MSG1', emoji: '' })
  assert.equal(reactionOf({ conversation: 'hi' }), null)
  assert.equal(reactionOf(undefined), null)
  assert.equal(messageText(r), null) // not a text bubble any more
})

test('incoming content: places, contacts, polls read as text; media is described', () => {
  assert.equal(messageText({ locationMessage: { degreesLatitude: 23.8, degreesLongitude: 90.4, name: 'Shop' } }),
    '📍 Shop https://maps.google.com/?q=23.8,90.4')
  assert.equal(messageText({ contactMessage: { displayName: 'Jane', vcard: 'BEGIN:VCARD\nTEL;type=CELL:+1 202 555 0101\nEND:VCARD' } }), '👤 Jane +1 202 555 0101')
  assert.equal(messageText({ pollCreationMessage: { name: 'Lunch?', options: [{ optionName: 'Pizza' }, { optionName: 'Rice' }] } }),
    '📊 Lunch?\n• Pizza\n• Rice')
  assert.equal(messageText({ viewOnceMessageV2: { message: { imageMessage: { caption: 'once' } } } }), 'once')
  const photo = { imageMessage: { mimetype: 'image/jpeg', caption: 'look', fileLength: '1234' } }
  assert.deepEqual(mediaOf(photo), { kind: 'image', mimetype: 'image/jpeg', fileName: '', caption: 'look', size: 1234 })
  assert.equal(mediaOf({ audioMessage: { ptt: true, mimetype: 'audio/ogg; codecs=opus' } }).kind, 'voice')
  assert.equal(mediaOf({ audioMessage: { mimetype: 'audio/mpeg' } }).kind, 'audio')
  assert.equal(mediaOf({ stickerMessage: {} }).kind, 'sticker')
  assert.equal(mediaOf({ conversation: 'hi' }), null)
})

test('quoted: the message a reply answers', () => {
  const q = { extendedTextMessage: { text: 'yes', contextInfo: { stanzaId: 'ABC', quotedMessage: { conversation: 'Is it free?' } } } }
  assert.deepEqual(quotedOf(q), { id: 'ABC', text: 'Is it free?' })
  assert.equal(quotedOf({ conversation: 'hi' }), null)
})

test('safeMediaName: safe on disk and in a URL, keeps the extension', () => {
  const fixed = new Date('2026-10-06T12:43:09.500Z')
  const name = (...a) => safeMediaName(a[0], a[1], a[2], fixed, () => 'abcd1234')
  assert.equal(name('image', '', 'image/jpeg'), '20261006-124309-abcd1234-image.jpg')
  assert.equal(name('document', 'Price list (final).pdf', 'application/pdf'), '20261006-124309-abcd1234-Price_list_final_.pdf')
  assert.ok(!name('document', '../../etc/passwd', '').includes('..'))
  assert.match(name('document', '../../etc/passwd', ''), /^[A-Za-z0-9._-]+$/)
  assert.equal(name('voice', '', 'audio/ogg; codecs=opus'), '20261006-124309-abcd1234-voice.ogg')
  assert.match(name('document', 'a b/c.txt', 'text/plain'), /^[A-Za-z0-9._-]+$/)
})

test('quote: a reply points at the message it answers', () => {
  const jid = '15551234567@s.whatsapp.net'
  assert.deepEqual(quoteOptions(jid, { wa_id: 'ABC', from_me: false, text: 'Price?' }),
    { quoted: { key: { remoteJid: jid, fromMe: false, id: 'ABC' }, message: { conversation: 'Price?' } } })
  assert.equal(quoteOptions(jid, null), undefined)
  assert.equal(quoteOptions(jid, { text: 'no id' }), undefined)
})

test('actions: react, edit and delete use the message key of this chat', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gw-act-'))
  const manager = new SessionManager({ sessionsDir: path.join(dir, 's'), outbox: null, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const sent = []
  s.state = 'connected'
  s.sock = { sendMessage: async (jid, content, opts) => { sent.push({ jid, content, opts }); return { key: { id: 'X1' }, message: {} } } }
  const jid = '15551234567@s.whatsapp.net'
  await s.react('+15551234567', 'M1', false, '👍')
  assert.deepEqual(sent[0].content, { react: { text: '👍', key: { remoteJid: jid, fromMe: false, id: 'M1' } } })
  await s.edit('+15551234567', 'M2', 'new text')
  assert.deepEqual(sent[1].content, { text: 'new text', edit: { remoteJid: jid, fromMe: true, id: 'M2' } })
  await s.revoke('+15551234567', 'M3')
  assert.deepEqual(sent[2].content, { delete: { remoteJid: jid, fromMe: true, id: 'M3' } })
  await assert.rejects(s.edit('+15551234567', 'M2', '  '), (e) => e.status === 400)
  await assert.rejects(s.react('bad', 'M1', false, '👍'), (e) => e.status === 400)
  await s.send('+15551234567', 'answer', 0, true, { wa_id: 'M9', from_me: false, text: 'q' })
  assert.equal(sent[3].opts.quoted.key.id, 'M9')
  fs.rmSync(dir, { recursive: true, force: true })
})

test('extras: location, contact card, poll', async () => {
  assert.equal(vcardFor('Jane; Doe', '+1 (202) 555-0101'), 'BEGIN:VCARD\nVERSION:3.0\nFN:Jane Doe\nTEL;type=CELL;waid=12025550101:+12025550101\nEND:VCARD')
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gw-x-'))
  const manager = new SessionManager({ sessionsDir: path.join(dir, 's'), outbox: null, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const sent = []
  s.state = 'connected'
  s.sock = {
    sendMessage: async (jid, content, opts) => { sent.push({ jid, content, opts }); return { key: { id: 'X1' }, message: {} } },
  }
  await s.sendPlace('+15551234567', { lat: 23.8, lng: 90.4, name: 'Shop', address: '' })
  assert.deepEqual(sent[0].content.location, { degreesLatitude: 23.8, degreesLongitude: 90.4, name: 'Shop', address: undefined })
  await assert.rejects(s.sendPlace('+15551234567', { lat: NaN, lng: 1 }), (e) => e.status === 400)
  await s.sendContact('+15551234567', 'Jane', '+12025550101')
  assert.equal(sent[1].content.contacts.displayName, 'Jane')
  assert.match(sent[1].content.contacts.contacts[0].vcard, /TEL;type=CELL;waid=12025550101/)
  await s.sendPoll('+15551234567', 'Lunch?', ['Pizza', ' Rice ', ''], false)
  assert.deepEqual(sent[2].content.poll, { name: 'Lunch?', values: ['Pizza', 'Rice'], selectableCount: 1 })
  await s.sendPoll('+15551234567', 'Many?', ['a', 'b', 'c'], true)
  assert.equal(sent[3].content.poll.selectableCount, 3)
  await assert.rejects(s.sendPoll('+15551234567', 'One option', ['only'], false), (e) => e.status === 400)
  fs.rmSync(dir, { recursive: true, force: true })
})

test('chat read on another device: only a read (unread 0) is passed on, groups are ignored', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gw-r-'))
  const manager = new SessionManager({ sessionsDir: path.join(dir, 's'), outbox: null, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const emitted = []
  manager.emit = (e) => emitted.push(e)
  const sock = { signalRepository: { lidMapping: { getPNForLID: async () => null } } }
  await s.onChatsUpdate(sock, [
    { id: '15551234567@s.whatsapp.net', unreadCount: 0 },
    { id: '15557654321@s.whatsapp.net', unreadCount: 3 },
    { id: '120363000000000000@g.us', unreadCount: 0 },
  ])
  assert.deepEqual(emitted, [{ type: 'chat_read', account: 'acc1', jid: '15551234567@s.whatsapp.net', phone: '+15551234567' }])
  fs.rmSync(dir, { recursive: true, force: true })
})

test('read on another of your devices: a read receipt for their message becomes read_self', () => {
  const manager = new SessionManager({ sessionsDir: fs.mkdtempSync(path.join(os.tmpdir(), 'gw-rs-')), outbox: null, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const emitted = []
  manager.emit = (e) => emitted.push(e)
  s.onUpdates([
    { key: { remoteJid: '15551234567@s.whatsapp.net', id: 'IN1', fromMe: false }, update: { status: 4 } },
    { key: { remoteJid: '15551234567@s.whatsapp.net', id: 'IN2', fromMe: false }, update: { status: 3 } },
    { key: { remoteJid: '15551234567@s.whatsapp.net', id: 'OUT1', fromMe: true }, update: { status: 4 } },
  ])
  assert.deepEqual(emitted, [
    { type: 'read_self', account: 'acc1', wa_id: 'IN1' },
    { type: 'receipt', account: 'acc1', wa_id: 'OUT1', status: 'read' },
  ])
})

test('a message the phone resends after time offline keeps its real send time', async () => {
  const manager = new SessionManager({ sessionsDir: fs.mkdtempSync(path.join(os.tmpdir(), 'gw-ts-')), outbox: null, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const emitted = []
  manager.emit = (e) => emitted.push(e)
  const sock = { signalRepository: { lidMapping: { getPNForLID: async () => null } } }
  const key = { remoteJid: '15551234567@s.whatsapp.net', id: 'LATE1', fromMe: false }
  // 1. placeholder (could not be read yet) with the real time, 2. the phone's resend, stamped later
  await s.onMessages(sock, { type: 'notify', messages: [{ key, messageStubType: 2, messageTimestamp: 1790000000 }] })
  assert.deepEqual(emitted[0], { type: 'message_waiting', account: 'acc1', phone: '+15551234567', wa_id: 'LATE1', at: new Date(1790000000 * 1000).toISOString() })
  await s.onMessages(sock, { type: 'append', messages: [{ key, message: { conversation: 'hello' }, messageTimestamp: 1790009999 }] })
  assert.equal(emitted[1].type, 'message')
  assert.equal(emitted[1].at, new Date(1790000000 * 1000).toISOString())
  // a normal message keeps its own time
  await s.onMessages(sock, { type: 'notify', messages: [{ key: { ...key, id: 'N1' }, message: { conversation: 'hi' }, messageTimestamp: 1790005000 }] })
  assert.equal(emitted[2].at, new Date(1790005000 * 1000).toISOString())
})

test('online / typing: followed chats are followed again after a reconnect', async () => {
  const manager = new SessionManager({ sessionsDir: fs.mkdtempSync(path.join(os.tmpdir(), 'gw-pr-')), outbox: null, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  manager.emit = () => {}
  const asked = []
  const sock = { user: { id: '15550000000:1@s.whatsapp.net' }, presenceSubscribe: async (jid) => { asked.push(jid) } }
  s.sock = sock
  s.state = 'connected'
  await s.subscribePresence('+15551234567')
  assert.deepEqual(asked, ['15551234567@s.whatsapp.net'])
  await s.onConnection(sock, { connection: 'open' })
  assert.deepEqual(asked, ['15551234567@s.whatsapp.net', '15551234567@s.whatsapp.net'])
})

test('load older messages: the phone is asked, its answer is passed on quietly', async () => {
  const manager = new SessionManager({ sessionsDir: fs.mkdtempSync(path.join(os.tmpdir(), 'gw-lo-')), outbox: null, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const emitted = []
  manager.emit = (e) => emitted.push(e)
  const asked = []
  const sock = { fetchMessageHistory: async (...a) => { asked.push(a) }, signalRepository: { lidMapping: { getPNForLID: async () => null } } }
  s.sock = sock
  s.state = 'connected'
  await assert.rejects(s.loadOlder('+15551234567', null, null, 50), (e) => e.status === 400)
  await s.loadOlder('+15551234567', '15551234567@s.whatsapp.net', { id: 'OLD1', from_me: false, ts: 1790000000 }, 500)
  assert.deepEqual(asked, [[50, { remoteJid: '15551234567@s.whatsapp.net', id: 'OLD1', fromMe: false }, 1790000000000]])
  // The phone keeps the chat under its LID: the ask goes to that address.
  asked.length = 0
  sock.signalRepository.lidMapping.getLIDForPN = async () => '9988776655:12@lid'
  await s.loadOlder('+15551234567', '15551234567@s.whatsapp.net', { id: 'OLD1', from_me: false, ts: 1790000000 }, 50)
  assert.equal(asked[0][1].remoteJid, '9988776655@lid')
  delete sock.signalRepository.lidMapping.getLIDForPN
  const key = { remoteJid: '15551234567@s.whatsapp.net', fromMe: false }
  await s.onHistory(sock, { syncType: 6, messages: [
    { key: { ...key, id: 'H1' }, message: { conversation: 'older text' }, messageTimestamp: 1789990000 },
    { key: { ...key, id: 'H2', fromMe: true }, message: { conversation: 'my older text' }, messageTimestamp: 1789990100 },
    { key: { ...key, id: 'H3' }, message: { reactionMessage: { key: { id: 'H1' }, text: '\u{1F44D}' } }, messageTimestamp: 1789990200 },
  ] })
  assert.deepEqual(emitted.filter((e) => e.type === 'history_answered').map((e) => e.phones), [['+15551234567']]) // the phone answered
  assert.deepEqual(emitted.filter((e) => e.type === 'history_message').map((e) => [e.type, e.wa_id, e.from_me, e.at]), [
    ['history_message', 'H1', false, new Date(1789990000 * 1000).toISOString()],
    ['history_message', 'H2', true, new Date(1789990100 * 1000).toISOString()],
  ])
  // The history the phone sends when the number is first linked arrives as one batch per chat.
  emitted.length = 0
  await s.onHistory(sock, { syncType: 1, chats: [{ id: key.remoteJid, name: 'Rafi' }], messages: [{ key: { ...key, id: 'X' }, message: { conversation: 'from the first sync' }, messageTimestamp: 1789990300 }] })
  assert.equal(emitted.length, 1)
  assert.equal(emitted[0].type, 'history_batch')
  assert.equal(emitted[0].name, 'Rafi')
  assert.deepEqual(emitted[0].messages.map((m) => [m.wa_id, m.text]), [['X', 'from the first sync']])
  assert.equal(emitted[0].unread, undefined) // nothing unread on the phone: no field
  // A chat with unread messages on the phone says how many.
  emitted.length = 0
  await s.onHistory(sock, { syncType: 1, chats: [{ id: key.remoteJid, name: 'Rafi', unreadCount: 3 }], messages: [{ key: { ...key, id: 'U1' }, message: { conversation: 'unread one' }, messageTimestamp: 1789990350 }] })
  assert.equal(emitted[0].unread, 3)
  // An old document: the batch carries its name; its file follows as a history_media event.
  emitted.length = 0
  s.saveMedia = async () => '20260101-prices.csv'
  await s.onHistory(sock, { syncType: 1, messages: [{ key: { ...key, id: 'D1' }, messageTimestamp: 1789990400,
    message: { documentMessage: { fileName: 'prices.csv', mimetype: 'text/csv', fileLength: 10 } } }] })
  await new Promise((r) => setTimeout(r, 20))
  assert.equal(emitted[0].type, 'history_batch')
  assert.equal(emitted[0].messages[0].file_name, 'prices.csv')
  const filed = emitted.find((e) => e.type === 'history_media')
  assert.deepEqual([filed.wa_id, filed.media, filed.media_type], ['D1', '20260101-prices.csv', 'document'])
})

test('mark read: receipts go to the exact chat address and the whole chat is marked read', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gw-read-'))
  const manager = new SessionManager({ sessionsDir: path.join(dir, 's'), outbox: null, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const calls = []
  s.state = 'connected'
  s.sock = {
    readMessages: async (keys) => { calls.push(['read', keys]) },
    chatModify: async (mod, jid) => { calls.push(['modify', mod, jid]) },
  }
  const res = await s.markRead('+15551234567', ['A1', 'A2'], '99887766@lid', { id: 'A2', from_me: false, ts: 1790000000 })
  assert.deepEqual(res, { ok: true, count: 2, synced: true })
  assert.deepEqual(calls[0][1], [{ remoteJid: '99887766@lid', id: 'A1', fromMe: false }, { remoteJid: '99887766@lid', id: 'A2', fromMe: false }])
  assert.equal(calls[1][2], '99887766@lid')
  assert.deepEqual(calls[1][1].markRead, true)
  assert.equal(calls[1][1].lastMessages[0].messageTimestamp, 1790000000)
  // no address given: the phone number is used; a failing "mark chat read" does not fail the receipts
  s.sock.chatModify = async () => { throw new Error('app state keys missing') }
  const res2 = await s.markRead('+15551234567', ['B1'], undefined, { id: 'B1', ts: 5 })
  assert.deepEqual(res2, { ok: true, count: 1, synced: false })
  assert.equal(calls[2][1][0].remoteJid, '15551234567@s.whatsapp.net')
  fs.rmSync(dir, { recursive: true, force: true })
})

// ---------- number checker ----------

function fakeChecker(extra = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'checker-'))
  const calls = { open: 0, ask: [], logout: 0, waits: [] }
  const socks = []
  const open = async () => {
    calls.open += 1
    const sock = {
      ev: new EventEmitter(),
      user: { id: '8801700000001:5@s.whatsapp.net' },
      onWhatsApp: async (...jids) => {
        calls.ask.push(jids.length)
        if (extra.fail) throw new Error('rate limited')
        return jids.filter((j) => Number(j.split('@')[0]) % 2 === 0).map((jid) => ({ jid, exists: true }))
      },
      logout: async () => { calls.logout += 1 },
      end() {},
    }
    sock.ev.on = sock.ev.addListener.bind(sock.ev)
    socks.push(sock)
    return sock
  }
  const checker = new Checker({ dir, open, wait: async (ms) => calls.waits.push(ms), batch: 10, log: { error() {} }, ...extra.opts })
  fs.mkdirSync(dir, { recursive: true })
  fs.writeFileSync(path.join(dir, 'creds.json'), '{}')
  return { checker, calls, socks, dir }
}

test('checker: QR, connect, check in small groups, YES and NO', async () => {
  const { checker, calls, socks } = fakeChecker()
  await checker.connect()
  socks[0].ev.emit('connection.update', { qr: 'qr-data' })
  assert.equal((await checker.status()).state, 'qr')
  assert.ok((await checker.status()).qr_image.startsWith('data:image/png'))
  assert.throws(() => checker.startJob(['+15550000010']), /checker is qr/)
  socks[0].ev.emit('connection.update', { connection: 'open' })
  assert.equal(checker.state, 'connected')
  assert.equal(checker.phone, '+8801700000001')
  const phones = Array.from({ length: 25 }, (_, i) => `+1555000${String(1000 + i)}`)
  checker.startJob(phones)
  await new Promise((r) => setTimeout(r, 30))
  const done = checker.summary().job
  assert.equal(done.state, 'done')
  assert.deepEqual(calls.ask, [10, 10, 5]) // small groups
  assert.equal(calls.waits.length, 2) // a wait between groups, none after the last
  assert.ok(calls.waits.every((w) => w >= 2000 && w <= 5000))
  assert.equal(done.done, 25)
  assert.deepEqual(done.results.map((r) => r.whatsapp), phones.map((p) => Number(p.slice(1)) % 2 === 0))
  await checker.disconnect()
})

test('checker: disconnect logs out and deletes the session', async () => {
  const { checker, dir } = fakeChecker()
  await checker.connect()
  assert.ok(fs.existsSync(dir))
  const out = await checker.disconnect()
  assert.equal(out.state, 'off') // even before the QR is scanned, the folder is gone
  assert.ok(!fs.existsSync(dir))
})

test('checker: a connected session logs out on disconnect', async () => {
  const { checker, calls, socks, dir } = fakeChecker()
  await checker.connect()
  socks[0].ev.emit('connection.update', { connection: 'open' })
  await checker.disconnect()
  assert.equal(calls.logout, 1)
  assert.ok(!fs.existsSync(dir))
  assert.equal(checker.state, 'off')
})

test('checker: disconnects by itself when idle', async () => {
  const { checker, socks, dir } = fakeChecker({ opts: { idleMs: 25 } })
  await checker.connect()
  socks[0].ev.emit('connection.update', { connection: 'open' })
  await new Promise((r) => setTimeout(r, 80))
  assert.equal(checker.state, 'off')
  assert.equal(checker.summary().error, 'idle')
  assert.ok(!fs.existsSync(dir))
})

test('checker: stops at the first error, rejects bad lists, cleanup removes leftovers', async () => {
  const { checker, socks, dir } = fakeChecker({ fail: true })
  await checker.connect()
  socks[0].ev.emit('connection.update', { connection: 'open' })
  assert.throws(() => checker.startJob([]), /no numbers/)
  assert.throws(() => checker.startJob(['abc']), /invalid number/)
  assert.throws(() => checker.startJob(Array.from({ length: 501 }, (_, i) => `+1555${String(1000000 + i)}`)), /at most 500/)
  checker.startJob(['+15550000010', '+15550000011'])
  await new Promise((r) => setTimeout(r, 20))
  assert.equal(checker.summary().job.state, 'error')
  assert.match(checker.summary().job.error, /rate limited/)
  await checker.disconnect()
  fs.mkdirSync(dir, { recursive: true })
  fs.writeFileSync(path.join(dir, 'creds.json'), '{}')
  checker.cleanup()
  assert.ok(!fs.existsSync(dir))
})

test('checker routes need the token and a checker', async () => {
  const manager = new SessionManager({ sessionsDir: fs.mkdtempSync(path.join(os.tmpdir(), 'sess-')), log: { info() {}, warn() {}, error() {} } })
  const { checker } = fakeChecker()
  const server = createServer({ manager, token: 'x'.repeat(20), version: 't', checker })
  await new Promise((r) => server.listen(0, '127.0.0.1', r))
  const base = `http://127.0.0.1:${server.address().port}`
  const auth = { authorization: `Bearer ${'x'.repeat(20)}` }
  assert.equal((await fetch(`${base}/checker`)).status, 401)
  const res = await fetch(`${base}/checker`, { headers: auth })
  assert.equal(res.status, 200)
  assert.equal((await res.json()).state, 'off')
  assert.equal((await fetch(`${base}/checker/check`, { method: 'POST', headers: auth, body: JSON.stringify({ phones: ['+15550000010'] }) })).status, 409)
  server.close()
  const bare = createServer({ manager, token: 'x'.repeat(20), version: 't' })
  await new Promise((r) => bare.listen(0, '127.0.0.1', r))
  assert.equal((await fetch(`http://127.0.0.1:${bare.address().port}/checker`, { headers: auth })).status, 503)
  bare.close()
})

test('old files: every one is saved to disk as a stream, a failed one is tried twice, no half files stay', async () => {
  const media = fs.mkdtempSync(path.join(os.tmpdir(), 'gw-media-'))
  const manager = new SessionManager({ sessionsDir: fs.mkdtempSync(path.join(os.tmpdir(), 'gw-hf-')), outbox: null, mediaDir: media, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const emitted = []
  manager.emit = (e) => emitted.push(e)
  const sock = {}
  s.sock = sock
  const tries = new Map()
  manager.downloadMedia = async (msg) => {
    tries.set(msg.id, (tries.get(msg.id) || 0) + 1)
    if (msg.id === 'bad') return Readable.from((async function* () { yield Buffer.from('part'); throw new Error('expired') })())
    if (msg.id === 'flaky' && tries.get('flaky') === 1) throw new Error('first try fails')
    return Readable.from([Buffer.from(`data of ${msg.id}`)])
  }
  const mk = (id, ts, kind = 'video') => ({ msg: { id }, media: { kind, mimetype: 'video/mp4', fileName: `${id}.mp4`, caption: '', size: 100 }, phone: '+15551234567', wa_id: id, ts })
  const many = Array.from({ length: 350 }, (_, i) => mk(`v${i}`, 1000 + i))
  s.queueHistoryFiles(sock, [...many, mk('bad', 5), mk('flaky', 6)])
  for (let i = 0; i < 100 && s.fileWorkers; i += 1) await new Promise((r) => setTimeout(r, 50))
  const saved = emitted.filter((e) => e.type === 'history_media')
  assert.equal(saved.length, 351) // all 350 and the flaky one (second try); the one that always fails is skipped
  assert.equal(tries.get('bad'), 2)
  assert.equal(tries.get('flaky'), 2)
  assert.equal(fs.readdirSync(media).length, 351) // no partial file of the failed one
  assert.equal(fs.readFileSync(path.join(media, saved.find((e) => e.wa_id === 'v7').media), 'utf8'), 'data of v7')
})

test('contact names: the saved name and the name they set go to the dashboard', async () => {
  const manager = new SessionManager({ sessionsDir: fs.mkdtempSync(path.join(os.tmpdir(), 'gw-cn-')), outbox: null, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const emitted = []
  manager.emit = (e) => emitted.push(e)
  const sock = { signalRepository: { lidMapping: { getPNForLID: async () => null } } }
  await s.onContacts(sock, [
    { id: '8801712345678@s.whatsapp.net', name: 'Rafi (shop)', notify: 'Rafi A' },
    { id: '8801712345679@s.whatsapp.net', notify: 'Only profile' },
    { id: '123@lid', phoneNumber: '8801712345680@s.whatsapp.net', name: 'By number' },
    { id: '8801712345682@s.whatsapp.net', username: '@rafi_bd' },
    { id: '8801712345681@s.whatsapp.net' },          // no name at all: skipped
    { id: '1203630@g.us', name: 'A group' },          // groups are not imported
  ])
  assert.equal(emitted.length, 1)
  assert.equal(emitted[0].type, 'contact_names')
  assert.deepEqual(emitted[0].items, [
    { phone: '+8801712345678', name: 'Rafi (shop)', notify: 'Rafi A' },
    { phone: '+8801712345679', notify: 'Only profile' },
    { phone: '+8801712345680', name: 'By number' },
    { phone: '+8801712345682', username: 'rafi_bd' },
  ])
})

test('sync: the phone lists are fetched (names, read chats), refused while the number is offline', async () => {
  const manager = new SessionManager({ sessionsDir: fs.mkdtempSync(path.join(os.tmpdir(), 'gw-rs-')), outbox: null, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  await assert.rejects(s.resync(), (e) => e.status === 409)
  const calls = []
  s.sock = { resyncAppState: async (names, initial) => { calls.push([names, initial]) } }
  s.state = 'connected'
  assert.deepEqual(await s.resync(), { ok: true })
  assert.deepEqual(calls[0][0], ['critical_block', 'critical_unblock_low', 'regular_high', 'regular_low', 'regular'])
  assert.equal(calls[0][1], false) // only what changed since last time
})

test('first sync: every chat the phone lists is passed on, also one with only a call or no message yet', async () => {
  const manager = new SessionManager({ sessionsDir: fs.mkdtempSync(path.join(os.tmpdir(), 'gw-hc-')), outbox: null, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const emitted = []
  manager.emit = (e) => emitted.push(e)
  const sock = { signalRepository: { lidMapping: { getPNForLID: async () => null } } }
  s.sock = sock
  const A = '15550000001@s.whatsapp.net', B = '15550000002@s.whatsapp.net', C = '15550000003@s.whatsapp.net', G = '1203630@g.us'
  await s.onHistory(sock, { syncType: 0,
    chats: [{ id: A, name: 'Text chat', conversationTimestamp: 1790000300 }, { id: B, name: 'Only a call', conversationTimestamp: 1790000200 },
      { id: C, name: 'Nothing yet', conversationTimestamp: 1790000100 }, { id: G, name: 'A group', conversationTimestamp: 1790000000 }],
    messages: [
      { key: { remoteJid: A, id: 'A0', fromMe: false }, message: { protocolMessage: {} }, messageTimestamp: 1790000000 },   // a note, older
      { key: { remoteJid: A, id: 'A1', fromMe: false }, message: { conversation: 'hello' }, messageTimestamp: 1790000300 },
      { key: { remoteJid: B, id: 'B1', fromMe: true }, messageStubType: 40, messageTimestamp: 1790000200 },                // missed call note
    ] })
  const batches = Object.fromEntries(emitted.filter((e) => e.type === 'history_batch').map((e) => [e.phone, e]))
  assert.deepEqual(Object.keys(batches).sort(), ['+15550000001', '+15550000002', '+15550000003'])   // no group
  assert.deepEqual(batches['+15550000001'].messages.map((m) => m.wa_id), ['A1'])
  assert.deepEqual(batches['+15550000001'].anchor, { id: 'A0', from_me: false, at: new Date(1790000000 * 1000).toISOString() })
  assert.deepEqual(batches['+15550000002'].messages, [])
  assert.equal(batches['+15550000002'].anchor.id, 'B1')
  assert.equal(batches['+15550000003'].last_at, new Date(1790000100 * 1000).toISOString())
  assert.equal(batches['+15550000003'].anchor, undefined)
  // an answer to an old-message ask that names an older note moves the starting point back
  emitted.length = 0
  await s.onHistory(sock, { syncType: 6, chats: [], messages: [{ key: { remoteJid: A, id: 'A-1', fromMe: false }, message: { protocolMessage: {} }, messageTimestamp: 1789990000 }] })
  const moved = emitted.find((e) => e.type === 'history_anchor')
  assert.deepEqual([moved.phone, moved.anchor.id], ['+15550000001', 'A-1'])
})

test('delete for everyone: sent to the chat address the message lives in, and to the plain number too', async () => {
  const manager = new SessionManager({ sessionsDir: fs.mkdtempSync(path.join(os.tmpdir(), 'gw-rv-')), outbox: null, log: { info() {}, warn() {}, error() {} } })
  const s = manager.get('acc1', true)
  const sent = []
  s.sock = { sendMessage: async (jid, content) => { sent.push([jid, content.delete?.remoteJid, content.delete?.id]) } }
  s.state = 'connected'
  await s.revoke('+15551234567', 'M1', '998877@lid')
  assert.deepEqual(sent, [['998877@lid', '998877@lid', 'M1'], ['15551234567@s.whatsapp.net', '15551234567@s.whatsapp.net', 'M1']])
  sent.length = 0
  await s.revoke('+15551234567', 'M2')             // no address known: the plain number only
  assert.deepEqual(sent, [['15551234567@s.whatsapp.net', '15551234567@s.whatsapp.net', 'M2']])
})
