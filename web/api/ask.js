const { SHELVES, resolveBase, keyed, clientIp, rateLimited } = require('./_lib');

// The plain whole-answer path: one POST, one JSON body. The page falls back here
// when the live job path cannot start, and it stays as the safe default.
module.exports = async function handler(req, res) {
  res.setHeader('Cache-Control', 'no-store');

  if (req.method === 'OPTIONS') {
    res.setHeader('Allow', 'POST, OPTIONS');
    return res.status(204).end();
  }
  if (req.method !== 'POST') {
    res.setHeader('Allow', 'POST, OPTIONS');
    return res.status(405).json({ error: 'method_not_allowed' });
  }

  let body = req.body;
  if (typeof body === 'string') {
    try { body = JSON.parse(body); } catch (e) { body = null; }
  }
  if (!body || typeof body !== 'object') return res.status(400).json({ error: 'bad_request' });

  const q = typeof body.q === 'string' ? body.q.trim() : '';
  if (!q) return res.status(400).json({ error: 'empty_question' });
  if (q.length > 500) return res.status(400).json({ error: 'too_long', limit: 500 });

  let cats = null;
  if (Array.isArray(body.categories)) {
    const wanted = body.categories.filter(c => typeof c === 'string' && Object.prototype.hasOwnProperty.call(SHELVES, c));
    if (wanted.length) cats = wanted.slice(0, 2);
  }

  if (rateLimited(clientIp(req))) {
    return res.status(429).json({ error: 'rate_limited' });
  }

  const base = await resolveBase();
  if (!base) {
    return res.status(502).json({ error: 'upstream_unreachable', message: 'The library engine is not reachable right now.' });
  }

  const payload = { q };
  if (cats) payload.categories = cats;

  const ctrl = new AbortController();
  const stop = setTimeout(() => ctrl.abort(), 56000);

  let r;
  try {
    r = await fetch(keyed(base, '/ask'), {
      method: 'POST',
      headers: { 'content-type': 'application/json', 'accept': 'application/json' },
      body: JSON.stringify(payload),
      signal: ctrl.signal
    });
  } catch (e) {
    clearTimeout(stop);
    const aborted = e && (e.name === 'AbortError' || /abort/i.test(String(e)));
    return res.status(aborted ? 504 : 502).json({
      error: aborted ? 'timeout' : 'upstream_unreachable',
      message: aborted ? 'The library took too long to answer.' : 'The library engine did not answer.'
    });
  }
  clearTimeout(stop);

  if (!r.ok) {
    return res.status(r.status === 403 ? 502 : (r.status === 404 ? 501 : r.status)).json({
      error: r.status === 403 ? 'upstream_error' : 'upstream_error',
      message: r.status === 403 ? 'The library key was refused.' : 'The library engine returned an error.',
      status: r.status
    });
  }

  let d = null;
  try { d = await r.json(); } catch (e) { d = null; }
  if (!d) return res.status(502).json({ error: 'bad_upstream_json' });
  return res.status(200).json(d);
};
