-- Temporary guest accounts for the hosted pipeline demo
-- (backend/src/auth/guest.py). Idempotent; applied at boot after rbac_schema.sql.
--
-- ADD VALUE inside a transaction is allowed on PostgreSQL 12+; the new value
-- is not used in this file, so the same-transaction restriction does not apply.
-- An enum value cannot be removed again; it is harmless when unused.
ALTER TYPE _fd.user_role ADD VALUE IF NOT EXISTS 'guest';

CREATE TABLE IF NOT EXISTS _fd.guest_accounts (
    user_id    uuid PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS guest_accounts_expires_idx
    ON _fd.guest_accounts (expires_at);
