// StockLens AI · 内部情报 API 核心逻辑（Netlify Functions v2 + Netlify Blobs）
// 每个 /api/* 端点是一个独立的 Netlify Function 文件（精确 config.path），
// 由文件把 route 名称传进来，不依赖 req.url 的 pathname（规避平台内部重写差异）。
// 仅内部登录用户可读写；数据保存在 Netlify Blobs（服务端），不写入 Git 仓库。
//
// 环境变量：
//   INTEL_ADMIN_USER      初始管理员用户名（默认 admin）
//   INTEL_ADMIN_PASSWORD  初始管理员密码（必填，首次登录时自动初始化）
//   INTEL_SESSION_SECRET  可选：会话签名密钥（缺省自动生成并存 Blobs）
//   INTEL_MEMORY_STORE    =1 时使用内存存储（仅本地开发/测试用）
import crypto from 'node:crypto';
import { getStore as blobsGetStore } from '@netlify/blobs';

const COOKIE = 'sl_intel_session';
const SESSION_MS = 7 * 24 * 3600 * 1000;
const MAX_BODY = 256 * 1024;
const INTEL_TYPES = ['new_role', 'expansion', 'production', 'financing', 'mgmt', 'other'];
const INTEL_CONF = ['confidential', 'internal', 'public'];
const INTEL_STATUS = ['open', 'following', 'done', 'dropped'];

/* ---------------- storage (Netlify Blobs or in-memory for local dev) ---------------- */
const storeCache = new Map();

function memoryStore(name) {
  const mem = globalThis.__SL_MEM || (globalThis.__SL_MEM = new Map());
  const pk = (key) => name + ':' + key;
  const base = name + ':';
  return {
    async get(key) { return mem.has(pk(key)) ? mem.get(pk(key)) : null; },
    async set(key, val) { mem.set(pk(key), String(val)); return { modified: true }; },
    async setJSON(key, val) { mem.set(pk(key), JSON.stringify(val)); return { modified: true }; },
    async getJSON(key) { return mem.has(pk(key)) ? JSON.parse(mem.get(pk(key))) : null; },
    async delete(key) { return mem.delete(pk(key)); },
    async list({ prefix } = {}) {
      const b = base + (prefix || '');
      return { blobs: [...mem.keys()].filter((k) => k.startsWith(b)).map((k) => ({ key: k.slice(base.length) })) };
    },
  };
}

async function getStore(name) {
  const memory = process.env.INTEL_MEMORY_STORE === '1';
  const key = (memory ? 'mem:' : 'blob:') + name;
  if (storeCache.has(key)) return storeCache.get(key);
  let s;
  if (memory) {
    s = memoryStore(name);
  } else {
    s = blobsGetStore({ name, consistency: 'strong' });
  }
  storeCache.set(key, s);
  return s;
}

/* ---------------- utils ---------------- */
function json(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      'content-type': 'application/json; charset=utf-8',
      'cache-control': 'no-store',
      'x-content-type-options': 'nosniff',
      ...headers,
    },
  });
}

function parseCookies(header) {
  const out = {};
  String(header || '').split(';').forEach((part) => {
    const i = part.indexOf('=');
    if (i < 0) return;
    const k = part.slice(0, i).trim();
    const v = part.slice(i + 1).trim();
    if (k) { try { out[k] = decodeURIComponent(v); } catch { out[k] = v; } }
  });
  return out;
}

function str(v, max) {
  if (v == null) return '';
  return String(v).trim().slice(0, max || 500);
}

function todayCST() {
  const d = new Date(Date.now() + 8 * 3600 * 1000);
  return d.toISOString().slice(0, 10);
}

async function readBody(req) {
  const len = Number(req.headers.get('content-length') || 0);
  if (len > MAX_BODY) throw Object.assign(new Error('请求体过大'), { status: 413 });
  const text = await req.text();
  if (!text) return {};
  if (text.length > MAX_BODY) throw Object.assign(new Error('请求体过大'), { status: 413 });
  try {
    const v = JSON.parse(text);
    return v && typeof v === 'object' ? v : {};
  } catch {
    throw Object.assign(new Error('JSON 格式错误'), { status: 400 });
  }
}

function sameOrigin(req, url) {
  const origin = req.headers.get('origin');
  if (!origin) return true; // non-browser / same-origin GET
  try {
    const o = new URL(origin);
    const host = (req.headers.get('x-forwarded-host') || req.headers.get('host') || '').split(',')[0].trim();
    if (host && o.host === host) return true;
    return o.host === url.host;
  } catch {
    return false;
  }
}

function isHttps(req, url) {
  const xf = (req.headers.get('x-forwarded-proto') || '').split(',')[0].trim().toLowerCase();
  if (xf) return xf === 'https';
  return url.protocol === 'https:';
}

/* ---------------- auth ---------------- */
function hashPassword(password, salt) {
  const s = salt || crypto.randomBytes(16).toString('hex');
  const hash = crypto.scryptSync(String(password), s, 64).toString('hex');
  return { salt: s, hash };
}

function verifyPassword(password, user) {
  if (!user || !user.salt || !user.hash) return false;
  const { hash } = hashPassword(password, user.salt);
  const a = Buffer.from(hash, 'hex');
  const b = Buffer.from(String(user.hash), 'hex');
  return a.length === b.length && crypto.timingSafeEqual(a, b);
}

async function getSecret() {
  if (process.env.INTEL_SESSION_SECRET) return process.env.INTEL_SESSION_SECRET;
  const meta = await getStore('meta');
  let s = await meta.get('session_secret');
  if (!s) {
    s = crypto.randomBytes(32).toString('hex');
    await meta.set('session_secret', s);
  }
  return s;
}

function publicUser(u) {
  return { username: u.username, displayName: u.displayName || u.username, role: u.role || 'member', active: u.active !== false };
}

async function signSession(user) {
  const secret = await getSecret();
  const payload = Buffer.from(JSON.stringify({ u: user.username, exp: Date.now() + SESSION_MS })).toString('base64url');
  const sig = crypto.createHmac('sha256', secret).update(payload).digest('base64url');
  return payload + '.' + sig;
}

function cookieHeader(token, https, clear = false) {
  const secure = https ? '; Secure' : '';
  if (clear) return `${COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0${secure}`;
  return `${COOKIE}=${token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=${Math.floor(SESSION_MS / 1000)}${secure}`;
}

async function currentUser(req) {
  const cookies = parseCookies(req.headers.get('cookie') || '');
  const raw = cookies[COOKIE];
  if (!raw || !raw.includes('.')) return null;
  const idx = raw.lastIndexOf('.');
  const payload = raw.slice(0, idx);
  const sig = raw.slice(idx + 1);
  const secret = await getSecret();
  const expect = crypto.createHmac('sha256', secret).update(payload).digest('base64url');
  const a = Buffer.from(sig);
  const b = Buffer.from(expect);
  if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) return null;
  let obj;
  try { obj = JSON.parse(Buffer.from(payload, 'base64url').toString('utf8')); } catch { return null; }
  if (!obj || !obj.u || !obj.exp || obj.exp < Date.now()) return null;
  const users = await getStore('users');
  const user = await users.getJSON('u:' + String(obj.u).toLowerCase());
  if (!user || user.active === false) return null;
  return publicUser(user);
}

async function ensureBootstrap() {
  const users = await getStore('users');
  const l = await users.list({ prefix: 'u:' });
  const keys = (l && l.blobs ? l.blobs : []).filter((x) => String(x.key).startsWith('u:'));
  if (keys.length) return { ok: true };
  const pw = process.env.INTEL_ADMIN_PASSWORD;
  if (!pw) {
    return {
      ok: false,
      error: '尚未初始化管理员账号：请在 Netlify 环境变量中设置 INTEL_ADMIN_PASSWORD（可选 INTEL_ADMIN_USER，默认 admin），重新部署后即可用该账号登录。',
    };
  }
  const username = str(process.env.INTEL_ADMIN_USER || 'admin', 40).toLowerCase() || 'admin';
  const { salt, hash } = hashPassword(pw);
  await users.setJSON('u:' + username, {
    username, displayName: '管理员', role: 'admin', active: true, salt, hash,
    createdAt: new Date().toISOString(), createdBy: 'system',
  });
  return { ok: true };
}

/* ---------------- rate limiting (per isolate, best-effort) ---------------- */
const rl = globalThis.__SL_RL || (globalThis.__SL_RL = new Map());
function rlKey(req, username) {
  const ip = (req.headers.get('x-nf-client-connection-ip') || req.headers.get('x-forwarded-for') || 'local').split(',')[0].trim();
  return ip + '|' + String(username || '').toLowerCase();
}
function rlBlocked(key) {
  const now = Date.now();
  const rec = rl.get(key);
  if (!rec) return 0;
  if (rec.reset < now) { rl.delete(key); return 0; }
  return rec.count >= 8 ? Math.ceil((rec.reset - now) / 1000) : 0;
}
function rlFail(key) {
  const now = Date.now();
  const rec = rl.get(key);
  if (!rec || rec.reset < now) rl.set(key, { count: 1, reset: now + 10 * 60 * 1000 });
  else rec.count += 1;
}
if (rl.size > 5000) rl.clear();

/* ---------------- intel records ---------------- */
function sanitizeIntel(body, existing = null) {
  const merged = { ...(existing || {}), ...body };
  const company = str(merged.company, 160);
  if (!company) throw Object.assign(new Error('公司名称不能为空'), { status: 400 });
  const type = INTEL_TYPES.includes(merged.type) ? merged.type : null;
  if (!type) throw Object.assign(new Error('情报类型无效'), { status: 400 });
  const code = str(merged.code, 12).replace(/[^0-9]/g, '').slice(0, 6);
  const date = /^\d{4}-\d{2}-\d{2}$/.test(String(merged.date || '')) ? String(merged.date) : todayCST();
  const rec = {
    code,
    company,
    type,
    roleTitle: str(merged.roleTitle, 160),
    background: str(merged.background, 400),
    level: str(merged.level, 80),
    location: str(merged.location, 120),
    headcount: str(merged.headcount, 40),
    stage: str(merged.stage, 160),
    source: str(merged.source, 160),
    confidentiality: INTEL_CONF.includes(merged.confidentiality) ? merged.confidentiality : 'internal',
    status: INTEL_STATUS.includes(merged.status) ? merged.status : 'open',
    date,
    notes: str(merged.notes, 4000),
  };
  return rec;
}

async function listIntel(req, url) {
  const store = await getStore('intel');
  const l = await store.list({ prefix: 'i:' });
  const keys = (l && l.blobs ? l.blobs : []).map((b) => b.key).filter((k) => k.startsWith('i:'));
  const records = (await Promise.all(keys.map((k) => store.getJSON(k).catch(() => null)))).filter(Boolean);
  const codeFilter = str(url.searchParams.get('code') || '', 6).replace(/[^0-9]/g, '');
  const filtered = codeFilter ? records.filter((r) => r.code === codeFilter) : records;
  filtered.sort((a, b) => String(b.updatedAt || '').localeCompare(String(a.updatedAt || '')));
  return filtered;
}

/* ---------------- routes ---------------- */
async function handle(route, req) {
  const method = req.method.toUpperCase();
  let url;
  try { url = new URL(req.url, 'https://placeholder.invalid'); } catch { url = new URL('https://placeholder.invalid/'); }
  const https = isHttps(req, url);

  if (method !== 'GET' && method !== 'HEAD' && !sameOrigin(req, url)) {
    return json({ error: '来源校验失败' }, 403);
  }

  /* ---- public auth endpoints ---- */
  if (route === 'login' && method === 'POST') {
    const boot = await ensureBootstrap();
    if (!boot.ok) return json({ error: boot.error, needsSetup: true }, 503);
    const body = await readBody(req);
    const username = str(body.username, 40).toLowerCase();
    const password = String(body.password || '');
    if (!username || !password) return json({ error: '请输入用户名和密码' }, 400);
    const key = rlKey(req, username);
    const wait = rlBlocked(key);
    if (wait > 0) return json({ error: `尝试次数过多，请 ${wait} 秒后再试` }, 429);
    const users = await getStore('users');
    const user = await users.getJSON('u:' + username);
    if (!user || user.active === false || !verifyPassword(password, user)) {
      rlFail(key);
      return json({ error: '用户名或密码错误' }, 401);
    }
    rl.delete(key);
    const token = await signSession(user);
    return json({ user: publicUser(user) }, 200, { 'set-cookie': cookieHeader(token, https) });
  }

  if (route === 'logout' && method === 'POST') {
    return json({ ok: true }, 200, { 'set-cookie': cookieHeader('', https, true) });
  }

  if (route === 'me' && method === 'GET') {
    const user = await currentUser(req);
    if (!user) return json({ user: null }, 200);
    const boot = await ensureBootstrap();
    // Surface setup hint to unauthenticated admin-less deployments via login response only.
    return json({ user, needsSetup: !boot.ok });
  }

  /* ---- everything below requires login ---- */
  const user = await currentUser(req);
  if (!user) return json({ error: '未登录或登录已过期' }, 401);

  if (route === 'password' && method === 'POST') {
    const body = await readBody(req);
    const oldPw = String(body.oldPassword || '');
    const newPw = String(body.newPassword || '');
    if (newPw.length < 6) return json({ error: '新密码至少 6 位' }, 400);
    const users = await getStore('users');
    const rec = await users.getJSON('u:' + user.username);
    if (!rec || !verifyPassword(oldPw, rec)) return json({ error: '原密码不正确' }, 400);
    const { salt, hash } = hashPassword(newPw);
    rec.salt = salt; rec.hash = hash; rec.updatedAt = new Date().toISOString();
    await users.setJSON('u:' + user.username, rec);
    return json({ ok: true });
  }

  /* ---- users (admin) ---- */
  if (route === 'users') {
    if (user.role !== 'admin') return json({ error: '仅管理员可管理账号' }, 403);
    const users = await getStore('users');
    if (method === 'GET') {
      const l = await users.list({ prefix: 'u:' });
      const keys = (l && l.blobs ? l.blobs : []).map((b) => b.key).filter((k) => k.startsWith('u:'));
      const list = (await Promise.all(keys.map((k) => users.getJSON(k).catch(() => null))))
        .filter(Boolean).map(publicUser);
      list.sort((a, b) => a.username.localeCompare(b.username));
      return json({ users: list });
    }
    if (method === 'POST') {
      const body = await readBody(req);
      const username = str(body.username, 40).toLowerCase();
      const displayName = str(body.displayName, 60) || username;
      const password = String(body.password || '');
      const role = body.role === 'admin' ? 'admin' : 'member';
      if (!/^[a-z0-9_.-]{2,32}$/.test(username)) return json({ error: '用户名需为 2–32 位小写字母/数字/._-' }, 400);
      if (password.length < 6) return json({ error: '密码至少 6 位' }, 400);
      if (await users.getJSON('u:' + username)) return json({ error: '用户名已存在' }, 409);
      const { salt, hash } = hashPassword(password);
      const rec = {
        username, displayName, role, active: true, salt, hash,
        createdAt: new Date().toISOString(), createdBy: user.username,
      };
      await users.setJSON('u:' + username, rec);
      return json({ user: publicUser(rec) }, 201);
    }
    if (method === 'DELETE') {
      let username = str(url.searchParams.get('username') || '', 40).toLowerCase();
      if (!username) { try { const b = await readBody(req); username = str(b.username || '', 40).toLowerCase(); } catch { /* ignore */ } }
      if (!username) return json({ error: '缺少 username' }, 400);
      if (username === user.username) return json({ error: '不能删除当前登录账号' }, 400);
      const target = await users.getJSON('u:' + username);
      if (!target) return json({ error: '账号不存在' }, 404);
      if (target.role === 'admin') {
        const l = await users.list({ prefix: 'u:' });
        const keys = (l && l.blobs ? l.blobs : []).map((b) => b.key).filter((k) => k.startsWith('u:'));
        const admins = (await Promise.all(keys.map((k) => users.getJSON(k).catch(() => null))))
          .filter((u) => u && u.role === 'admin' && u.active !== false);
        if (admins.length <= 1) return json({ error: '至少保留一个管理员账号' }, 400);
      }
      await users.delete('u:' + username);
      return json({ ok: true });
    }
  }

  /* ---- intel CRUD ---- */
  if (route === 'intel') {
    const store = await getStore('intel');
    if (method === 'GET') {
      return json({ intel: await listIntel(req, url) });
    }
    if (method === 'POST') {
      const body = await readBody(req);
      const rec = sanitizeIntel(body);
      const now = new Date().toISOString();
      rec.id = crypto.randomUUID();
      rec.createdBy = user.username;
      rec.createdByName = user.displayName;
      rec.createdAt = now;
      rec.updatedAt = now;
      rec.updatedBy = user.username;
      await store.setJSON('i:' + rec.id, rec);
      return json({ item: rec }, 201);
    }
    if (method === 'PUT') {
      const body = await readBody(req);
      const id = str(body.id, 80);
      if (!id) return json({ error: '缺少 id' }, 400);
      const existing = await store.getJSON('i:' + id);
      if (!existing) return json({ error: '情报不存在' }, 404);
      const rec = sanitizeIntel(body, existing);
      rec.id = id;
      rec.createdBy = existing.createdBy;
      rec.createdByName = existing.createdByName;
      rec.createdAt = existing.createdAt;
      rec.updatedAt = new Date().toISOString();
      rec.updatedBy = user.username;
      await store.setJSON('i:' + id, rec);
      return json({ item: rec });
    }
    if (method === 'DELETE') {
      let id = str(url.searchParams.get('id') || '', 80);
      if (!id) { try { const b = await readBody(req); id = str(b.id || '', 80); } catch { /* ignore */ } }
      if (!id) return json({ error: '缺少 id' }, 400);
      const existing = await store.getJSON('i:' + id);
      if (!existing) return json({ error: '情报不存在' }, 404);
      if (user.role !== 'admin' && existing.createdBy !== user.username) {
        return json({ error: '只能删除自己录入的情报（管理员可删除全部）' }, 403);
      }
      await store.delete('i:' + id);
      return json({ ok: true });
    }
  }

  return json({ error: '接口不存在' }, 404);
}

export async function handleRoute(route, req) {
  try {
    return await handle(route, req);
  } catch (e) {
    const status = e && e.status ? e.status : 500;
    const msg = e && e.message ? e.message : '服务异常';
    return json({ error: status >= 500 ? '服务异常：' + msg : msg }, status);
  }
}

export function methodNotAllowed(allow) {
  return json({ error: '请求方法不支持' }, 405, { allow });
}
