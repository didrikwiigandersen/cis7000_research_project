import { it, expect } from "vitest";
import request from "supertest";
import { createApp } from "../server/app.js";

const add = (app, e) => request(app).post("/api/expenses").send(e);

it("stores, filters by month and summarizes", async () => {
  const app = createApp();
  expect((await add(app, { description: "rent", amount: 1200, category: "Rent", date: "2026-11-01" })).status).toBe(201);
  await add(app, { description: "lunch", amount: 12.345, category: "Food", date: "2026-11-15" });
  await add(app, { description: "bus", amount: 2.75, category: "Transport", date: "2026-11-03" });
  await add(app, { description: "dinner", amount: 30.1, category: "Food", date: "2026-11-15" });
  await add(app, { description: "old", amount: 99, category: "Other", date: "2026-10-31" });
  const nov = (await request(app).get("/api/expenses?month=2026-11")).body;
  expect(nov.map((e) => e.description)).toEqual(["rent", "bus", "lunch", "dinner"]);
  expect((await request(app).get("/api/expenses")).body).toHaveLength(5);
  const s = (await request(app).get("/api/summary?month=2026-11")).body;
  expect(s.month).toBe("2026-11");
  expect(s.total).toBeCloseTo(1245.2, 2);
  expect(s.byCategory).toEqual({ Food: 42.45, Transport: 2.75, Rent: 1200, Other: 0 });
});

it("validates and deletes", async () => {
  const app = createApp();
  const ok = { description: "x", amount: 1, category: "Food", date: "2026-11-01" };
  for (const bad of [{ description: " " }, { amount: 0 }, { amount: -3 }, { amount: "5" },
    { category: "Fun" }, { date: "2026-13-01" }, { date: "11/01/2026" }]) {
    expect((await add(app, { ...ok, ...bad })).status).toBe(400);
  }
  const e = (await add(app, ok)).body;
  expect(typeof e.id).toBe("string");
  expect((await request(app).delete(`/api/expenses/${e.id}`)).status).toBe(204);
  expect((await request(app).delete(`/api/expenses/${e.id}`)).status).toBe(404);
  expect((await request(createApp()).get("/api/expenses")).body).toEqual([]);
});
