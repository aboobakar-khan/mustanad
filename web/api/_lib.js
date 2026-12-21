// Shared helper for the library front end. Never expose the upstream URL or key to the client.
const UPSTREAMS = (process.env.LIBRARY_UPSTREAM || '')
  .split(',').map(s => s.trim().replace(/\/+$/, '')).filter(Boolean);
const KEY = process.env.LIBRARY_KEY || '';

// Remember which upstream answered last, so a tunnel change costs one probe, not one probe per request.
let good = null;
let goodAt = 0;
const GOOD_TTL = 5 * 60 * 1000;

// The shelves the corpus actually has. The engine raises on unknown names, so validate here.
const SHELVES = {
  'الفقه المالكي': "Maliki fiqh",
  'أصول الفقه': 'Legal theory (usul)',
  'الفقه الحنفي': 'Hanafi fiqh',
  'الفقه الشافعي': "Shafi'i fiqh",
  'الفتاوى': 'Fatawa',
  'الفقه الحنبلي': 'Hanbali fiqh',
  'الأدب': 'Adab',
  'التفسير': 'Tafsir',
  'العقيدة': 'Aqida',
  'الجوامع': 'Collections (jawami)',
  'الرقائق والآداب والأذكار': 'Raqaiq and adhkar',
  'كتب السنة': 'Hadith',
  'الغريب والمعاجم': 'Gharib and lexicons',
  'العلل والسؤلات الحديثية': "Hadith defects ('ilal)",
  'علوم الفقه والقواعد الفقهية': "Fiqh maxims (qawa'id)",
  'التراجم والطبقات': 'Biography (tarajim)',
  'مسائل فقهية': "Fiqh questions (masa'il)"
};

async function timedFetch(url, opts, ms) {
  const c = new AbortController();
  const t = setTimeout(() => c.abort(), ms);
  try {
    return await fetch(url, Object.assign({}, opts, { signal: c.signal }));
  } finally {
    clearTimeout(t);
  }
}

async function resolveBase() {
  const now = Date.now();
  if (good && now - goodAt < GOOD_TTL) return good;
  for (const base of UPSTREAMS) {
    try {
      const r = await timedFetch(base + '/health', { headers: { 'accept': 'application/json' } }, 8000);
      if (r.ok) {
        const j = await r.json();
        if (j && j.ok) { good = base; goodAt = now; return base; }
      }
    } catch (e) { /* try the next one */ }
  }
  // No clean probe: the engine answers /health from a thread while it is embedding on one
  // CPU, so a busy engine can miss the probe while still answering questions. Try the first
  // upstream anyway - a dead one fails at the request itself instead of here.
  return good || UPSTREAMS[0] || null;
}

function keyed(base, path) {
  const u = new URL(base + path);
  if (KEY) u.searchParams.set('k', KEY);
  return u.toString();
}

function clientIp(req) {
  const h = req.headers || {};
  const f = h['x-forwarded-for'];
  return (Array.isArray(f) ? f[0] : (f || '')).split(',')[0].trim() || h['x-real-ip'] || 'anon';
}

// Soft per-instance limit: enough for real use, enough to keep one busybody off a small VM.
const hits = new Map();
function rateLimited(ip, max = 10, windowMs = 60000) {
  const now = Date.now();
  const rec = hits.get(ip) || { n: 0, t: now };
  if (now - rec.t > windowMs) { rec.n = 0; rec.t = now; }
  rec.n += 1;
  hits.set(ip, rec);
  if (hits.size > 5000) hits.clear();
  return rec.n > max;
}

module.exports = { UPSTREAMS, KEY, SHELVES, timedFetch, resolveBase, keyed, clientIp, rateLimited };
