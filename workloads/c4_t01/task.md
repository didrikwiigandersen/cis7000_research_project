Build a todo-list web app in this repository (Express API in server/, React UI in client/,
Vite for the frontend; dependencies are already installed and there is no network).

API — implement `createApp()` in server/app.js; it must return a new app with its own empty
in-memory store on every call. All bodies are JSON.
- `GET /api/todos` → 200, array of `{id, title, done}` in creation order. `id` is a string.
- `POST /api/todos` with `{title}` → 201 and the new todo (`done: false`). Title is trimmed;
  an empty or missing title → 400 `{error}`.
- `PATCH /api/todos/:id` with `{done}` and/or `{title}` → 200 and the updated todo; unknown id → 404.
- `DELETE /api/todos/:id` → 204; unknown id → 404.

UI — client/App.jsx (default export `App`). Talk to the API with `fetch` and relative `/api/...`
URLs only.
- On load, show the todos from `GET /api/todos`.
- A text input labelled "New todo" and a button "Add" that POSTs and shows the new item.
- Each todo is a checkbox whose accessible name is the todo title; toggling it PATCHes `done`.
- Each todo has a button labelled "Delete <title>" that DELETEs it and removes it from the list.
- A footer showing "<n> items left" (count of not-done todos; use "1 item left" for one).

Make sure `npm run build` succeeds. Write your own tests with vitest (`npx vitest run`) and run them.
