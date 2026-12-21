const { SHELVES, timedFetch, resolveBase, keyed } = require('./_lib');

// The engine answers /health slowly while it is embedding, so keep the last good payload
// and serve it rather than blanking the shelf list on a busy minute.
let lastGood = null;

module.exports = async function handler(req, res) {
  res.setHeader('Cache-Control', 'public, s-maxage=300, stale-while-revalidate=600');
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    res.setHeader('Allow', 'GET, HEAD');
    return res.status(405).json({ error: 'method_not_allowed' });
  }

  const base = await resolveBase();
  if (!base) {
    return res.status(200).json(lastGood || { ok: false, books: null, passages: null, shelves: [] });
  }

  try {
    const [h, c] = await Promise.all([
      timedFetch(keyed(base, '/health'), { headers: { accept: 'application/json' } }, 8000).then(r => r.ok ? r.json() : null).catch(() => null),
      timedFetch(keyed(base, '/categories'), { headers: { accept: 'application/json' } }, 8000).then(r => r.ok ? r.json() : null).catch(() => null)
    ]);

    const shelves = c && typeof c === 'object'
      ? Object.keys(c)
          .filter(k => SHELVES[k])
          .map(k => ({ name: k, label: SHELVES[k], count: Number(c[k]) || 0 }))
          .sort((a, b) => b.count - a.count)
      : (lastGood ? lastGood.shelves : []);

    const payload = {
      ok: !!(h && h.ok),
      books: h ? h.books : (lastGood ? lastGood.books : null),
      passages: h ? h.vectors : (lastGood ? lastGood.passages : null),
      answering: h ? !!h.answering : null,
      shelves
    };
    if (payload.books && payload.passages) lastGood = payload;
    return res.status(200).json(payload);
  } catch (e) {
    return res.status(200).json(lastGood || { ok: false, books: null, passages: null, shelves: [] });
  }
};
