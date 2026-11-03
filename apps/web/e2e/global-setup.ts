import { execFileSync } from "node:child_process";
import path from "node:path";

import { PASSWORD, USERS } from "./users";

const AGENT_DIR = path.resolve(__dirname, "../../../services/agent");

export function agent(args: string[], extraEnv: Record<string, string> = {}) {
  execFileSync("uv", ["run", ...args], {
    cwd: AGENT_DIR,
    stdio: ["ignore", "ignore", "inherit"],
    env: { ...process.env, DATABASE_URL: process.env.TEST_DATABASE_URL ?? "", ...extraEnv },
  });
}

const DATA_DIR = path.resolve(AGENT_DIR, "var/synthetic");

/** Fresh schema, one user per role, and an engine run so the follow-up queue has drafts. */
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
  agent(["innova-agent", "replay", "--as-of", "2025-06-30", "--data-dir", DATA_DIR]);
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
