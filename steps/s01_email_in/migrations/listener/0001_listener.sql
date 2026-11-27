-- listener v1: what the mail listener did per arriving message. Insert-only; no address, no text.
CREATE TABLE IF NOT EXISTS arrivals (
  arrival_key TEXT PRIMARY KEY, email_id TEXT NOT NULL, source TEXT NOT NULL, ref_hash TEXT,
  received_at TIMESTAMP NOT NULL, sent_at TIMESTAMP, sent_date DATE, thread_id TEXT,
  sender_key TEXT, triage_kind TEXT NOT NULL, triage_rule TEXT NOT NULL, kind TEXT NOT NULL,
  paths TEXT, n_events INTEGER, n_documents INTEGER, counts_json TEXT, run_id TEXT);
CREATE INDEX IF NOT EXISTS arrivals_email ON arrivals (email_id);
CREATE TABLE IF NOT EXISTS attempts (
  arrival_key TEXT NOT NULL, attempt INTEGER NOT NULL, tried_at TIMESTAMP NOT NULL,
  status TEXT NOT NULL, error TEXT, seconds DOUBLE, PRIMARY KEY (arrival_key, attempt));
CREATE TABLE IF NOT EXISTS dead_letters (
  arrival_key TEXT NOT NULL, dead_at TIMESTAMP NOT NULL, attempts INTEGER NOT NULL,
  last_error TEXT, raw_sha256 TEXT NOT NULL, raw_file TEXT, PRIMARY KEY (arrival_key, dead_at));
CREATE TABLE IF NOT EXISTS events (
  event_no BIGINT PRIMARY KEY, arrival_key TEXT NOT NULL, email_id TEXT NOT NULL,
  event_key TEXT NOT NULL, row_json TEXT NOT NULL, inserted_at TIMESTAMP NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS events_key ON events (event_key);
CREATE TABLE IF NOT EXISTS agent_runs (
  arrival_key TEXT NOT NULL, run_at TIMESTAMP NOT NULL, agent TEXT NOT NULL, entity_id TEXT,
  details_json TEXT);
