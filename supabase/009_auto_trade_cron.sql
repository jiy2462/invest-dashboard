-- 자동매매 예약 실행: 평일 정해진 시각에 Edge Function `auto-trade`를 부른다 (pg_cron + pg_net).
-- 먼저 Vault에 비밀 두 개를 넣는다(SQL 편집기에서, 값은 저장소에 올리지 않는다):
--   select vault.create_secret('https://<프로젝트 ref>.supabase.co', 'project_url');
--   select vault.create_secret('<AUTO_TRADE_TOKEN과 같은 값>', 'auto_trade_token');
-- cron 시각은 UTC다: 한국 시각 = UTC + 9시간.

create extension if not exists pg_cron;
create extension if not exists pg_net;

create or replace function public.call_auto_trade(job text) returns bigint
language sql security definer set search_path = public as $$
  select net.http_post(
    url := (select decrypted_secret from vault.decrypted_secrets where name = 'project_url')
           || '/functions/v1/auto-trade?job=' || job,
    headers := jsonb_build_object(
      'Content-Type', 'application/json',
      'x-cron-token', (select decrypted_secret from vault.decrypted_secrets where name = 'auto_trade_token')),
    body := '{}'::jsonb,
    timeout_milliseconds := 120000
  );
$$;
revoke all on function public.call_auto_trade(text) from public, anon, authenticated;

select cron.schedule('auto-trade-open',        '40 23 * * 0-4', $$select public.call_auto_trade('open')$$);        -- 월~금 08:40
select cron.schedule('auto-trade-check-open',  '1 0 * * 1-5',   $$select public.call_auto_trade('check_open')$$);  -- 월~금 09:01
select cron.schedule('auto-trade-close',       '21 6 * * 1-5',  $$select public.call_auto_trade('close')$$);       -- 월~금 15:21
select cron.schedule('auto-trade-check-close', '35 6 * * 1-5',  $$select public.call_auto_trade('check_close')$$); -- 월~금 15:35
