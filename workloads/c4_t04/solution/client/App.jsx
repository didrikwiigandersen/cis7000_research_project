import { useEffect, useState } from "react";

const COLS = [["todo", "To do"], ["doing", "Doing"], ["done", "Done"]];
const json = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export default function App() {
  const [cards, setCards] = useState([]);
  const [title, setTitle] = useState("");
  const load = () => fetch("/api/cards").then((r) => r.json()).then(setCards);
  useEffect(() => { load(); }, []);

  async function add(e) {
    e.preventDefault();
    if (!title.trim()) return;
    const r = await fetch("/api/cards", json("POST", { title }));
    if (r.ok) { setTitle(""); load(); }
  }
  async function move(c, d) {
    const i = COLS.findIndex(([k]) => k === c.column) + d;
    const r = await fetch(`/api/cards/${c.id}`, json("PATCH", { column: COLS[i][0] }));
    if (r.ok) load();
  }
  async function remove(c) {
    const r = await fetch(`/api/cards/${c.id}`, { method: "DELETE" });
    if (r.ok) load();
  }

  return (
    <main>
      <h1>Board</h1>
      <form onSubmit={add}>
        <label htmlFor="new">New card</label>
        <input id="new" value={title} onChange={(e) => setTitle(e.target.value)} />
        <button type="submit">Add card</button>
      </form>
      <div style={{ display: "flex", gap: 16 }}>
        {COLS.map(([key, label], ci) => (
          <section key={key} aria-label={label}>
            <h2>{label}</h2>
            {cards.filter((c) => c.column === key).map((c) => (
              <div key={c.id}>
                <span>{c.title}</span>
                {ci > 0 && <button aria-label={`Move ${c.title} left`} onClick={() => move(c, -1)}>←</button>}
                {ci < 2 && <button aria-label={`Move ${c.title} right`} onClick={() => move(c, 1)}>→</button>}
                <button aria-label={`Delete ${c.title}`} onClick={() => remove(c)}>×</button>
              </div>
            ))}
          </section>
        ))}
      </div>
    </main>
  );
}
