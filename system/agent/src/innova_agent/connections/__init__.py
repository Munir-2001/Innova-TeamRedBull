"""Outside connections an admin sets up in Settings (docs/reference/connections.md): the ERP
database (read-only, only for the export job) and Gmail (OAuth, gmail.readonly, a mail source for
the listener). Secrets are encrypted with CONNECTIONS_KEY and are write-only through the API."""
