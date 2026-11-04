"use client";

import { useState, useTransition } from "react";
import { toast } from "sonner";

import { MultiSelect } from "@/components/settings/multi-select";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { AssignedUser } from "@/lib/api/schemas";
import { useT } from "@/lib/i18n/client";
import { hasMessage } from "@/lib/i18n/translate";

import { saveAssignment } from "@/app/(app)/settings/actions";

/** One row per active user: its role and, for scoped roles, the supplier / buyer-code pickers. */
export function AssignmentsTable({ users, supplierAccounts, buyerCodes }: { users: AssignedUser[]; supplierAccounts: string[]; buyerCodes: string[] }) {
  const t = useT();
  if (!users.length) return <p className="p-4 text-sm text-muted-foreground">{t("assign.noUsers")}</p>;
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead className="px-4">{t("assign.col.user")}</TableHead>
          <TableHead>{t("assign.col.role")}</TableHead>
          <TableHead>{t("assign.col.suppliers")}</TableHead>
          <TableHead>{t("assign.col.codes")}</TableHead>
          <TableHead>
            <span className="sr-only">{t("assign.save")}</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {users.map((u) => (
          <AssignmentRow key={u.id} user={u} supplierAccounts={supplierAccounts} buyerCodes={buyerCodes} />
        ))}
      </TableBody>
    </Table>
  );
}

function AssignmentRow({ user, supplierAccounts, buyerCodes }: { user: AssignedUser; supplierAccounts: string[]; buyerCodes: string[] }) {
  const t = useT();
  const [suppliers, setSuppliers] = useState<string[]>(user.suppliers);
  const [codes, setCodes] = useState<string[]>(user.buyer_codes);
  const [pending, startTransition] = useTransition();
  const roleKey = `role.${user.role}`;
  const changed = suppliers.join() !== user.suppliers.join() || codes.join() !== user.buyer_codes.join();

  function save() {
    startTransition(async () => {
      const result = await saveAssignment({ userId: user.id, suppliers, buyerCodes: codes });
      if (result.ok) toast.success(t("assign.saved"));
      else toast.error(t("assign.failed"));
    });
  }

  return (
    <TableRow data-testid={`assignment-${user.id}`}>
      <TableCell className="px-4">
        <span className="flex flex-col">
          <span className="font-medium">{user.display_name}</span>
          <span className="text-xs text-muted-foreground">{user.email}</span>
        </span>
      </TableCell>
      <TableCell>{hasMessage(roleKey) ? t(roleKey) : user.role}</TableCell>
      {user.scoped ? (
        <>
          <TableCell>
            <MultiSelect
              options={supplierAccounts}
              value={suppliers}
              onChange={setSuppliers}
              label={`${t("assign.col.suppliers")} ${user.display_name}`}
              placeholder={t("assign.none")}
              searchPlaceholder={t("assign.search")}
              empty={t("assign.empty")}
              summary={(n) => t.n("assign.suppliers", n)}
              selectedLabel={t("assign.selected")}
            />
          </TableCell>
          <TableCell>
            <MultiSelect
              options={buyerCodes}
              value={codes}
              onChange={setCodes}
              label={`${t("assign.col.codes")} ${user.display_name}`}
              placeholder={t("assign.none")}
              searchPlaceholder={t("assign.search")}
              empty={t("assign.empty")}
              summary={(n) => t.n("assign.codes", n)}
              selectedLabel={t("assign.selected")}
            />
          </TableCell>
          <TableCell>
            <Button size="sm" disabled={pending || !changed} onClick={save} className="pointer-coarse:h-9">
              {t("assign.save")}
            </Button>
          </TableCell>
        </>
      ) : (
        <TableCell colSpan={3} className="text-muted-foreground">
          {t("assign.all")}
        </TableCell>
      )}
    </TableRow>
  );
}
