import { it, expect } from "vitest";
import request from "supertest";
import { createApp } from "../server/app.js";

const post = (app, b) => request(app).post("/api/cards").send(b);
const view = async (app) => (await request(app).get("/api/cards")).body.map((c) => `${c.column}:${c.position}:${c.title}`);

it("adds, moves, renumbers and deletes", async () => {
  const app = createApp();
  const a = (await post(app, { title: "A" })).body;
  await post(app, { title: "B" });
  await post(app, { title: "C" });
  await post(app, { title: "D", column: "done" });
  expect(a).toMatchObject({ title: "A", column: "todo", position: 0 });
  expect(typeof a.id).toBe("string");
  const m = await request(app).patch(`/api/cards/${a.id}`).send({ column: "doing" });
  expect(m.status).toBe(200);
  expect(m.body).toMatchObject({ column: "doing", position: 0 });
  expect(await view(app)).toEqual(["todo:0:B", "todo:1:C", "doing:0:A", "done:0:D"]);
  const b = (await request(app).get("/api/cards")).body.find((c) => c.title === "B");
  await request(app).patch(`/api/cards/${b.id}`).send({ column: "doing" });
  expect(await view(app)).toEqual(["todo:0:C", "doing:0:A", "doing:1:B", "done:0:D"]);
  expect((await request(app).delete(`/api/cards/${a.id}`)).status).toBe(204);
  expect(await view(app)).toEqual(["todo:0:C", "doing:0:B", "done:0:D"]);
});

it("validates", async () => {
  const app = createApp();
  expect((await post(app, { title: "" })).status).toBe(400);
  expect((await post(app, { title: "x", column: "later" })).status).toBe(400);
  const c = (await post(app, { title: "x" })).body;
  expect((await request(app).patch(`/api/cards/${c.id}`).send({ column: "nope" })).status).toBe(400);
  expect((await request(app).patch("/api/cards/zz").send({ column: "done" })).status).toBe(404);
  expect((await request(app).delete("/api/cards/zz")).status).toBe(404);
  expect((await request(createApp()).get("/api/cards")).body).toEqual([]);
});
