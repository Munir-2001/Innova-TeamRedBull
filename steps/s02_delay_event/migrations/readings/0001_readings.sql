-- readings v1: LLM readings keyed by (message, provider, model, prompt version), insert-only.
CREATE TABLE IF NOT EXISTS reading_runs (
  run_id TEXT NOT NULL, message_id TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
  prompt_version TEXT NOT NULL, attempt INTEGER NOT NULL, status TEXT NOT NULL, error TEXT,
  batch_id TEXT, sent_date DATE, thread_id TEXT, truncated BOOLEAN, pdf_truncated BOOLEAN,
  prompt_chars INTEGER, prompt_tokens INTEGER, ctx_full BOOLEAN, tokens_in INTEGER,
  tokens_out INTEGER, cost DOUBLE, event_type TEXT, sender_role TEXT, affects_delivery BOOLEAN,
  reason_category TEXT, reason_summary TEXT, order_numbers TEXT, supplier_refs TEXT,
  proposed_date DATE, confidence TEXT, n_lines INTEGER, dates_nulled INTEGER, raw_json TEXT,
  seconds DOUBLE, processed_at TIMESTAMP DEFAULT current_timestamp,
  PRIMARY KEY (message_id, provider, model, prompt_version, attempt));
CREATE TABLE IF NOT EXISTS reading_lines (
  run_id TEXT NOT NULL, message_id TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
  prompt_version TEXT NOT NULL, attempt INTEGER NOT NULL, line_no INTEGER NOT NULL,
  sent_date DATE, event_type TEXT, sender_role TEXT, reason_category TEXT,
  affects_delivery BOOLEAN, order_number_raw TEXT, order_number TEXT, order_n INTEGER,
  order_years TEXT, item TEXT, supplier_item_code TEXT, quantity DOUBLE, unit TEXT,
  qty_status TEXT, old_date DATE, new_date_model DATE, new_date DATE, date_status TEXT,
  new_date_weekend BOOLEAN, date_kind TEXT, qty_now DOUBLE, date_now DATE, qty_later DOUBLE,
  date_later DATE, split_status TEXT,
  PRIMARY KEY (message_id, provider, model, prompt_version, line_no));
CREATE TABLE IF NOT EXISTS import_batches (
  batch_id TEXT PRIMARY KEY, source_file TEXT NOT NULL, sha256 TEXT NOT NULL, source_run TEXT,
  n_rows INTEGER NOT NULL, imported_at TIMESTAMP DEFAULT current_timestamp);
CREATE OR REPLACE VIEW readings_latest AS
SELECT * FROM (
  SELECT *, row_number() OVER (
    PARTITION BY message_id, provider, model, prompt_version ORDER BY attempt DESC) AS pick
  FROM reading_runs WHERE status = 'ok')
WHERE pick = 1;
