import { useCallback, useEffect, useState } from "react";

export default function App() {
  const [notes, setNotes] = useState([]);
  const [tags, setTags] = useState([]);
  const [tag, setTag] = useState("");
  const [q, setQ] = useState("");
  const [form, setForm] = useState({ title: "", body: "", tags: "" });

  const load = useCallback(async () => {
    const p = new URLSearchParams();
    if (tag) p.set("tag", tag);
    if (q) p.set("q", q);
    const qs = p.toString();
    const [n, t] = await Promise.all([
      fetch("/api/notes" + (qs ? "?" + qs : "")).then((r) => r.json()),
      fetch("/api/tags").then((r) => r.json()),
    ]);
    setNotes(n); setTags(t);
  }, [tag, q]);
  useEffect(() => { load(); }, [load]);

  async function save(e) {
    e.preventDefault();
    const body = { title: form.title, body: form.body, tags: form.tags.split(",") };
    const r = await fetch("/api/notes", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (r.ok) { setForm({ title: "", body: "", tags: "" }); load(); }
  }
  async function remove(n) {
    const r = await fetch(`/api/notes/${n.id}`, { method: "DELETE" });
    if (r.ok) load();
  }
  const field = (k) => ({ id: k, value: form[k], onChange: (e) => setForm({ ...form, [k]: e.target.value }) });

  return (
    <main>
      <h1>Notes</h1>
      <form onSubmit={save}>
        <label htmlFor="title">Title</label><input {...field("title")} />
        <label htmlFor="body">Body</label><textarea {...field("body")} />
        <label htmlFor="tags">Tags</label><input {...field("tags")} />
        <button type="submit">Save note</button>
      </form>
      <label htmlFor="search">Search</label>
      <input id="search" value={q} onChange={(e) => setQ(e.target.value)} />
      <nav>
        <button onClick={() => setTag("")}>All notes</button>
        {tags.map((t) => <button key={t.tag} onClick={() => setTag(t.tag)}>#{t.tag} ({t.count})</button>)}
      </nav>
      {notes.map((n) => (
        <article key={n.id}>
          <h2>{n.title}</h2>
          <p>{n.body}</p>
          <button aria-label={`Delete ${n.title}`} onClick={() => remove(n)}>Delete</button>
        </article>
      ))}
    </main>
  );
}
