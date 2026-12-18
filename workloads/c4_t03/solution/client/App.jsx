import { useCallback, useEffect, useState } from "react";

const CATS = ["Food", "Transport", "Rent", "Other"];
const money = (x) => "$" + Number(x || 0).toFixed(2);
const thisMonth = () => new Date().toISOString().slice(0, 7);

export default function App() {
  const [month, setMonth] = useState(thisMonth());
  const [list, setList] = useState([]);
  const [sum, setSum] = useState({ total: 0, byCategory: {} });
  const [form, setForm] = useState({ description: "", amount: "", category: "Food", date: "" });

  const load = useCallback(async () => {
    const [l, s] = await Promise.all([
      fetch(`/api/expenses?month=${month}`).then((r) => r.json()),
      fetch(`/api/summary?month=${month}`).then((r) => r.json()),
    ]);
    setList(l); setSum(s);
  }, [month]);
  useEffect(() => { load(); }, [load]);

  async function add(e) {
    e.preventDefault();
    const body = { ...form, amount: parseFloat(form.amount) };
    const r = await fetch("/api/expenses", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (r.ok) { setForm({ ...form, description: "", amount: "" }); load(); }
  }
  async function remove(x) {
    const r = await fetch(`/api/expenses/${x.id}`, { method: "DELETE" });
    if (r.ok) load();
  }
  const field = (k, extra = {}) => ({ id: k, value: form[k], onChange: (e) => setForm({ ...form, [k]: e.target.value }), ...extra });

  return (
    <main>
      <h1>Expenses</h1>
      <label htmlFor="month">Month</label>
      <input id="month" type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
      <form onSubmit={add}>
        <label htmlFor="description">Description</label><input {...field("description")} />
        <label htmlFor="amount">Amount</label><input {...field("amount", { type: "number", step: "0.01" })} />
        <label htmlFor="category">Category</label>
        <select {...field("category")}>{CATS.map((c) => <option key={c}>{c}</option>)}</select>
        <label htmlFor="date">Date</label><input {...field("date", { type: "date" })} />
        <button type="submit">Add expense</button>
      </form>
      <ul>
        {list.map((x) => (
          <li key={x.id}>
            {x.date} {x.description} {money(x.amount)} ({x.category})
            <button aria-label={`Delete ${x.description}`} onClick={() => remove(x)}>×</button>
          </li>
        ))}
      </ul>
      <p>Total: <span data-testid="total">{money(sum.total)}</span></p>
      <ul>{CATS.map((c) => <li key={c}>{c}: <span data-testid={`cat-${c}`}>{money(sum.byCategory?.[c])}</span></li>)}</ul>
    </main>
  );
}
