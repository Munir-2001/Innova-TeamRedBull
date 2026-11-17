"use client";

import { useSearchParams } from "next/navigation";
import { createContext, useCallback, useContext, useMemo, useState } from "react";

import { AS_OF_PARAM, resolveAsOf } from "@/lib/asof";
import type { ShellSim } from "@/lib/sim";

type ShellState = {
  asOf: string;
  today: string;
  dataStart: string;
  dataEnd: string;
  synthetic: boolean;
  /** DEMO_REAL_DATA=true and a real package: the top bar says "Dati reali" */
  realData?: boolean;
  /** simulation mode (#51): `today` is the simulated day; null when off */
  sim?: ShellSim | null;
  paletteOpen: boolean;
  setPaletteOpen: (open: boolean) => void;
};

const ShellContext = createContext<ShellState | null>(null);

/**
 * as_of is read from the URL here (client side) because layouts do not re-render on
 * navigation: anything in the shell that depends on as_of must live below this provider.
 */
export function ShellProvider({
  today,
  dataStart,
  dataEnd,
  synthetic,
  realData = false,
  sim = null,
  children,
}: Omit<ShellState, "paletteOpen" | "setPaletteOpen" | "asOf"> & { children: React.ReactNode }) {
  const params = useSearchParams();
  const asOf = resolveAsOf(params.get(AS_OF_PARAM), today);
  const [paletteOpen, setOpen] = useState(false);
  const setPaletteOpen = useCallback((open: boolean) => setOpen(open), []);
  const value = useMemo(
    () => ({ asOf, today, dataStart, dataEnd, synthetic, realData, sim, paletteOpen, setPaletteOpen }),
    [asOf, today, dataStart, dataEnd, synthetic, realData, sim, paletteOpen, setPaletteOpen],
  );
  return <ShellContext value={value}>{children}</ShellContext>;
}

export function useShell(): ShellState {
  const value = useContext(ShellContext);
  if (!value) throw new Error("useShell must be used inside ShellProvider");
  return value;
}
