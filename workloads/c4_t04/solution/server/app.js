import express from "express";

const COLS = ["todo", "doing", "done"];

export function createApp() {
  const app = express();
  app.use(express.json());
  let cards = [];
  let next = 1;
  const sorted = () => [...cards].sort((a, b) => COLS.indexOf(a.column) - COLS.indexOf(b.column) || a.position - b.position);
  const inCol = (c) => sorted().filter((x) => x.column === c);
  const renum = (c) => inCol(c).forEach((x, i) => (x.position = i));

  app.get("/api/cards", (req, res) => res.json(sorted()));
  app.post("/api/cards", (req, res) => {
    const title = String(req.body?.title ?? "").trim();
    const column = req.body?.column ?? "todo";
    if (!title || !COLS.includes(column)) return res.status(400).json({ error: "bad card" });
    const c = { id: String(next++), title, column, position: inCol(column).length };
    cards.push(c);
    res.status(201).json(c);
  });
  app.patch("/api/cards/:id", (req, res) => {
    const c = cards.find((x) => x.id === req.params.id);
    if (!c) return res.status(404).json({ error: "not found" });
    const column = req.body?.column;
    if (!COLS.includes(column)) return res.status(400).json({ error: "bad column" });
    const old = c.column;
    c.position = Infinity; c.column = column;
    renum(old); renum(column);
    res.json(c);
  });
  app.delete("/api/cards/:id", (req, res) => {
    const c = cards.find((x) => x.id === req.params.id);
    if (!c) return res.status(404).json({ error: "not found" });
    cards = cards.filter((x) => x !== c);
    renum(c.column);
    res.status(204).end();
  });
  return app;
}
