-- catalog v1: one row per finished run, its steps and its input files (insert-only).
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, kind TEXT NOT NULL, as_of DATE, data_through DATE,
  git_commit TEXT, dirty BOOLEAN, config_hash TEXT, status TEXT NOT NULL,
  started_at TIMESTAMP, finished_at TIMESTAMP, recorded_at TIMESTAMP DEFAULT current_timestamp);
CREATE TABLE IF NOT EXISTS run_steps (
  run_id TEXT NOT NULL, step TEXT NOT NULL, status TEXT NOT NULL, counts_json TEXT,
  seconds DOUBLE, recorded_at TIMESTAMP DEFAULT current_timestamp,
  PRIMARY KEY (run_id, step));
CREATE TABLE IF NOT EXISTS run_inputs (
  run_id TEXT NOT NULL, path TEXT NOT NULL, bytes BIGINT NOT NULL, sha256 TEXT NOT NULL,
  class TEXT, recorded_at TIMESTAMP DEFAULT current_timestamp,
  PRIMARY KEY (run_id, path));
CREATE OR REPLACE VIEW runs_ok AS SELECT * FROM runs WHERE status = 'ok';
