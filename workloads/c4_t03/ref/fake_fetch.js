// Minimal fake of fetch for UI tests: routes = [[method, /regex/, (match, body, query) => [status, data]]].
export function makeFetch(routes) {
  return (url, opts = {}) => {
    const method = (opts.method || "GET").toUpperCase();
    const body = opts.body ? JSON.parse(opts.body) : {};
    const u = new URL(String(url), "http://localhost");
    for (const [m, re, fn] of routes) {
      const match = m === method && u.pathname.match(re);
      if (match) {
        const [status, d] = fn(match, body, u.searchParams);
        const data = d == null ? d : JSON.parse(JSON.stringify(d));
        return Promise.resolve({ ok: status < 300, status, json: () => Promise.resolve(data),
          text: () => Promise.resolve(JSON.stringify(data ?? "")) });
      }
    }
    return Promise.resolve({ ok: false, status: 404, json: () => Promise.resolve({ error: "nf" }), text: () => Promise.resolve("") });
  };
}
