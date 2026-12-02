/**
 * The few texts system/web still renders: sign-in, forbidden, and the decision rules of the
 * `/api/ui` door. Every screen's text lives in system/ui (`src/i18n.ts`).
 */
export type AreaMessages<T> = { readonly [K in keyof T]: string };

export const en = {
  "app.title": "Supplier control · Innova",
  "app.description": "Supplier delays of the day, what they hit, and the proposed action.",

  "title.signIn": "Sign in",
  "title.forbidden": "No access",

  "login.kicker": "Supplier control",
  "login.tagline": "Delivery dates won't chase themselves.",
  "login.footer": "Read-only advisor: nothing is sent and nothing is written to the ERP without a planner.",
  "login.title": "Sign in",
  "login.description": "Innova material planning. Sign in with your work account.",
  "login.ended": "Your session ended. Sign in again.",
  "login.email": "Email",
  "login.password": "Password",
  "login.submit": "Log in",
  "login.pending": "Signing in…",
  "login.wrong": "Email or password is wrong, or too many attempts. Try again in a few minutes.",
  "login.unavailable": "Sign-in is unavailable right now. Check that the agent service is running.",
  "login.google": "Sign in with Google",
  "login.or": "or",
  "login.googleRefused": "This Google account cannot sign in here. Ask an admin to add your work email in Settings.",

  "forbidden.kicker": "Supplier control",
  "forbidden.text": "Your role ({role}) cannot open that page. Ask an admin if you need it.",
  "forbidden.back": "Back to the app",

  "decision.tooLong": "Keep the reason under {max} characters",
  "decision.reasonEdit": "A reason is required to edit",
  "decision.reasonReject": "A reason is required to reject",
} as const;

export const it: AreaMessages<typeof en> = {
  "app.title": "Controllo fornitori · Innova",
  "app.description": "I ritardi dei fornitori del giorno, cosa colpiscono e l’azione proposta.",

  "title.signIn": "Accedi",
  "title.forbidden": "Accesso negato",

  "login.kicker": "Controllo fornitori",
  "login.tagline": "Le date di consegna non si sollecitano da sole.",
  "login.footer": "Consulente in sola lettura: nulla viene inviato né scritto nell'ERP senza un pianificatore.",
  "login.title": "Accedi",
  "login.description": "Pianificazione materiali Innova. Accedi con l'account di lavoro.",
  "login.ended": "La sessione è terminata. Accedi di nuovo.",
  "login.email": "Email",
  "login.password": "Password",
  "login.submit": "Accedi",
  "login.pending": "Accesso in corso…",
  "login.wrong": "Email o password errate, o troppi tentativi. Riprova tra qualche minuto.",
  "login.unavailable": "L'accesso non è disponibile ora. Controlla che il servizio agent sia attivo.",
  "login.google": "Accedi con Google",
  "login.or": "oppure",
  "login.googleRefused": "Questo account Google non può accedere qui. Chiedi a un amministratore di aggiungere la tua email di lavoro nelle Impostazioni.",

  "forbidden.kicker": "Controllo fornitori",
  "forbidden.text": "Il tuo ruolo ({role}) non può aprire quella pagina. Chiedi a un amministratore se ti serve.",
  "forbidden.back": "Torna all’app",

  "decision.tooLong": "Il motivo deve stare sotto i {max} caratteri",
  "decision.reasonEdit": "Serve un motivo per modificare",
  "decision.reasonReject": "Serve un motivo per rifiutare",
};
