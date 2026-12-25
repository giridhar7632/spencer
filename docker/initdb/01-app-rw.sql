-- Local development only. Runs once when the postgres volume is first created.
-- The API connects as app_rw (DML only, subject to row-level security); migrations run as the
-- owner. In Supabase, set the password yourself: ALTER ROLE app_rw LOGIN PASSWORD '...';
CREATE ROLE app_rw LOGIN PASSWORD 'app_rw';
