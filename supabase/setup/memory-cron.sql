-- Hosted setup, after deploying memory-worker and configuring its dedicated secret.
-- Keep this heartbeat for facts, cleanup and bounded retries. Migration 060
-- gates inferred-memory inputs at the daily 08:00 Asia/Shanghai cutoff.
create extension if not exists pg_cron with schema pg_catalog;
create extension if not exists pg_net with schema extensions;
create extension if not exists supabase_vault with schema vault;
create or replace function private.dispatch_memory() returns bigint language plpgsql security definer set search_path='' as $$
declare endpoint text;credential text;request_id bigint;
begin
 select decrypted_secret into endpoint from vault.decrypted_secrets where name='memory_worker_url';
 select decrypted_secret into credential from vault.decrypted_secrets where name='memory_worker_secret';
 if endpoint is null or credential is null then raise exception 'SCHEDULER_NOT_CONFIGURED';end if;
 select net.http_post(url:=endpoint,headers:=jsonb_build_object('Content-Type','application/json','x-memory-secret',credential),body:='{}'::jsonb,timeout_milliseconds:=120000) into request_id;
 return request_id;
end $$;
revoke all on function private.dispatch_memory() from public,anon,authenticated,service_role;
select cron.schedule('zhijian-memory-extraction','*/5 * * * *','select private.dispatch_memory();');
