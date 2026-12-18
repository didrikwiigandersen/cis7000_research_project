// @vitest-environment jsdom
import { afterEach, beforeEach, it, expect, vi } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import { makeFetch } from "./fake_fetch.js";
import App from "../client/App.jsx";

let notes, next, calls;
function list(q) {
  let out = [...notes].reverse();
  if (q.get("tag")) out = out.filter((n) => n.tags.includes(q.get("tag")));
  if (q.get("q")) out = out.filter((n) => (n.title + " " + n.body).toLowerCase().includes(q.get("q").toLowerCase()));
  return out;
}
function tags() {
  const c = {}; notes.forEach((n) => n.tags.forEach((t) => (c[t] = (c[t] || 0) + 1)));
  return Object.entries(c).map(([tag, count]) => ({ tag, count })).sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag));
}
beforeEach(() => {
  notes = [{ id: "1", title: "Groceries", body: "milk", tags: ["food"] }, { id: "2", title: "Trip", body: "Paris", tags: ["travel"] }];
  next = 3; calls = [];
  const f = makeFetch([
    ["GET", /^\/api\/notes$/, (m, b, q) => [200, list(q)]],
    ["GET", /^\/api\/tags$/, () => [200, tags()]],
    ["POST", /^\/api\/notes$/, (m, b) => { const n = { id: String(next++), title: b.title, body: b.body || "",
      tags: [...new Set((b.tags || []).map((t) => t.trim().toLowerCase()).filter(Boolean))] }; notes.push(n); return [201, n]; }],
    ["DELETE", /^\/api\/notes\/(.+)$/, (m) => { notes = notes.filter((n) => n.id !== m[1]); return [204, null]; }],
  ]);
  vi.stubGlobal("fetch", vi.fn((u, o) => { calls.push(String(u)); return f(u, o); }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("lists, creates, filters by tag, searches and deletes", async () => {
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Groceries" })).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Trip" })).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Recipes" } });
  fireEvent.change(screen.getByLabelText("Body"), { target: { value: "pasta" } });
  fireEvent.change(screen.getByLabelText("Tags"), { target: { value: "Food, dinner" } });
  fireEvent.click(screen.getByRole("button", { name: "Save note" }));
  expect(await screen.findByRole("heading", { name: "Recipes" })).toBeTruthy();
  expect(notes.at(-1).tags).toEqual(["food", "dinner"]);
  fireEvent.click(await screen.findByRole("button", { name: "#food (2)" }));
  await waitFor(() => expect(screen.queryByRole("heading", { name: "Trip" })).toBeNull());
  expect(screen.getByRole("heading", { name: "Groceries" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "All notes" }));
  expect(await screen.findByRole("heading", { name: "Trip" })).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Search"), { target: { value: "paris" } });
  await waitFor(() => expect(screen.queryByRole("heading", { name: "Groceries" })).toBeNull());
  expect(calls.some((c) => /q=paris/i.test(c))).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Delete Trip" }));
  await waitFor(() => expect(screen.queryByRole("heading", { name: "Trip" })).toBeNull());
  expect(notes.map((n) => n.title)).toEqual(["Groceries", "Recipes"]);
});
