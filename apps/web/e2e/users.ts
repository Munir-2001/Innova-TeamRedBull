export const PASSWORD = "e2e password long enough";

export const USERS = {
  planner: { email: "planner@e2e.example", name: "E2E Planner", role: "planner" },
  admin: { email: "admin@e2e.example", name: "E2E Admin", role: "admin" },
  controller: { email: "controller@e2e.example", name: "E2E Controller", role: "controller" },
  revoked: { email: "revoked@e2e.example", name: "E2E Revoked", role: "planner" },
} as const;
