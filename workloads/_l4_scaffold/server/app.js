import express from "express";

// Must return a NEW app with its own empty in-memory store on every call.
export function createApp() {
  const app = express();
  app.use(express.json());
  // TODO: implement the API described in the task.
  return app;
}
