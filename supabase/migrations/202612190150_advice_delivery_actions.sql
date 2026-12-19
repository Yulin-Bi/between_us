-- The evolved publisher accepts four deliverable actions. 'none' only
-- acknowledges the job and must never create a delivery history row.
begin;
set local lock_timeout = '3s';

alter table private.advice_deliveries
  drop constraint advice_deliveries_action_check,
  add constraint advice_deliveries_action_check
    check (action in ('offer_company', 'give_space', 'light_activity', 'gentle_check_in'));

commit;
