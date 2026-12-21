const { SHELVES, resolveBase, keyed, clientIp, rateLimited } = require('./_lib');

// Live view of one question: the engine's step events are piped straight through as
// Server-Sent Events, so the page can show each real step as it happens instead of
// guessing from a timer. Falls back to nothing but a clean error: the page still has
// /api/ask for the plain, whole-answer path.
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
  let closed = false;
  req.on('close', () => { closed = true; try { ctrl.abort(); } catch (e) {} });

  let r;
  try {
    r = await fetch(keyed(base, '/ask_stream'), {
      method: 'POST',
      headers: { 'content-type': 'application/json', 'accept': 'text/event-stream' },
      body: JSON.stringify(payload),
      signal: ctrl.signal
    });
  } catch (e) {
    clearTimeout(stop);
    if (closed) return;
    const aborted = e && (e.name === 'AbortError' || /abort/i.test(String(e)));
    return res.status(aborted ? 504 : 502).json({
      error: aborted ? 'timeout' : 'upstream_unreachable',
      message: aborted ? 'The library took too long to start answering.' : 'The library engine did not answer.'
    });
  }

  if (!r.ok || !r.body) {
    clearTimeout(stop);
    return res.status(r.status === 403 ? 502 : (r.status === 404 ? 501 : r.status)).json({
      error: r.status === 404 ? 'stream_unsupported' : 'upstream_error',
      message: r.status === 403 ? 'The library key was refused.' : 'The library engine returned an error.',
      status: r.status
    });
  }

  res.writeHead(200, {
    'Content-Type': 'text/event-stream; charset=utf-8',
    'Cache-Control': 'no-store, no-transform',
    'Connection': 'keep-alive',
    'X-Accel-Buffering': 'no'
  });
  if (typeof res.flushHeaders === 'function') res.flushHeaders();

  const reader = r.body.getReader();
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (closed) break;
      res.write(Buffer.from(value));
    }
  } catch (e) {
    // client went away, or the engine dropped the stream: whatever arrived has arrived
  } finally {
    clearTimeout(stop);
  }
  try { res.end(); } catch (e) {}
};
