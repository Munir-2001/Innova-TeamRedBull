/** Where the app goes when the session ended; an object so a test can watch it. */
export const session = {
  goToLogin(): void {
    window.location.assign("/login?callbackUrl=%2Fui");
  },
};

const ONE_YEAR = 31_536_000;

/** The same cookie as the web app's language toggle (`innova_lang`), so both stay in one language. */
export function saveLocale(locale: "it" | "en"): void {
  document.cookie = `innova_lang=${locale}; path=/; max-age=${ONE_YEAR}; samesite=lax`;
}
