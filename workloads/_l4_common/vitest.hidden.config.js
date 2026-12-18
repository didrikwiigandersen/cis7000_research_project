// Config for the hidden acceptance tests (kept outside the agent's repo).
export default {
  esbuild: { jsx: "automatic" },
  test: { include: ["__hidden__/**/*.test.{js,jsx}"], testTimeout: 15000 },
};
