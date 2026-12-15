-- 자동매매(예약 주문): '자동매매' 탭에서 날짜·계좌·종목·매수/매도·수량을 예약하면
-- Edge Function `auto-trade`가 그날 시가(08:30~09:00) 또는 종가(15:20~15:30) 단일가에 주문하고,
-- 장이 끝나면 체결을 확인해 남은 수량을 취소한다. 설정은 app_settings key 'auto_trade'.

create table if not exists auto_orders (
  id bigint generated always as identity primary key,
  created_at timestamptz not null default now(),
  trade_date date not null,                                   -- 주문할 날(한국 날짜)
  account text not null check (account in ('kis_isa', 'kis_pension', 'nh_gold')),
  symbol text not null,                                       -- 6자리 종목코드 / 금 M04020000
  name text,
  side text not null check (side in ('buy', 'sell')),
  qty numeric not null check (qty > 0),                       -- 주 / g
  session text not null default 'close' check (session in ('open', 'close')),
  status text not null default 'pending' check (status in (
    'pending',    -- 대기
    'ordered',    -- 주문 접수(체결 확인 전)
    'filled',     -- 전량 체결
    'partial',    -- 일부 체결, 나머지 취소
    'unfilled',   -- 미체결, 취소(장 마감으로 소멸)
    'failed',     -- 실패(사유는 message)
    'canceled',   -- 사용자가 예약 취소
    'skipped',    -- 자동매매가 꺼져 있어 건너뜀
    'simulated',  -- 모의 실행(주문은 보내지 않고 가격만 계산)
    'test'        -- 장중 시험 주문(바로 취소)
  )),
  ref_price numeric,                                          -- 기준가(예상체결가 또는 현재가)
  order_price numeric,                                        -- 낸 지정가
  order_no text,                                              -- 증권사 주문번호
  org_no text,                                                -- 한투 KRX 전송 주문조직번호(취소에 필요)
  filled_qty numeric,
  avg_price numeric,
  message text,
  log jsonb not null default '[]'::jsonb,
  ordered_at timestamptz,
  finished_at timestamptz,
  memo text
);
create index if not exists auto_orders_day on auto_orders (trade_date, session, status);

-- 증권사 접근 토큰 캐시 (NH는 발급할 때마다 카톡 보안 알림이 와서 24시간 재사용)
create table if not exists broker_tokens (
  name text primary key,
  token text not null,
  expires_at timestamptz not null,
  updated_at timestamptz not null default now()
);

alter table auto_orders enable row level security;
alter table broker_tokens enable row level security;
