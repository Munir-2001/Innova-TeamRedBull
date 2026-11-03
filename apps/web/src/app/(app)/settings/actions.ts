"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api/client";
import { can } from "@/lib/roles";
import { requireAccess } from "@/lib/session";

export type AssignmentResult = { ok: true; suppliers: string[]; buyerCodes: string[] } | { ok: false };

const SUPPLIER = /^\d{8}$/;
const BUYER_CODE = /^[A-Za-z0-9]{1,20}$/;
const MAX_SUPPLIERS = 5000;
const MAX_CODES = 200;

/** Replace one user's supplier accounts and buyer codes (admin; the agent checks again and audits). */
export async function saveAssignment(input: { userId: number; suppliers: string[]; buyerCodes: string[] }): Promise<AssignmentResult> {
  const user = await requireAccess("/settings/assignments");
  if (!can(user, "manage_users") || !Number.isInteger(input.userId) || input.userId <= 0) return { ok: false };
  const suppliers = [...new Set(input.suppliers)].filter((s) => SUPPLIER.test(s)).slice(0, MAX_SUPPLIERS);
  const codes = [...new Set(input.buyerCodes)].filter((c) => BUYER_CODE.test(c)).slice(0, MAX_CODES);
  try {
    const saved = await api.setAssignments(input.userId, { suppliers, buyer_codes: codes });
    revalidatePath("/settings/assignments");
    return { ok: true, suppliers: saved.suppliers, buyerCodes: saved.buyer_codes };
  } catch {
    return { ok: false };
  }
}
