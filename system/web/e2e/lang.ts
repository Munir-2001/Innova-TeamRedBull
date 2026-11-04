/** The language toggle's cookie set to English (most specs assert the English UI). */
export const EN_COOKIE = {
  name: "innova_lang",
  value: "en",
  domain: "localhost",
  path: "/",
  expires: -1,
  httpOnly: false,
  secure: false,
  sameSite: "Lax" as const,
};
