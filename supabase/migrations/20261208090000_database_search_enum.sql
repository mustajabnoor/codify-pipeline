-- Phase 4.3: database search (Apollo and Prospeo company searches) becomes the
-- eighth lead source. On its own migration: a new enum value can't be used in
-- the transaction that adds it (the next migration inserts rows with it).
alter type public.lead_source add value if not exists 'database_search';
