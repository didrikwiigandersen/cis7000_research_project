import { it, expect } from "vitest";
import request from "supertest";
import { createApp } from "../server/app.js";

it("shortens, dedupes, redirects and counts hits", async () => {
  const app = createApp();
  const a = await request(app).post("/api/links").send({ url: "https://example.com/a?x=1" });
  expect(a.status).toBe(201);
  expect(a.body.code).toMatch(/^[A-Za-z0-9]{6}$/);
  expect(a.body.hits).toBe(0);
  const again = await request(app).post("/api/links").send({ url: "https://example.com/a?x=1" });
  expect(again.status).toBe(200);
  expect(again.body.code).toBe(a.body.code);
  const b = (await request(app).post("/api/links").send({ url: "http://b.org" })).body;
  expect(b.code).not.toBe(a.body.code);
  expect((await request(app).get("/api/links")).body.map((l) => l.url)).toEqual(["http://b.org", "https://example.com/a?x=1"]);
  const r = await request(app).get(`/${a.body.code}`);
  expect(r.status).toBe(302);
  expect(r.headers.location).toBe("https://example.com/a?x=1");
  await request(app).get(`/${a.body.code}`);
  expect((await request(app).get(`/api/links/${a.body.code}`)).body.hits).toBe(2);
  expect((await request(app).get("/zzzzzz")).status).toBe(404);
});

it("validates and deletes", async () => {
  const app = createApp();
  for (const url of ["", "example.com", "ftp://x.org", "javascript:alert(1)", 42]) {
    expect((await request(app).post("/api/links").send({ url })).status).toBe(400);
  }
  const l = (await request(app).post("/api/links").send({ url: "https://x.io" })).body;
  expect((await request(app).delete(`/api/links/${l.code}`)).status).toBe(204);
  expect((await request(app).get(`/api/links/${l.code}`)).status).toBe(404);
  expect((await request(app).delete(`/api/links/${l.code}`)).status).toBe(404);
  expect((await request(createApp()).get("/api/links")).body).toEqual([]);
});

it("generates many unique codes", async () => {
  const app = createApp();
  const codes = new Set();
  for (let i = 0; i < 300; i++) codes.add((await request(app).post("/api/links").send({ url: `https://e.com/${i}` })).body.code);
  expect(codes.size).toBe(300);
});
