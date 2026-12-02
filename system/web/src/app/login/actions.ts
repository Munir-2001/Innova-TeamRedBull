"use server";

import { AuthError } from "next-auth";

import { signIn } from "@/auth";
import { safeRedirectPath } from "@/lib/access";
import { getT } from "@/lib/i18n/server";

export type LoginState = { error: string | null };

export async function login(_prev: LoginState, formData: FormData): Promise<LoginState> {
  const redirectTo = safeRedirectPath(formData.get("callbackUrl"));
  try {
    await signIn("credentials", {
      email: formData.get("email"),
      password: formData.get("password"),
      redirectTo,
    });
  } catch (error) {
    if (error instanceof AuthError) {
      const t = await getT();
      return { error: error.type === "CredentialsSignin" ? t("login.wrong") : t("login.unavailable") };
    }
    throw error; // includes the NEXT_REDIRECT thrown on success
  }
  return { error: null };
}

/** Start "Sign in with Google" (only reachable when it is configured: the button is not
 * rendered otherwise, and Auth.js has no such provider). A refusal comes back to /login with
 * `?error=AccessDenied`. */
export async function loginWithGoogle(formData: FormData): Promise<void> {
  await signIn("google", { redirectTo: safeRedirectPath(formData.get("callbackUrl")) });
}
