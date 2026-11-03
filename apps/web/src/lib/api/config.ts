import "server-only";

/** The agent's base URL and the internal token (server-side env only, never sent to the browser). */
export function agentConfig(): { baseUrl: string; token: string } {
  const baseUrl = process.env.AGENT_API_URL;
  const token = process.env.INTERNAL_API_TOKEN;
  if (!baseUrl || !token) {
    throw new Error("AGENT_API_URL and INTERNAL_API_TOKEN must be set");
  }
  return { baseUrl: baseUrl.replace(/\/$/, ""), token };
}
