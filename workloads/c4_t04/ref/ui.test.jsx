// @vitest-environment jsdom
import { afterEach, beforeEach, it, expect, vi } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor, within } from "@testing-library/react";
import { makeFetch } from "./fake_fetch.js";
import App from "../client/App.jsx";

const COLS = ["todo", "doing", "done"];
let cards, next;
const sorted = () => [...cards].sort((a, b) => COLS.indexOf(a.column) - COLS.indexOf(b.column) || a.position - b.position);
const renum = (col) => sorted().filter((c) => c.column === col).forEach((c, i) => (c.position = i));
beforeEach(() => {
  cards = [{ id: "1", title: "Spec", column: "todo", position: 0 }, { id: "2", title: "Build", column: "doing", position: 0 }];
  next = 3;
  vi.stubGlobal("fetch", vi.fn(makeFetch([
    ["GET", /^\/api\/cards$/, () => [200, sorted()]],
    ["POST", /^\/api\/cards$/, (m, b) => { const col = b.column || "todo";
      const c = { id: String(next++), title: b.title, column: col, position: cards.filter((x) => x.column === col).length };
      cards.push(c); return [201, c]; }],
    ["PATCH", /^\/api\/cards\/(.+)$/, (m, b) => { const c = cards.find((x) => x.id === m[1]); const old = c.column;
      c.column = b.column; c.position = 1e9; renum(old); renum(b.column); return [200, c]; }],
    ["DELETE", /^\/api\/cards\/(.+)$/, (m) => { const c = cards.find((x) => x.id === m[1]);
      cards = cards.filter((x) => x !== c); renum(c.column); return [204, null]; }],
  ])));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const col = (name) => within(screen.getByRole("region", { name }));

it("renders columns, adds, moves and deletes cards", async () => {
  render(<App />);
  await waitFor(() => expect(col("To do").getByText("Spec")).toBeTruthy());
  expect(col("Doing").getByText("Build")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Move Spec left" })).toBeNull();
  fireEvent.change(screen.getByLabelText("New card"), { target: { value: "Test" } });
  fireEvent.click(screen.getByRole("button", { name: "Add card" }));
  await waitFor(() => expect(col("To do").getByText("Test")).toBeTruthy());
  fireEvent.click(screen.getByRole("button", { name: "Move Spec right" }));
  await waitFor(() => expect(col("Doing").getByText("Spec")).toBeTruthy());
  expect(col("To do").queryByText("Spec")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Move Build right" }));
  await waitFor(() => expect(col("Done").getByText("Build")).toBeTruthy());
  expect(screen.queryByRole("button", { name: "Move Build right" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Move Build left" }));
  await waitFor(() => expect(col("Doing").getAllByText(/Spec|Build/).map((e) => e.textContent)).toEqual(["Spec", "Build"]));
  fireEvent.click(screen.getByRole("button", { name: "Delete Test" }));
  await waitFor(() => expect(screen.queryByText("Test")).toBeNull());
  expect(cards.map((c) => c.title).sort()).toEqual(["Build", "Spec"]);
});
