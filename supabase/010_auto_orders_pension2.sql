-- 자동매매: 한국투자증권 '연금저축 비과세' 계좌(kis_pension2) 추가.
-- Edge Function 시크릿 KIS_PENSION2_APPKEY / KIS_PENSION2_APPSECRET / KIS_PENSION2_ACCOUNT 를 쓴다.
alter table auto_orders drop constraint if exists auto_orders_account_check;
alter table auto_orders add constraint auto_orders_account_check
  check (account in ('kis_isa', 'kis_pension', 'kis_pension2', 'nh_gold'));
