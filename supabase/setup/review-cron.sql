-- Hosted-only setup; the portable application migrations remain testable in PostgreSQL/PGlite.
create extension if not exists pg_cron with schema pg_catalog;
create extension if not exists pg_net with schema extensions;
create extension if not exists supabase_vault with schema vault;
create or replace function private.dispatch_reviews() returns bigint language plpgsql security definer set search_path='' as $$
declare endpoint text; credential text; request_id bigint;
begin
 select decrypted_secret into endpoint from vault.decrypted_secrets where name='review_worker_url';
 select decrypted_secret into credential from vault.decrypted_secrets where name='review_worker_secret';
 if endpoint is null or credential is null then raise exception 'SCHEDULER_NOT_CONFIGURED'; end if;
 select net.http_post(url:=endpoint,headers:=jsonb_build_object('Content-Type','application/json','x-review-secret',credential),body:='{}'::jsonb,timeout_milliseconds:=120000) into request_id;
 return request_id;
end $$;
revoke all on function private.dispatch_reviews() from public,anon,authenticated,service_role;
revoke all on table net.http_request_queue from public,anon,authenticated;
select cron.schedule('zhijian-private-reviews','* * * * *','select private.dispatch_reviews();');
update public.review_runtime set ready=true where id=true;
