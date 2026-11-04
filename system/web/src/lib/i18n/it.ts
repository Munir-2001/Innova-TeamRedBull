/**
 * Italian dictionary (the default UI language). Typed against the English keys: a key missing
 * here (or in any area's `it`) fails `tsc`.
 */
import type { Messages } from "./en";
import * as common from "./messages/common";
import * as customers from "./messages/customers";
import * as dev from "./messages/dev";
import * as events from "./messages/events";
import * as followups from "./messages/followups";
import * as inbox from "./messages/inbox";
import * as orders from "./messages/orders";
import * as settings from "./messages/settings";
import * as shell from "./messages/shell";
import * as suppliers from "./messages/suppliers";
import * as table from "./messages/table";

export const it: Messages = {
  ...common.it,
  ...shell.it,
  ...table.it,
  ...events.it,
  ...orders.it,
  ...customers.it,
  ...followups.it,
  ...inbox.it,
  ...suppliers.it,
  ...settings.it,
  ...dev.it,
};
