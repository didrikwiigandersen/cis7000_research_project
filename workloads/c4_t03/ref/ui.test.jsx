// @vitest-environment jsdom
import { afterEach, beforeEach, it, expect, vi } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import { makeFetch } from "./fake_fetch.js";
import App from "../client/App.jsx";

const CATS = ["Food", "Transport", "Rent", "Other"];
let exps, next;
const r2 = (x) => Math.round(x * 100) / 100;
const inMonth = (q) => exps.filter((e) => !q.get("month") || e.date.startsWith(q.get("month")));
beforeEach(() => {
  exps = [{ id: "1", description: "rent", amount: 1200, category: "Rent", date: "2026-11-01" },
          { id: "2", description: "lunch", amount: 12.5, category: "Food", date: "2026-11-15" },
          { id: "3", description: "old", amount: 99, category: "Other", date: "2026-10-31" }];
  next = 4;
  vi.stubGlobal("fetch", vi.fn(makeFetch([
    ["GET", /^\/api\/expenses$/, (m, b, q) => [200, inMonth(q)]],
    ["GET", /^\/api\/summary$/, (m, b, q) => { const l = inMonth(q); const by = {};
      CATS.forEach((c) => (by[c] = r2(l.filter((e) => e.category === c).reduce((s, e) => s + e.amount, 0))));
      return [200, { month: q.get("month"), total: r2(l.reduce((s, e) => s + e.amount, 0)), byCategory: by }]; }],
    ["POST", /^\/api\/expenses$/, (m, b) => { const e = { id: String(next++), ...b }; exps.push(e); return [201, e]; }],
    ["DELETE", /^\/api\/expenses\/(.+)$/, (m) => { exps = exps.filter((e) => e.id !== m[1]); return [204, null]; }],
  ])));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("switches month, adds, totals and deletes", async () => {
  render(<App />);
  fireEvent.change(await screen.findByLabelText("Month"), { target: { value: "2026-11" } });
  await waitFor(() => expect(screen.getByTestId("total").textContent).toContain("$1212.50"));
  expect(screen.getByTestId("cat-Food").textContent).toContain("$12.50");
  expect(screen.getByTestId("cat-Other").textContent).toContain("$0.00");
  expect(screen.queryByText("old")).toBeNull();
  fireEvent.change(screen.getByLabelText("Description"), { target: { value: "taxi" } });
  fireEvent.change(screen.getByLabelText("Amount"), { target: { value: "20.25" } });
  fireEvent.change(screen.getByLabelText("Category"), { target: { value: "Transport" } });
  fireEvent.change(screen.getByLabelText("Date"), { target: { value: "2026-11-20" } });
  fireEvent.click(screen.getByRole("button", { name: "Add expense" }));
  await waitFor(() => expect(screen.getByTestId("total").textContent).toContain("$1232.75"));
  const added = exps.find((e) => e.description === "taxi");
  expect(added).toMatchObject({ amount: 20.25, category: "Transport", date: "2026-11-20" });
  expect(typeof added.amount).toBe("number");
  expect(screen.getByTestId("cat-Transport").textContent).toContain("$20.25");
  fireEvent.click(screen.getByRole("button", { name: "Delete rent" }));
  await waitFor(() => expect(screen.getByTestId("total").textContent).toContain("$32.75"));
  fireEvent.change(screen.getByLabelText("Month"), { target: { value: "2026-10" } });
  await waitFor(() => expect(screen.getByTestId("total").textContent).toContain("$99.00"));
});
