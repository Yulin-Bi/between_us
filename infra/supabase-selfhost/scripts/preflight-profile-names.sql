-- Optional preflight before upgrading an older self-hosted database to 081.
-- Reports counts only. Do not truncate or automatically rename existing profiles.
begin read only;
set local statement_timeout = '8s';
select count(*) as conflicting_name_groups, coalesce(sum(n),0) as affected_profiles
from (
  select count(*) as n from public.profiles
  where btrim(display_name) not in ('', '已注销用户', '知间朋友')
  group by lower(btrim(display_name)) having count(*) > 1
) d;
select count(*) as legacy_overlength from public.profiles
where char_length(btrim(display_name)) > 9;
rollback;
