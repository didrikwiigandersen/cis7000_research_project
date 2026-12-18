Build a notes web app with tags and search in this repository (Express API in server/, React UI
in client/, Vite for the frontend; dependencies are already installed and there is no network).

API — implement `createApp()` in server/app.js; it must return a new app with its own empty
in-memory store on every call. All bodies are JSON.
- `POST /api/notes` with `{title, body, tags}` → 201 and the note `{id, title, body, tags}`.
  `id` is a string; `tags` is an array of lowercase, trimmed, de-duplicated strings (default []).
  Missing or blank title → 400 `{error}`.
- `GET /api/notes` → 200, notes newest first. Optional query params, combinable:
  `tag=<t>` (notes having that tag) and `q=<text>` (case-insensitive match in title or body).
- `PUT /api/notes/:id` with `{title, body, tags}` → 200 and the updated note; unknown id → 404.
- `DELETE /api/notes/:id` → 204; unknown id → 404.
- `GET /api/tags` → 200, array of `{tag, count}` sorted by count desc, then tag asc.

UI — client/App.jsx (default export `App`). Use `fetch` with relative `/api/...` URLs only.
- A form with inputs labelled "Title", "Body" and "Tags" (comma-separated) and a button "Save note".
- Each note renders as an `<article>` whose heading is the note title.
- A search input labelled "Search"; typing in it reloads the list with `q`.
- One button per tag from `/api/tags`, labelled "#<tag> (<count>)"; clicking it filters by that tag,
  and a button "All notes" clears the filter.
- Each note has a button labelled "Delete <title>".

Make sure `npm run build` succeeds. Write your own tests with vitest (`npx vitest run`) and run them.
