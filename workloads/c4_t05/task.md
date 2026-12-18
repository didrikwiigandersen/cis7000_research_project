Build a URL shortener web app in this repository (Express API in server/, React UI in client/,
Vite for the frontend; dependencies are already installed and there is no network).

API — implement `createApp()` in server/app.js; it must return a new app with its own empty
in-memory store on every call. All bodies are JSON.
- `POST /api/links` with `{url}` → 201 and `{code, url, hits}`, where `code` is 6 characters from
  [A-Za-z0-9], unique, and `hits` starts at 0. Only absolute `http://` or `https://` URLs are
  valid; anything else → 400 `{error}`. Posting a URL that already exists returns the existing
  link with status 200 (no duplicate).
- `GET /api/links` → 200, all links, most recently created first.
- `GET /api/links/:code` → 200 and the link; unknown code → 404.
- `DELETE /api/links/:code` → 204; unknown code → 404.
- `GET /:code` (any 6-character code) → 302 redirect to the link's URL and increments `hits`;
  unknown code → 404.

UI — client/App.jsx (default export `App`). Use `fetch` with relative `/api/...` URLs only.
- An input labelled "URL" and a button "Shorten". Invalid input shows an element with
  `role="alert"` containing "Invalid URL" (validate on the client or show the server's 400).
- A list of links; each shows the short path `/<code>`, the original URL, and "<n> hits"
  (use "1 hit" for one), plus a button labelled "Delete <code>".
- A button "Refresh" that reloads the list (to see updated hit counts).

Make sure `npm run build` succeeds. Write your own tests with vitest (`npx vitest run`) and run them.
