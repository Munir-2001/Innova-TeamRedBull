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

/** Fresh schema plus one user per role. */
export default function globalSetup() {
  agent(["alembic", "downgrade", "base"]);
  agent(["alembic", "upgrade", "head"]);
  for (const user of Object.values(USERS)) {
    agent(
      ["innova-agent", "create-user", "--email", user.email, "--name", user.name, "--role", user.role],
      { INNOVA_NEW_USER_PASSWORD: PASSWORD },
    );
  }
}
