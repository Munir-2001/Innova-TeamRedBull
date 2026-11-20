/** The card of the sign-in and forbidden pages, in the look of system/ui. */
export function AuthCard({ kicker, title, children }: { kicker: string; title: string; children: React.ReactNode }) {
  return (
    <main className="auth-page">
      <section className="auth-card">
        <strong className="auth-brand">INNOVA</strong>
        <span className="auth-kicker">{kicker}</span>
        <h1>{title}</h1>
        {children}
      </section>
    </main>
  );
}
