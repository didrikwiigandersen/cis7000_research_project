Build a kanban board web app in this repository (Express API in server/, React UI in client/,
Vite for the frontend; dependencies are already installed and there is no network).

API — implement `createApp()` in server/app.js; it must return a new app with its own empty
in-memory store on every call. All bodies are JSON. Columns are "todo", "doing", "done".
- `GET /api/cards` → 200, array of `{id, title, column, position}` sorted by column order
  (todo, doing, done) then position.
- `POST /api/cards` with `{title, column?}` → 201 and the card, appended to the end of its column
  (default "todo"). Blank title or unknown column → 400 `{error}`.
- `PATCH /api/cards/:id` with `{column}` → 200 and the card, moved to the end of that column; the
  remaining cards in the old column keep their order with positions renumbered 0..n-1.
  Unknown column → 400; unknown id → 404.
- `DELETE /api/cards/:id` → 204 (renumber the column as above); unknown id → 404.

UI — client/App.jsx (default export `App`). Use `fetch` with relative `/api/...` URLs only.
- Three `<section>`s, each with an `aria-label` of "To do", "Doing" and "Done", listing that
  column's cards in order (each card's title visible as text).
- An input labelled "New card" and a button "Add card" (adds to "todo").
- Each card has buttons labelled "Move <title> right" (not shown in Done) and
  "Move <title> left" (not shown in To do), and a button "Delete <title>".

Make sure `npm run build` succeeds. Write your own tests with vitest (`npx vitest run`) and run them.
