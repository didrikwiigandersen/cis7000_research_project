Build a monthly expense tracker web app in this repository (Express API in server/, React UI in
client/, Vite for the frontend; dependencies are already installed and there is no network).

API — implement `createApp()` in server/app.js; it must return a new app with its own empty
in-memory store on every call. All bodies are JSON.
- `POST /api/expenses` with `{description, amount, category, date}` → 201 and the expense with a
  string `id`. Validation (→ 400 `{error}`): description non-blank; amount a number > 0;
  category one of "Food", "Transport", "Rent", "Other"; date a valid `YYYY-MM-DD` string.
- `GET /api/expenses?month=YYYY-MM` → 200, that month's expenses sorted by date ascending
  (ties in creation order). Without `month`, all expenses.
- `DELETE /api/expenses/:id` → 204; unknown id → 404.
- `GET /api/summary?month=YYYY-MM` → 200 `{month, total, byCategory}` where `byCategory` has all
  four categories as keys. Money values are numbers rounded to 2 decimals.

UI — client/App.jsx (default export `App`). Use `fetch` with relative `/api/...` URLs only.
- A month input labelled "Month" (format `YYYY-MM`, default: the current month); changing it
  reloads the list and summary for that month.
- A form with inputs labelled "Description", "Amount", "Category" (a select with the four
  categories) and "Date", and a button "Add expense".
- A list of the month's expenses; each has a button labelled "Delete <description>".
- The month total in an element with `data-testid="total"`, formatted like `$1234.50`, and each
  category's total in `data-testid="cat-<Category>"` (e.g. `cat-Food`) in the same format.

Make sure `npm run build` succeeds. Write your own tests with vitest (`npx vitest run`) and run them.
