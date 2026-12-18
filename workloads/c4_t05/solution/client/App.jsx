import { useEffect, useState } from "react";

const valid = (s) => { try { const u = new URL(s); return u.protocol === "http:" || u.protocol === "https:"; } catch { return false; } };

export default function App() {
  const [links, setLinks] = useState([]);
  const [url, setUrl] = useState("");
  const [error, setError] = useState("");
  const load = () => fetch("/api/links").then((r) => r.json()).then(setLinks);
  useEffect(() => { load(); }, []);

  async function shorten(e) {
    e.preventDefault();
    if (!valid(url)) return setError("Invalid URL");
    const r = await fetch("/api/links", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url }) });
    if (!r.ok) return setError("Invalid URL");
    setError(""); setUrl(""); load();
  }
  async function remove(l) {
    const r = await fetch(`/api/links/${l.code}`, { method: "DELETE" });
    if (r.ok) load();
  }

  return (
    <main>
      <h1>Shortener</h1>
      <form onSubmit={shorten}>
        <label htmlFor="url">URL</label>
        <input id="url" value={url} onChange={(e) => setUrl(e.target.value)} />
        <button type="submit">Shorten</button>
      </form>
      {error && <p role="alert">{error}</p>}
      <button onClick={load}>Refresh</button>
      <ul>
        {links.map((l) => (
          <li key={l.code}>
            <a href={`/${l.code}`}>{`/${l.code}`}</a> <span>{l.url}</span>{" "}
            <span>{l.hits} {l.hits === 1 ? "hit" : "hits"}</span>
            <button aria-label={`Delete ${l.code}`} onClick={() => remove(l)}>×</button>
          </li>
        ))}
      </ul>
    </main>
  );
}
