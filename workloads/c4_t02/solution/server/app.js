import express from "express";

const normTags = (tags) => [...new Set((Array.isArray(tags) ? tags : [])
  .map((t) => String(t).trim().toLowerCase()).filter(Boolean))];

export function createApp() {
  const app = express();
  app.use(express.json());
  let notes = [];
  let next = 1;

  app.get("/api/notes", (req, res) => {
    let out = [...notes].reverse();
    const { tag, q } = req.query;
    if (tag) out = out.filter((n) => n.tags.includes(String(tag).toLowerCase()));
    if (q) {
      const s = String(q).toLowerCase();
      out = out.filter((n) => n.title.toLowerCase().includes(s) || n.body.toLowerCase().includes(s));
    }
    res.json(out);
  });
  app.get("/api/tags", (req, res) => {
    const c = {};
    notes.forEach((n) => n.tags.forEach((t) => (c[t] = (c[t] || 0) + 1)));
    res.json(Object.entries(c).map(([tag, count]) => ({ tag, count }))
      .sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag)));
  });
  app.post("/api/notes", (req, res) => {
    const title = String(req.body?.title ?? "").trim();
    if (!title) return res.status(400).json({ error: "title required" });
    const n = { id: String(next++), title, body: String(req.body.body ?? ""), tags: normTags(req.body.tags) };
    notes.push(n);
    res.status(201).json(n);
  });
  app.put("/api/notes/:id", (req, res) => {
    const n = notes.find((x) => x.id === req.params.id);
    if (!n) return res.status(404).json({ error: "not found" });
    const title = String(req.body?.title ?? "").trim();
    if (!title) return res.status(400).json({ error: "title required" });
    Object.assign(n, { title, body: String(req.body.body ?? ""), tags: normTags(req.body.tags) });
    res.json(n);
  });
  app.delete("/api/notes/:id", (req, res) => {
    if (!notes.some((x) => x.id === req.params.id)) return res.status(404).json({ error: "not found" });
    notes = notes.filter((x) => x.id !== req.params.id);
    res.status(204).end();
  });
  return app;
}
