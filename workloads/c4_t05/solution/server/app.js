import express from "express";
import { randomInt } from "node:crypto";

const ALPHA = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
function validUrl(s) {
  if (typeof s !== "string") return false;
  try { const u = new URL(s); return (u.protocol === "http:" || u.protocol === "https:") && !!u.host; }
  catch { return false; }
}

export function createApp() {
  const app = express();
  app.use(express.json());
  const links = new Map(); // code -> link, insertion ordered
  const newCode = () => {
    let c;
    do { c = Array.from({ length: 6 }, () => ALPHA[randomInt(ALPHA.length)]).join(""); } while (links.has(c));
    return c;
  };

  app.post("/api/links", (req, res) => {
    const url = req.body?.url;
    if (!validUrl(url)) return res.status(400).json({ error: "Invalid URL" });
    for (const l of links.values()) if (l.url === url) return res.status(200).json(l);
    const l = { code: newCode(), url, hits: 0 };
    links.set(l.code, l);
    res.status(201).json(l);
  });
  app.get("/api/links", (req, res) => res.json([...links.values()].reverse()));
  app.get("/api/links/:code", (req, res) => {
    const l = links.get(req.params.code);
    return l ? res.json(l) : res.status(404).json({ error: "not found" });
  });
  app.delete("/api/links/:code", (req, res) => {
    if (!links.delete(req.params.code)) return res.status(404).json({ error: "not found" });
    res.status(204).end();
  });
  app.get("/:code([A-Za-z0-9]{6})", (req, res) => {
    const l = links.get(req.params.code);
    if (!l) return res.status(404).json({ error: "not found" });
    l.hits += 1;
    res.redirect(302, l.url);
  });
  return app;
}
