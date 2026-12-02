import NextAuth, { type DefaultSession } from "next-auth";
import type { Provider } from "next-auth/providers";
import Credentials from "next-auth/providers/credentials";
import Google from "next-auth/providers/google";

import { verifyCredentials, verifyGoogleUser } from "@/lib/agent";
import { signInAllowed, tokenAfterSignIn } from "@/lib/auth-callbacks";
import { googleAppUser, serverGoogleConfig } from "@/lib/google-signin";
import { isRole, type Role } from "@/lib/roles";

declare module "next-auth" {
  interface Session {
    user: { id: string; role?: Role } & DefaultSession["user"];
  }
  interface User {
    role?: Role;
    /** our users.id, set by the Google provider when the verified email matched an account */
    appUserId?: string;
  }
}

const SESSION_MAX_AGE_S = 8 * 60 * 60; // one working day

const google = serverGoogleConfig(); // read when the server starts: restart innova-web after a change

const providers: Provider[] = [
  Credentials({
    credentials: { email: {}, password: {} },
    authorize: async (credentials) => {
      const user = await verifyCredentials(credentials);
      if (!user) return null;
      return { id: String(user.id), email: user.email, name: user.display_name, role: user.role };
    },
  }),
];
if (google.enabled) {
  providers.push(
    Google({
      clientId: google.clientId,
      clientSecret: google.clientSecret,
      authorization: { params: { prompt: "select_account" } },
      // Auth.js replaces the returned id with a random one; appUserId and role survive.
      profile: (profile) => googleAppUser(profile, google.allowedDomains, verifyGoogleUser),
    }),
  );
}

export const { handlers, auth, signIn, signOut } = NextAuth({
  session: { strategy: "jwt", maxAge: SESSION_MAX_AGE_S },
  pages: { signIn: "/login", error: "/login" },
  providers,
  callbacks: {
    signIn: ({ user, account }) => signInAllowed(user, account),
    jwt: ({ token, user, account }) => tokenAfterSignIn(token, user, account),
    session({ session, token }) {
      // A token without a valid role yields a role-less session, which every guard
      // treats as signed out.
      const role = isRole(token.role) ? token.role : undefined;
      return { ...session, user: { ...session.user, id: token.sub ?? "", role } };
    },
  },
});
