/** Where the app goes when the session ended; an object so a test can watch it. */
export const session = {
  goToLogin(): void {
    window.location.assign("/login?callbackUrl=%2Fui");
  },
  /** Hands a draft to the planner's own mail program; the tool itself has no way to mail anything. */
  openMail(subject: string, body: string): void {
    window.location.href = `mailto:?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
  },
  copy(text: string): Promise<void> {
    return navigator.clipboard.writeText(text);
  },
};

const ONE_YEAR = 31_536_000;

/** The same cookie as the web app's language toggle (`innova_lang`), so both stay in one language. */
export function saveLocale(locale: "it" | "en"): void {
  document.cookie = `innova_lang=${locale}; path=/; max-age=${ONE_YEAR}; samesite=lax`;
}
