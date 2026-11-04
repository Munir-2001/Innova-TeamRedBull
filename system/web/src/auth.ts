import NextAuth, { type DefaultSession } from "next-auth";
import Credentials from "next-auth/providers/credentials";

import { verifyCredentials } from "@/lib/agent";
import { isRole, type Role } from "@/lib/roles";

declare module "next-auth" {
  interface Session {
    user: { id: string; role?: Role } & DefaultSession["user"];
  }
  interface User {
    role?: Role;
  }
}

const SESSION_MAX_AGE_S = 8 * 60 * 60; // one working day

export const { handlers, auth, signIn, signOut } = NextAuth({
  session: { strategy: "jwt", maxAge: SESSION_MAX_AGE_S },
  pages: { signIn: "/login" },
  providers: [
    Credentials({
      credentials: { email: {}, password: {} },
      authorize: async (credentials) => {
        const user = await verifyCredentials(credentials);
        if (!user) return null;
        return { id: String(user.id), email: user.email, name: user.display_name, role: user.role };
      },
    }),
  ],
  callbacks: {
    jwt({ token, user }) {
      if (user && isRole(user.role)) {
        return { ...token, role: user.role };
      }
      return token;
    },
    session({ session, token }) {
      // A token without a valid role yields a role-less session, which every guard
      // treats as signed out.
      const role = isRole(token.role) ? token.role : undefined;
      return { ...session, user: { ...session.user, id: token.sub ?? "", role } };
    },
  },
});
