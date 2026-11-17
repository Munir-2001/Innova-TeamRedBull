/** English dictionary: the union of the area dictionaries. Its keys are the message keys. */
import * as common from "./messages/common";
import * as customers from "./messages/customers";
import * as events from "./messages/events";
import * as orders from "./messages/orders";
import * as settings from "./messages/settings";
import * as shell from "./messages/shell";
import * as sim from "./messages/sim";
import * as table from "./messages/table";

export const en = {
  ...common.en,
  ...shell.en,
  ...table.en,
  ...events.en,
  ...orders.en,
  ...customers.en,
  ...settings.en,
  ...sim.en,
} as const;

export type MessageKey = keyof typeof en;
export type Messages = { readonly [K in MessageKey]: string };
