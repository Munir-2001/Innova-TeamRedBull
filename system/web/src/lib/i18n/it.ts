/**
 * Italian dictionary (the default UI language). Typed against the English keys: a key missing
 * here (or in any area's `it`) fails `tsc`.
 */
import type { Messages } from "./en";
import * as common from "./messages/common";
import * as customers from "./messages/customers";
import * as events from "./messages/events";
import * as orders from "./messages/orders";
import * as settings from "./messages/settings";
import * as shell from "./messages/shell";
import * as sim from "./messages/sim";
import * as table from "./messages/table";

export const it: Messages = {
  ...common.it,
  ...shell.it,
  ...table.it,
  ...events.it,
  ...orders.it,
  ...customers.it,
  ...settings.it,
  ...sim.it,
};
