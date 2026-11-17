-- mail v1: the mail we received, insert-only, first copy wins. No address, no To/Cc.
CREATE TABLE IF NOT EXISTS messages (
  email_id TEXT PRIMARY KEY, seq BIGINT NOT NULL, message_id TEXT NOT NULL,
  thread_id TEXT NOT NULL, in_reply_to TEXT, sender_key TEXT, sender_domain TEXT,
  sent_at TIMESTAMP, sent_date DATE, first_seen_run TEXT,
  inserted_at TIMESTAMP DEFAULT current_timestamp);
CREATE INDEX IF NOT EXISTS messages_message_id ON messages (message_id);
CREATE TABLE IF NOT EXISTS message_ids (
  email_id TEXT NOT NULL, source TEXT NOT NULL, source_id TEXT NOT NULL,
  PRIMARY KEY (source, source_id));
CREATE TABLE IF NOT EXISTS message_text (
  email_id TEXT PRIMARY KEY, subject TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS attachment_text (
  email_id TEXT NOT NULL, n INTEGER NOT NULL, origin TEXT NOT NULL, status TEXT NOT NULL,
  text TEXT, PRIMARY KEY (email_id, n));
