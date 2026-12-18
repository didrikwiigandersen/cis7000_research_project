import { useEffect, useState } from "react";

const json = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export default function App() {
  const [todos, setTodos] = useState([]);
  const [title, setTitle] = useState("");

  useEffect(() => { fetch("/api/todos").then((r) => r.json()).then(setTodos); }, []);

  async function add(e) {
    e.preventDefault();
    if (!title.trim()) return;
    const r = await fetch("/api/todos", json("POST", { title }));
    if (r.ok) { const t = await r.json(); setTodos((ts) => [...ts, t]); setTitle(""); }
  }
  async function toggle(t) {
    const r = await fetch(`/api/todos/${t.id}`, json("PATCH", { done: !t.done }));
    if (r.ok) { const u = await r.json(); setTodos((ts) => ts.map((x) => (x.id === u.id ? u : x))); }
  }
  async function remove(t) {
    const r = await fetch(`/api/todos/${t.id}`, { method: "DELETE" });
    if (r.ok) setTodos((ts) => ts.filter((x) => x.id !== t.id));
  }
  const left = todos.filter((t) => !t.done).length;

  return (
    <main>
      <h1>Todos</h1>
      <form onSubmit={add}>
        <label htmlFor="new">New todo</label>
        <input id="new" value={title} onChange={(e) => setTitle(e.target.value)} />
        <button type="submit">Add</button>
      </form>
      <ul>
        {todos.map((t) => (
          <li key={t.id}>
            <label><input type="checkbox" checked={t.done} onChange={() => toggle(t)} />{t.title}</label>
            <button aria-label={`Delete ${t.title}`} onClick={() => remove(t)}>×</button>
          </li>
        ))}
      </ul>
      <footer>{left} {left === 1 ? "item" : "items"} left</footer>
    </main>
  );
}
