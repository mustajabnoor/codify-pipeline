-- Do-not-contact screen (dashboard /do-not-contact): who added an entry.
-- The dashboard sets it to the team member's email; entries from the agent or
-- the SQL editor leave it null. RLS is unchanged (team members read and write
-- the table; anon gets nothing).

alter table public.do_not_contact add column added_by text;
