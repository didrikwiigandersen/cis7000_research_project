import express from "express";

export function createApp() {
  const app = express();
  app.use(express.json());
  let todos = [];
  let next = 1;
  const find = (id) => todos.find((t) => t.id === id);

  app.get("/api/todos", (req, res) => res.json(todos));
  app.post("/api/todos", (req, res) => {
    const title = typeof req.body?.title === "string" ? req.body.title.trim() : "";
    if (!title) return res.status(400).json({ error: "title required" });
    const t = { id: String(next++), title, done: false };
    todos.push(t);
    res.status(201).json(t);
  });
  app.patch("/api/todos/:id", (req, res) => {
    const t = find(req.params.id);
    if (!t) return res.status(404).json({ error: "not found" });
    if (typeof req.body.done === "boolean") t.done = req.body.done;
    if (typeof req.body.title === "string" && req.body.title.trim()) t.title = req.body.title.trim();
    res.json(t);
  });
  app.delete("/api/todos/:id", (req, res) => {
    if (!find(req.params.id)) return res.status(404).json({ error: "not found" });
    todos = todos.filter((t) => t.id !== req.params.id);
    res.status(204).end();
  });
  return app;
}
