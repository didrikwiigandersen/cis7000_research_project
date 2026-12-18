import { describe, it, expect } from "vitest";
import request from "supertest";
import { createApp } from "../server/app.js";

describe("todo API", () => {
  it("creates, lists, updates and deletes", async () => {
    const app = createApp();
    expect((await request(app).get("/api/todos")).body).toEqual([]);
    const a = await request(app).post("/api/todos").send({ title: "  milk " });
    expect(a.status).toBe(201);
    expect(a.body).toMatchObject({ title: "milk", done: false });
    expect(typeof a.body.id).toBe("string");
    await request(app).post("/api/todos").send({ title: "eggs" });
    const list = await request(app).get("/api/todos");
    expect(list.body.map((t) => t.title)).toEqual(["milk", "eggs"]);
    const p = await request(app).patch(`/api/todos/${a.body.id}`).send({ done: true });
    expect(p.status).toBe(200);
    expect(p.body.done).toBe(true);
    expect((await request(app).delete(`/api/todos/${a.body.id}`)).status).toBe(204);
    expect((await request(app).get("/api/todos")).body.map((t) => t.title)).toEqual(["eggs"]);
  });
  it("validates and 404s", async () => {
    const app = createApp();
    expect((await request(app).post("/api/todos").send({ title: "  " })).status).toBe(400);
    expect((await request(app).post("/api/todos").send({})).status).toBe(400);
    expect((await request(app).patch("/api/todos/nope").send({ done: true })).status).toBe(404);
    expect((await request(app).delete("/api/todos/nope")).status).toBe(404);
  });
  it("isolates stores between apps", async () => {
    const a = createApp();
    await request(a).post("/api/todos").send({ title: "x" });
    expect((await request(createApp()).get("/api/todos")).body).toEqual([]);
  });
});
