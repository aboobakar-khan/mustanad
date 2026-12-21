const { SHELVES, resolveBase, keyed, clientIp, rateLimited } = require('./_lib');

// Start one question as a background job on the engine and return its id at once.
// The page then polls /api/job, so no single request has to outlive the 60s limit.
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

  let r;
  try {
    r = await fetch(keyed(base, '/ask_async'), {
      method: 'POST',
      headers: { 'content-type': 'application/json', 'accept': 'application/json' },
      body: JSON.stringify(payload)
    });
  } catch (e) {
    return res.status(502).json({ error: 'upstream_unreachable', message: 'The library engine did not answer.' });
  }

  if (!r.ok) {
    return res.status(r.status === 403 ? 502 : r.status).json({
      error: 'upstream_error',
      message: r.status === 403 ? 'The library key was refused.' : 'The library engine returned an error.',
      status: r.status
    });
  }

  let d = null;
  try { d = await r.json(); } catch (e) { d = null; }
  if (!d || !d.job) return res.status(502).json({ error: 'no_job' });

  return res.status(200).json({ job: d.job, state: d.state || 'running' });
};
