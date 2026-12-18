// @vitest-environment jsdom
import { afterEach, beforeEach, it, expect, vi } from "vitest";
import { render, screen, fireEvent, cleanup, waitFor } from "@testing-library/react";
import { makeFetch } from "./fake_fetch.js";
import App from "../client/App.jsx";

let links, n;
beforeEach(() => {
  links = [{ code: "abc123", url: "https://example.com", hits: 1 }]; n = 0;
  vi.stubGlobal("fetch", vi.fn(makeFetch([
    ["GET", /^\/api\/links$/, () => [200, [...links].reverse()]],
    ["POST", /^\/api\/links$/, (m, b) => { if (!/^https?:\/\/\S+$/.test(b.url || "")) return [400, { error: "Invalid URL" }];
      const l = { code: "new00" + n++, url: b.url, hits: 0 }; links.push(l); return [201, l]; }],
    ["DELETE", /^\/api\/links\/(.+)$/, (m) => { links = links.filter((l) => l.code !== m[1]); return [204, null]; }],
  ])));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("shortens, shows hits, validates, refreshes and deletes", async () => {
  render(<App />);
  expect(await screen.findByText("/abc123")).toBeTruthy();
  expect(screen.getByText(/\b1 hit\b/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText("URL"), { target: { value: "not a url" } });
  fireEvent.click(screen.getByRole("button", { name: "Shorten" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/Invalid URL/);
  fireEvent.change(screen.getByLabelText("URL"), { target: { value: "https://docs.example/x" } });
  fireEvent.click(screen.getByRole("button", { name: "Shorten" }));
  expect(await screen.findByText("/new000")).toBeTruthy();
  expect(screen.getByText("https://docs.example/x")).toBeTruthy();
  links[0].hits = 5;
  fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
  expect(await screen.findByText(/\b5 hits\b/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Delete abc123" }));
  await waitFor(() => expect(screen.queryByText("/abc123")).toBeNull());
  expect(links.map((l) => l.code)).toEqual(["new000"]);
});
