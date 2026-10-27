"use server";

import { AuthError } from "next-auth";

import { signIn } from "@/auth";
import { safeRedirectPath } from "@/lib/access";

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
      return {
        error:
          error.type === "CredentialsSignin"
            ? "Email or password is wrong, or too many attempts. Try again in a few minutes."
            : "Sign-in is unavailable right now. Check that the agent service is running.",
      };
    }
    throw error; // includes the NEXT_REDIRECT thrown on success
  }
  return { error: null };
}
