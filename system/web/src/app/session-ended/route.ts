import { signOut } from "@/auth";

/** Clears the session cookie of a user who was deactivated or removed, then shows login. */
export async function GET() {
  await signOut({ redirectTo: "/login?ended=1" });
}
