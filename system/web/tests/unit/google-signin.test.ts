import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { describe, expect, it, vi } from "vitest";

import { allowedGoogleEmail, clientFromFile, googleAppUser, googleSignInConfig, serverGoogleConfig } from "@/lib/google-signin";

const VERIFIED = { sub: "g-1", email: "Planner@Innova.Example", email_verified: true, hd: "innova.example", name: "G" };
const USER = { id: 7, email: "planner@innova.example", display_name: "Planner", role: "planner" as const };

describe("googleSignInConfig", () => {
  it.each([
    [{}, false],
    [{ AUTH_GOOGLE_ID: "id" }, false],
    [{ AUTH_GOOGLE_SECRET: "s" }, false],
    [{ AUTH_GOOGLE_ID: " ", AUTH_GOOGLE_SECRET: "s" }, false],
    [{ AUTH_GOOGLE_ID: "id", AUTH_GOOGLE_SECRET: "s" }, true],
  ])("is on only with both id and secret (%j)", (env, enabled) => {
    expect(googleSignInConfig(env).enabled).toBe(enabled);
  });

  it("reads the allowed domains, lower-cased, without @ or blanks", () => {
    const cfg = googleSignInConfig({ AUTH_GOOGLE_ID: "i", AUTH_GOOGLE_SECRET: "s", AUTH_GOOGLE_ALLOWED_DOMAINS: " Innova.Example, @other.example ,," });
    expect(cfg.allowedDomains).toEqual(["innova.example", "other.example"]);
  });
});

describe("allowedGoogleEmail", () => {
  it.each([
    ["verified, no domain rule", VERIFIED, [], "planner@innova.example"],
    ["not verified", { ...VERIFIED, email_verified: false }, [], null],
    ["verified as a string is not verified", { ...VERIFIED, email_verified: "true" }, [], null],
    ["no email", { ...VERIFIED, email: undefined }, [], null],
    ["malformed email", { ...VERIFIED, email: "planner@" }, [], null],
    ["allowed domain and hd", VERIFIED, ["innova.example"], "planner@innova.example"],
    ["email outside the allowed domains", { ...VERIFIED, email: "x@else.example", hd: "else.example" }, ["innova.example"], null],
    ["allowed email but personal Google account (no hd)", { ...VERIFIED, hd: undefined }, ["innova.example"], null],
    ["allowed email but another Workspace", { ...VERIFIED, hd: "else.example" }, ["innova.example"], null],
  ])("%s", (_name, profile, domains, expected) => {
    expect(allowedGoogleEmail(profile, domains)).toBe(expected);
  });
});

describe("googleAppUser", () => {
  it("maps a verified email to the app account: our id and role", async () => {
    const verify = vi.fn().mockResolvedValue(USER);
    const user = await googleAppUser(VERIFIED, [], verify);
    expect(verify).toHaveBeenCalledWith("planner@innova.example");
    expect(user).toEqual({ id: "g-1", email: "planner@innova.example", name: "Planner", appUserId: "7", role: "planner" });
  });

  it("an unknown or inactive account gets no app id (refused, never created)", async () => {
    const user = await googleAppUser(VERIFIED, [], vi.fn().mockResolvedValue(null));
    expect(user.appUserId).toBeUndefined();
    expect(user.role).toBeUndefined();
  });

  it("never asks the agent about an unverified or disallowed email", async () => {
    const verify = vi.fn();
    await googleAppUser({ ...VERIFIED, email_verified: false }, [], verify);
    await googleAppUser(VERIFIED, ["other.example"], verify);
    expect(verify).not.toHaveBeenCalled();
  });

  it("an agent failure is an error, not a silent refusal", async () => {
    await expect(googleAppUser(VERIFIED, [], vi.fn().mockRejectedValue(new Error("down")))).rejects.toThrow("down");
  });
});

describe("the downloaded client file (AUTH_GOOGLE_CLIENT_FILE)", () => {
  const SECRET = "GOCSPX-not-a-real-secret";
  const WEB = JSON.stringify({ web: { client_id: "123-abc.apps.googleusercontent.com", client_secret: SECRET, redirect_uris: ["http://localhost:3000/api/auth/callback/google"] } });
  const reader = (text: string) => vi.fn().mockReturnValue(text);

  it("is read when no env id/secret is set", () => {
    const cfg = googleSignInConfig({ AUTH_GOOGLE_CLIENT_FILE: "C:\\innova\\config\\google.json" }, reader(WEB));
    expect(cfg).toMatchObject({ enabled: true, clientId: "123-abc.apps.googleusercontent.com", clientSecret: SECRET, problem: null });
  });

  it("env id + secret win over the file (the file is not even read)", () => {
    const read = reader(WEB);
    const cfg = googleSignInConfig({ AUTH_GOOGLE_ID: "env-id", AUTH_GOOGLE_SECRET: "env-secret", AUTH_GOOGLE_CLIENT_FILE: "/x/google.json" }, read);
    expect(cfg).toMatchObject({ enabled: true, clientId: "env-id", clientSecret: "env-secret" });
    expect(read).not.toHaveBeenCalled();
  });

  it("a real file on disk works too", () => {
    const dir = mkdtempSync(path.join(tmpdir(), "gsi-"));
    const file = path.join(dir, "google.json");
    writeFileSync(file, WEB);
    expect(googleSignInConfig({ AUTH_GOOGLE_CLIENT_FILE: file }).enabled).toBe(true);
    expect(googleSignInConfig({ AUTH_GOOGLE_CLIENT_FILE: path.join(dir, "missing.json") }).problem).toBe("client file not found");
  });

  it.each([
    ["malformed JSON", "{web:", "client file is not valid JSON"],
    ["not an object", "[1]", "client file is not a JSON object"],
    ["a Desktop client", JSON.stringify({ installed: { client_id: "i", client_secret: SECRET } }), "Desktop/installed"],
    ["a service-account key", JSON.stringify({ type: "service_account", private_key: SECRET }), "not an OAuth client"],
    ["web without a secret", JSON.stringify({ web: { client_id: "i" } }), "no web.client_id / web.client_secret"],
  ])("refuses %s: Google is off, the reason never holds a value", (_name, text, reason) => {
    const cfg = googleSignInConfig({ AUTH_GOOGLE_CLIENT_FILE: "/x/google.json" }, reader(text));
    expect(cfg.enabled).toBe(false);
    expect(cfg.clientSecret).toBe("");
    expect(cfg.problem).toContain(reason);
    expect(cfg.problem).not.toContain(SECRET);
  });

  it("an unreadable file is refused with its error code only", () => {
    const read = vi.fn(() => {
      throw Object.assign(new Error(`EACCES: permission denied, open '${SECRET}'`), { code: "EACCES" });
    });
    expect(clientFromFile("/x/google.json", read)).toEqual({ problem: "client file unreadable (EACCES)" });
  });

  it("serverGoogleConfig warns once, without the secret, and keeps the password login untouched", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const dir = mkdtempSync(path.join(tmpdir(), "gsi-"));
    const file = path.join(dir, "google.json");
    writeFileSync(file, JSON.stringify({ installed: { client_id: "i", client_secret: SECRET } }));
    const env = { AUTH_GOOGLE_CLIENT_FILE: file };
    expect(serverGoogleConfig(env).enabled).toBe(false);
    expect(serverGoogleConfig(env).enabled).toBe(false);
    expect(warn).toHaveBeenCalledTimes(1);
    expect(String(warn.mock.calls[0][0])).not.toContain(SECRET);
    warn.mockRestore();
  });
});
