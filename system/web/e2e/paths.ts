import path from "node:path";

/** The synthetic data folder of the e2e run (make seed-synthetic); E2E_DATA_DIR: another synthetic one. */
export const DATA_DIR = path.resolve(process.env.E2E_DATA_DIR ?? path.resolve(__dirname, "../../agent/var/synthetic"));

/**
 * The confirmations store of the e2e run: generated readings on DATA_DIR, checked by the real
 * nightly step (`innova-agent confirmations seed-synthetic`, in global-setup). Git-ignored.
 */
export const CONFIRMATIONS_STORE = path.resolve(__dirname, "../../agent/var/e2e/confirmations.duckdb");
