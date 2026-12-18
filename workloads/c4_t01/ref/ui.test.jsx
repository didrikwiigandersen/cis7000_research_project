// @vitest-environment jsdom
import { afterEach, beforeEach, describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import App from "../client/App.jsx";

let todos, next;
function fakeFetch(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const body = opts.body ? JSON.parse(opts.body) : {};
  const path = String(url).replace(/^https?:\/\/[^/]+/, "");
  const res = (status, d) => { const data = d == null ? d : JSON.parse(JSON.stringify(d)); return Promise.resolve({ ok: status < 300, status,
    json: () => Promise.resolve(data), text: () => Promise.resolve(JSON.stringify(data ?? "")) }); };
  if (path === "/api/todos" && method === "GET") return res(200, todos);
  if (path === "/api/todos" && method === "POST") {
    const t = { id: String(next++), title: body.title.trim(), done: false }; todos.push(t); return res(201, t);
  }
  const m = path.match(/^\/api\/todos\/(.+)$/);
  const t = m && todos.find((x) => x.id === m[1]);
  if (!t) return res(404, { error: "not found" });
  if (method === "PATCH") { Object.assign(t, body); return res(200, t); }
  if (method === "DELETE") { todos = todos.filter((x) => x !== t); return res(204, null); }
  return res(405, {});
}
beforeEach(() => {
  todos = [{ id: "1", title: "milk", done: false }, { id: "2", title: "eggs", done: true }]; next = 3;
  vi.stubGlobal("fetch", vi.fn(fakeFetch));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("todo UI", () => {
  it("loads, adds, toggles and deletes", async () => {
    render(<App />);
    expect((await screen.findByRole("checkbox", { name: "milk" })).checked).toBe(false);
    expect(screen.getByRole("checkbox", { name: "eggs" }).checked).toBe(true);
    expect(screen.getByText(/1 item left/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("New todo"), { target: { value: "bread" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(await screen.findByRole("checkbox", { name: "bread" })).toBeTruthy();
    await screen.findByText(/2 items left/);
    fireEvent.click(screen.getByRole("checkbox", { name: "milk" }));
    await waitFor(() => expect(todos.find((t) => t.title === "milk").done).toBe(true));
    await screen.findByText(/1 item left/);
    fireEvent.click(screen.getByRole("button", { name: "Delete eggs" }));
    await waitFor(() => expect(screen.queryByRole("checkbox", { name: "eggs" })).toBeNull());
    expect(todos.map((t) => t.title)).toEqual(["milk", "bread"]);
  });
});
