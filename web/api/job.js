const { resolveBase, keyed, clientIp } = require('./_lib');

// Poll one running job. The page asks about once a second, so this keeps its own
// generous per-instance ceiling instead of the 10-a-minute question limit.
const polls = new Map();
function pollLimited(ip, max = 240, windowMs = 60000) {
  const now = Date.now();
  const rec = polls.get(ip) || { n: 0, t: now };
  if (now - rec.t > windowMs) { rec.n = 0; rec.t = now; }
  rec.n += 1;
  polls.set(ip, rec);
  if (polls.size > 5000) polls.clear();
  return rec.n > max;
}

module.exports = async function handler(req, res) {
  res.setHeader('Cache-Control', 'no-store');

  if (req.method === 'OPTIONS') {
    res.setHeader('Allow', 'GET, OPTIONS');
    return res.status(204).end();
  }
  if (req.method !== 'GET') {
    res.setHeader('Allow', 'GET, OPTIONS');
    return res.status(405).json({ error: 'method_not_allowed' });
  }

  const q = req.query || {};
  const id = String(q.id || '').trim();
  if (!/^[a-f0-9]{8,64}$/.test(id)) return res.status(400).json({ error: 'bad_id' });
  let since = parseInt(q.since || '0', 10);
  if (!isFinite(since) || since < 0) since = 0;

  if (pollLimited(clientIp(req))) {
    return res.status(429).json({ error: 'rate_limited' });
  }

  const base = await resolveBase();
  if (!base) {
    return res.status(502).json({ error: 'upstream_unreachable', message: 'The library engine is not reachable right now.' });
  }

  let r;
  try {
    r = await fetch(keyed(base, '/job/' + id + '?since=' + since), { headers: { 'accept': 'application/json' } });
  } catch (e) {
    return res.status(502).json({ error: 'upstream_unreachable', message: 'The library engine did not answer.' });
  }

  if (r.status === 404) return res.status(404).json({ error: 'unknown_job' });
  if (!r.ok) return res.status(502).json({ error: 'upstream_error', status: r.status });

  let d = null;
  try { d = await r.json(); } catch (e) { d = null; }
  if (!d) return res.status(502).json({ error: 'bad_upstream_json' });
  return res.status(200).json(d);
};
