import { it, expect } from "vitest";
import request from "supertest";
import { createApp } from "../server/app.js";

it("creates notes with normalized tags, filters and searches", async () => {
  const app = createApp();
  const a = await request(app).post("/api/notes").send({ title: "Groceries", body: "milk and eggs", tags: [" Food", "food", "home "] });
  expect(a.status).toBe(201);
  expect(a.body.tags).toEqual(["food", "home"]);
  await request(app).post("/api/notes").send({ title: "Trip", body: "Book MILK bar", tags: ["travel"] });
  await request(app).post("/api/notes").send({ title: "Recipes", body: "pasta", tags: ["food"] });
  expect((await request(app).get("/api/notes")).body.map((n) => n.title)).toEqual(["Recipes", "Trip", "Groceries"]);
  expect((await request(app).get("/api/notes?tag=food")).body.map((n) => n.title)).toEqual(["Recipes", "Groceries"]);
  expect((await request(app).get("/api/notes?q=milk")).body.map((n) => n.title)).toEqual(["Trip", "Groceries"]);
  expect((await request(app).get("/api/notes?q=milk&tag=food")).body.map((n) => n.title)).toEqual(["Groceries"]);
  expect((await request(app).get("/api/tags")).body).toEqual([
    { tag: "food", count: 2 }, { tag: "home", count: 1 }, { tag: "travel", count: 1 }]);
});

it("updates, deletes and validates", async () => {
  const app = createApp();
  expect((await request(app).post("/api/notes").send({ title: " ", body: "x" })).status).toBe(400);
  const n = (await request(app).post("/api/notes").send({ title: "A", body: "b" })).body;
  expect(n.tags).toEqual([]);
  const u = await request(app).put(`/api/notes/${n.id}`).send({ title: "A2", body: "c", tags: ["X"] });
  expect(u.status).toBe(200);
  expect(u.body).toMatchObject({ title: "A2", body: "c", tags: ["x"] });
  expect((await request(app).put("/api/notes/zz").send({ title: "q", body: "" })).status).toBe(404);
  expect((await request(app).delete(`/api/notes/${n.id}`)).status).toBe(204);
  expect((await request(app).delete(`/api/notes/${n.id}`)).status).toBe(404);
  expect((await request(createApp()).get("/api/notes")).body).toEqual([]);
});
