-- Intended for psql as a catalog reader. Emits metadata and counters only.
-- A missing match in a function body cannot rule out dynamic SQL.
\set ON_ERROR_STOP on
\pset tuples_only on
\pset format unaligned
BEGIN READ ONLY;
SET LOCAL statement_timeout='12s';
SET LOCAL lock_timeout='800ms';
SET LOCAL search_path=pg_catalog;
WITH tbl AS MATERIALIZED (
 SELECT c.oid, ns.nspname AS ns, c.relname AS name, c.relrowsecurity AS rls,
        c.relkind AS kind, c.relowner AS owner_id,
        pg_total_relation_size(c.oid) AS bytes, pg_indexes_size(c.oid) AS index_bytes,
        s.n_live_tup AS approx_rows, s.n_dead_tup AS approx_dead,
        s.n_tup_ins AS inserted, s.n_tup_upd AS updated, s.n_tup_del AS deleted,
        s.seq_scan, s.idx_scan, s.last_analyze, s.last_autoanalyze
 FROM pg_class c JOIN pg_namespace ns ON ns.oid=c.relnamespace
 LEFT JOIN pg_stat_user_tables s ON s.relid=c.oid
 WHERE ns.nspname IN ('public','private') AND c.relkind IN ('r','p')
), funcs AS MATERIALIZED (
 SELECT p.oid, n.nspname||'.'||p.proname AS method, lower(p.prosrc) AS body
 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
 WHERE n.nspname IN ('public','private') AND p.prokind IN ('f','p')
), refs AS (
 SELECT t.oid AS table_id, f.method AS ref
 FROM tbl t JOIN funcs f ON strpos(f.body,t.name)>0
 WHERE f.body ~ ('\m'||t.name||'\M')
), items AS (
 SELECT t.ns,t.name,t.kind,t.rls,t.bytes,t.index_bytes,t.approx_rows,t.approx_dead,
        t.inserted,t.updated,t.deleted,t.seq_scan,t.idx_scan,t.last_analyze,t.last_autoanalyze,
        ARRAY(SELECT DISTINCT ref FROM refs WHERE table_id=t.oid ORDER BY 1) AS function_refs,
        ARRAY(SELECT DISTINCT p.oid::regprocedure::text FROM pg_depend d JOIN pg_proc p ON p.oid=d.objid
              WHERE d.classid='pg_proc'::regclass AND d.refclassid='pg_class'::regclass
              AND d.refobjid=t.oid ORDER BY 1) AS bound_functions,
        ARRAY(SELECT DISTINCT x.conrelid::regclass::text FROM pg_constraint x
              WHERE x.confrelid=t.oid AND x.contype='f' ORDER BY 1) AS inbound_fk,
        ARRAY(SELECT DISTINCT x.confrelid::regclass::text FROM pg_constraint x
              WHERE x.conrelid=t.oid AND x.contype='f' ORDER BY 1) AS outbound_fk,
        ARRAY(SELECT DISTINCT r.ev_class::regclass::text FROM pg_depend d
              JOIN pg_rewrite r ON d.classid='pg_rewrite'::regclass AND r.oid=d.objid
              WHERE d.refclassid='pg_class'::regclass AND d.refobjid=t.oid AND r.ev_class<>t.oid
              ORDER BY 1) AS views,
        ARRAY(SELECT DISTINCT p.polrelid::regclass::text FROM pg_depend d
              JOIN pg_policy p ON d.classid='pg_policy'::regclass AND p.oid=d.objid
              WHERE d.refclassid='pg_class'::regclass AND d.refobjid=t.oid AND p.polrelid<>t.oid
              ORDER BY 1) AS external_policies,
        ARRAY(SELECT tr.tgname::text FROM pg_trigger tr
              WHERE tr.tgrelid=t.oid AND NOT tr.tgisinternal ORDER BY 1) AS triggers,
        ARRAY(SELECT pubname::text FROM pg_publication_tables
              WHERE schemaname=t.ns AND tablename=t.name ORDER BY 1) AS publications,
        ARRAY(SELECT r.rolname::text FROM pg_roles r
              WHERE r.rolname IN ('anon','authenticated','service_role') AND
              has_table_privilege(r.oid,t.oid,'SELECT,INSERT,UPDATE,DELETE') ORDER BY 1) AS access_roles
 FROM tbl t
)
SELECT jsonb_build_object(
  'collected_at',transaction_timestamp(),
  'stats_reset',(SELECT stats_reset FROM pg_stat_database WHERE datname=current_database()),
  'tables',jsonb_agg(to_jsonb(i) ORDER BY i.ns,i.name))
FROM items i;
ROLLBACK;
