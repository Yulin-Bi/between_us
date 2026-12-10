#!/bin/bash
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username supabase_admin --dbname postgres <<-EOSQL
  ALTER USER authenticator WITH PASSWORD '${POSTGRES_PASSWORD}';
  ALTER USER supabase_auth_admin WITH PASSWORD '${POSTGRES_PASSWORD}';
  ALTER USER supabase_admin WITH PASSWORD '${POSTGRES_PASSWORD}';
  ALTER USER postgres WITH PASSWORD '${POSTGRES_PASSWORD}';
  CREATE SCHEMA IF NOT EXISTS _realtime;
  ALTER SCHEMA _realtime OWNER TO supabase_admin;
  CREATE SCHEMA IF NOT EXISTS extensions;
  CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions;
EOSQL
