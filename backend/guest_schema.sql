-- Temporary guest accounts for the hosted pipeline demo (backend/src/auth/guest.py) and the
-- 'tester' role they get (the demo's one role for users who may use all demo resources).
-- Guest accounts are temporary; 'tester' is the role, not the kind of account. Idempotent; applied at boot after rbac_schema.sql.
--
-- Needs the app's database user to own _fd.user_role. Fresh installs get that
-- from the ownership handover in scripts/bootstrap.sh; on a database set up
-- before that handover this file fails at boot with 'must be owner of type
-- _fd.user_role' and guest accounts stay unavailable. Nothing else is affected.
--
-- The whole file runs in one transaction: if the ALTER TYPE fails, the table is not created either.
--
-- ADD VALUE inside a transaction is allowed on PostgreSQL 12+; the new value
-- is not used in this file, so the same-transaction restriction does not apply.
-- An enum value cannot be removed again; it is harmless when unused. A 'guest' value added
-- by an earlier version of this file stays in the enum and is simply never assigned.
ALTER TYPE _fd.user_role ADD VALUE IF NOT EXISTS 'tester';

CREATE TABLE IF NOT EXISTS _fd.guest_accounts (
    user_id    uuid PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);

CREATE INDEX IF NOT EXISTS guest_accounts_expires_idx
    ON _fd.guest_accounts (expires_at);
