import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

import { CONFIRMATIONS_STORE, DATA_DIR as SERVED_DIR } from "./paths";

import { PASSWORD, USERS } from "./users";

const AGENT_DIR = path.resolve(__dirname, "../../agent");

export function agent(args: string[], extraEnv: Record<string, string> = {}) {
  execFileSync("uv", ["run", ...args], {
    cwd: AGENT_DIR,
    stdio: ["ignore", "ignore", "inherit"],
    env: { ...process.env, DATABASE_URL: process.env.TEST_DATABASE_URL ?? "", ...extraEnv },
  });
}

const DATA_DIR = path.resolve(AGENT_DIR, "var/synthetic");

/** Fresh schema, one user per role, and the synthetic export imported. */
export default function globalSetup() {
  agent(["alembic", "downgrade", "base"]);
  agent(["alembic", "upgrade", "head"]);
  for (const user of Object.values(USERS)) {
    agent(
      ["innova-agent", "create-user", "--email", user.email, "--name", user.name, "--role", user.role],
      { INNOVA_NEW_USER_PASSWORD: PASSWORD },
    );
  }
  agent(["innova-agent", "import", "--data-dir", DATA_DIR]);
  // a fresh synthetic confirmations store on this run's package (the store is insert-only)
  for (const file of [CONFIRMATIONS_STORE, `${CONFIRMATIONS_STORE}.wal`]) fs.rmSync(file, { force: true });
  agent(["innova-agent", "confirmations", "seed-synthetic", "--data-dir", SERVED_DIR, "--out", CONFIRMATIONS_STORE]);
}

/** Read-only SQL against the test database (counts only), for audit assertions. */
export function sql(query: string): string {
  return execFileSync(
    "uv",
    ["run", "python", "-c", "import os,sys,sqlalchemy as s;e=s.create_engine(os.environ['DATABASE_URL']);print(e.connect().execute(s.text(sys.argv[1])).scalar())", query],
    { cwd: AGENT_DIR, env: { ...process.env, DATABASE_URL: process.env.TEST_DATABASE_URL ?? "" } },
  )
    .toString()
    .trim();
}
