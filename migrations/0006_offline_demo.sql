-- WP-08: offline demo mode. When the chat model is unreachable, the API can
-- serve one of the ten cached answers in py/bloo/rag/offline.py. Every offline
-- answer is labelled in the UI, so nobody mistakes it for a live model reply.
insert into app_settings (key, value)
values ('offline_demo', 'false')
on conflict (key) do nothing;
