-- WhatsApp templates without the opt-out line (owner's decision, 2026-12-18):
-- the STOP line is dropped from every WhatsApp message, in English and
-- Arabic. The opt-out rule in CLAUDE.md §11 now applies to email only.
-- Only the exact seeded lines are removed; other wording is kept.
update public.whatsapp_templates
set body = replace(
      replace(body, E'\n(Reply STOP and I won''t message you again.)', ''),
      E'\n(إذا لم ترغبوا في رسائل أخرى، أرسلوا «توقف».)', '')
where body like '%(Reply STOP and I won''t message you again.)%'
   or body like '%(إذا لم ترغبوا في رسائل أخرى، أرسلوا «توقف».)%';
