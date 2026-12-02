import { describe, expect, it } from "vitest";

import { signInAllowed, tokenAfterSignIn } from "@/lib/auth-callbacks";

const GOOGLE = { provider: "google" };
const CREDENTIALS = { provider: "credentials" };

describe("signInAllowed", () => {
  it.each([
    ["google, matched an active account", { appUserId: "7", role: "planner" as const }, GOOGLE, true],
    ["google, no account matched", {}, GOOGLE, false],
    ["google, account id but no valid role", { appUserId: "7" }, GOOGLE, false],
    ["password (authorize already decided)", {}, CREDENTIALS, true],
  ])("%s", (_name, user, account, expected) => {
    expect(signInAllowed(user, account)).toBe(expected);
  });
});

describe("tokenAfterSignIn", () => {
  it("google: our user id replaces Auth.js's random subject; the role is kept", () => {
    const token = tokenAfterSignIn({ sub: "random-uuid", email: "p@innova.example" }, { appUserId: "7", role: "admin" }, GOOGLE);
    expect(token).toEqual({ sub: "7", email: "p@innova.example", role: "admin" });
  });

  it("password: the same shape (id from authorize, role)", () => {
    const token = tokenAfterSignIn({ sub: "7" }, { role: "planner" }, CREDENTIALS);
    expect(token).toEqual({ sub: "7", role: "planner" });
  });

  it("later calls (no user) leave the token alone", () => {
    const token = { sub: "7", role: "planner" };
    expect(tokenAfterSignIn(token, undefined, undefined)).toBe(token);
  });

  it("a user without a valid role adds nothing (the session stays role-less = signed out)", () => {
    const token = { sub: "random-uuid" };
    expect(tokenAfterSignIn(token, { appUserId: "7", role: "root" as never }, GOOGLE)).toBe(token);
  });
});
