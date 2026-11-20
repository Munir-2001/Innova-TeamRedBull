/**
 * Italian dictionary (the default UI language). Typed against the English keys: a key missing
 * here fails `tsc`.
 */
import type { Messages } from "./en";
import * as auth from "./messages/auth";

export const it: Messages = { ...auth.it };
