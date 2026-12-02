-- Section Lecture : Romans & essais lus (stockés dans Supabase, pas de compte externe)
-- { "<id livre>": ["read"|"reading"|"hidden", page_actuelle] }
alter table public.popcorn_user_state
  add column if not exists novels jsonb not null default '{}'::jsonb;
