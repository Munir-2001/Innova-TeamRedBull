/** English dictionary. Its keys are the message keys. */
import * as auth from "./messages/auth";

export const en = { ...auth.en } as const;

export type MessageKey = keyof typeof en;
export type Messages = { readonly [K in MessageKey]: string };
