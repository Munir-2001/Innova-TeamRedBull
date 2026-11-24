-- confirmations v1: order-confirmation readings and their checks against the PO, insert-only.
-- A reading is the PDF reader's output for one email (steps/confirmations/read.py), stored once
-- per (email, model, prompt). A check is one document of a reading compared with its PO
-- (confirmation_bridge.check_reading) under one version of the rules: first write wins.
CREATE TABLE IF NOT EXISTS confirmation_readings (
  email_id TEXT NOT NULL, model TEXT NOT NULL, prompt_version TEXT NOT NULL,
  sent_date DATE NOT NULL, status TEXT NOT NULL, n_documents INTEGER NOT NULL,
  reading_json TEXT NOT NULL, source TEXT NOT NULL, synthetic BOOLEAN NOT NULL,
  inserted_at TIMESTAMP DEFAULT current_timestamp,
  PRIMARY KEY (email_id, model, prompt_version));
CREATE TABLE IF NOT EXISTS confirmation_checks (
  email_id TEXT NOT NULL, model TEXT NOT NULL, prompt_version TEXT NOT NULL,
  doc_index INTEGER NOT NULL, check_version TEXT NOT NULL, sent_date DATE NOT NULL,
  status TEXT NOT NULL, reason TEXT, po_a TEXT, po_s TEXT, po_n TEXT, po_number TEXT,
  supplier TEXT, verdict TEXT, severity TEXT, fields TEXT, n_mismatches INTEGER,
  n_ok INTEGER, n_unknown INTEGER, result_json TEXT, notes TEXT, run_id TEXT NOT NULL,
  package_export_date DATE, synthetic BOOLEAN NOT NULL,
  checked_at TIMESTAMP DEFAULT current_timestamp,
  PRIMARY KEY (email_id, model, prompt_version, doc_index, check_version));
