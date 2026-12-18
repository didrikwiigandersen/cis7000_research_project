import express from "express";

const CATS = ["Food", "Transport", "Rent", "Other"];
const r2 = (x) => Math.round(x * 100) / 100;
function validDate(s) {
  if (typeof s !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(s)) return false;
  const d = new Date(s + "T00:00:00Z");
  return !isNaN(d) && d.toISOString().slice(0, 10) === s;
}

export function createApp() {
  const app = express();
  app.use(express.json());
  let exps = [];
  let next = 1;
  const inMonth = (m) => exps.filter((e) => !m || e.date.startsWith(m + "-"))
    .map((e, i) => [e, i]).sort((a, b) => a[0].date.localeCompare(b[0].date) || a[1] - b[1]).map((x) => x[0]);

  app.post("/api/expenses", (req, res) => {
    const { description, amount, category, date } = req.body || {};
    if (typeof description !== "string" || !description.trim()) return res.status(400).json({ error: "description" });
    if (typeof amount !== "number" || !(amount > 0)) return res.status(400).json({ error: "amount" });
    if (!CATS.includes(category)) return res.status(400).json({ error: "category" });
    if (!validDate(date)) return res.status(400).json({ error: "date" });
    const e = { id: String(next++), description: description.trim(), amount, category, date };
    exps.push(e);
    res.status(201).json(e);
  });
  app.get("/api/expenses", (req, res) => res.json(inMonth(req.query.month)));
  app.delete("/api/expenses/:id", (req, res) => {
    if (!exps.some((e) => e.id === req.params.id)) return res.status(404).json({ error: "not found" });
    exps = exps.filter((e) => e.id !== req.params.id);
    res.status(204).end();
  });
  app.get("/api/summary", (req, res) => {
    const l = inMonth(req.query.month);
    const byCategory = {};
    CATS.forEach((c) => (byCategory[c] = r2(l.filter((e) => e.category === c).reduce((s, e) => s + e.amount, 0))));
    res.json({ month: req.query.month ?? null, total: r2(l.reduce((s, e) => s + e.amount, 0)), byCategory });
  });
  return app;
}
