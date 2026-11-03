export const PASSWORD = "e2e password long enough";

export const USERS = {
  planner: { email: "planner@e2e.example", name: "E2E Planner", role: "planner" },
  admin: { email: "admin@e2e.example", name: "E2E Admin", role: "admin" },
  controller: { email: "controller@e2e.example", name: "E2E Controller", role: "controller" },
  revoked: { email: "revoked@e2e.example", name: "E2E Revoked", role: "planner" },
  // v2 role model (e2e/scoping.spec.ts); with the legacy defaults they read as planner / controller
  buyer: { email: "buyer@e2e.example", name: "E2E Buyer", role: "buyer" },
  sales: { email: "sales@e2e.example", name: "E2E Sales", role: "sales" },
} as const;
