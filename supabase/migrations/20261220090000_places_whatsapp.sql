-- WhatsApp messages to Google Maps businesses (Local businesses page).
--
-- These businesses have a phone number on Google Maps but no website and no
-- email. WhatsApp's Business Messaging Policy only allows businesses to
-- message people who opted in, so nothing is sent from code: the dashboard
-- opens WhatsApp (https://wa.me/<number>?text=...) with a message already
-- typed from a template, and a team member presses Send.
--
-- Google's terms still apply: the business name and number come from Google
-- at page view and are only used to build that link. Stored here: our
-- template text, and per place when it was messaged / followed up and by whom.

alter table public.places drop constraint places_status_check;
alter table public.places add constraint places_status_check
  check (status in ('new', 'messaged', 'called', 'interested', 'not_interested', 'no_whatsapp', 'dismissed'));

alter table public.places
  add column messaged_at    timestamptz,
  add column messaged_by    text,
  add column followed_up_at timestamptz;

create index places_messaged_idx on public.places (messaged_at) where messaged_at is not null;

grant update (messaged_at, messaged_by, followed_up_at) on public.places to authenticated;

-- Message templates: one per kind (first message / follow-up), business type
-- (a search category, or '*' for any type) and language. Placeholders:
-- {name} (the business's name on Google, filled in at page view), {city},
-- {type} (our search labels).
create table public.whatsapp_templates (
  kind       text not null check (kind in ('first', 'follow_up')),
  category   text not null check (length(category) between 1 and 100),
  language   text not null check (language in ('en', 'ar')),
  body       text not null check (length(body) between 1 and 1000),
  updated_by text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (kind, category, language)
);

create trigger set_updated_at before update on public.whatsapp_templates
  for each row execute function public.set_updated_at();

alter table public.whatsapp_templates enable row level security;
create policy team_all on public.whatsapp_templates
  for all to authenticated
  using ((select public.is_team_member()))
  with check ((select public.is_team_member()));
revoke all on public.whatsapp_templates from anon, authenticated;
grant select, insert, update, delete on public.whatsapp_templates to authenticated;
grant all on public.whatsapp_templates to service_role;

-- Drafts to edit on the dashboard (Local businesses → Message templates).
-- Each ends with the sender and an opt-out line. Existing templates are kept.
insert into public.whatsapp_templates (kind, category, language, body)
select t.kind, t.category, t.language,
       t.message || case t.language
         when 'en' then E'\n\nMustajab, Codify Labs\n(Reply STOP and I won''t message you again.)'
         else E'\n\nمستجاب، Codify Labs\n(إذا لم ترغبوا في رسائل أخرى، أرسلوا «توقف».)'
       end
from (values
  ('first', '*', 'en', $t$Hi {name}, I came across your business on Google Maps in {city} and noticed it doesn't have a website yet. I build simple, fast websites for local businesses that help customers find you and get in touch. Would you like me to send a quick example?$t$),
  ('first', '*', 'ar', $t$مرحباً {name}، وجدت نشاطكم التجاري على خرائط Google في {city} ولاحظت أنه لا يوجد لكم موقع إلكتروني بعد. نصمم مواقع سريعة وبسيطة للأنشطة المحلية تساعد العملاء على إيجادكم والتواصل معكم. هل ترغبون أن أرسل لكم مثالاً سريعاً؟$t$),
  ('follow_up', '*', 'en', $t$Hi {name}, just following up on my message from a few days ago about a website for your business. Happy to send a quick example if it's useful, no obligation.$t$),
  ('follow_up', '*', 'ar', $t$مرحباً {name}، أتابع رسالتي قبل أيام بخصوص موقع إلكتروني لنشاطكم. يسعدني إرسال مثال سريع إن كان ذلك مفيداً، دون أي التزام.$t$),

  ('first', 'dentist', 'en', $t$Hi {name}, I came across your clinic on Google Maps in {city} and noticed it doesn't have a website yet. Most patients look a clinic up online before they book. I build simple, fast websites for dental clinics with your services, reviews and a booking button. Would you like me to send a quick example?$t$),
  ('first', 'dentist', 'ar', $t$مرحباً {name}، وجدت عيادتكم على خرائط Google في {city} ولاحظت أنه لا يوجد لها موقع إلكتروني بعد. معظم المرضى يبحثون عن العيادة على الإنترنت قبل الحجز. نصمم مواقع سريعة وبسيطة لعيادات الأسنان تعرض خدماتكم وتقييماتكم مع زر للحجز. هل ترغبون أن أرسل لكم مثالاً سريعاً؟$t$),

  ('first', 'law firm', 'en', $t$Hi {name}, I came across your firm on Google Maps in {city} and noticed it doesn't have a website yet. Clients usually check a lawyer online before they call. I build clean, professional websites for law firms that show your practice areas and make it easy to get in touch. Would you like to see a quick example?$t$),
  ('first', 'law firm', 'ar', $t$مرحباً {name}، وجدت مكتبكم على خرائط Google في {city} ولاحظت أنه لا يوجد له موقع إلكتروني بعد. العملاء عادةً يبحثون عن المحامي على الإنترنت قبل التواصل. نصمم مواقع احترافية لمكاتب المحاماة تعرض مجالات عملكم وتسهّل تواصل العملاء معكم. هل ترغبون في رؤية مثال سريع؟$t$),

  ('first', 'real estate agency', 'en', $t$Hi {name}, I came across your agency on Google Maps in {city} and noticed it doesn't have a website yet. People looking for a property expect to browse listings online. I build fast websites for agencies with your listings, an enquiry form and a WhatsApp button. Would you like to see a quick example?$t$),
  ('first', 'real estate agency', 'ar', $t$مرحباً {name}، وجدت مكتبكم العقاري على خرائط Google في {city} ولاحظت أنه لا يوجد له موقع إلكتروني بعد. الباحثون عن عقار يتوقعون تصفح العروض على الإنترنت. نصمم مواقع سريعة للمكاتب العقارية تعرض عقاراتكم مع نموذج تواصل وزر واتساب. هل ترغبون في رؤية مثال سريع؟$t$),

  ('first', 'restaurant', 'en', $t$Hi {name}, I came across your restaurant on Google Maps in {city} and noticed it doesn't have a website yet. A simple site with your menu, photos, location and a WhatsApp order button helps people choose you. Would you like to see a quick example?$t$),
  ('first', 'restaurant', 'ar', $t$مرحباً {name}، وجدت مطعمكم على خرائط Google في {city} ولاحظت أنه لا يوجد له موقع إلكتروني بعد. موقع بسيط يعرض قائمة الطعام والصور والموقع مع زر للطلب عبر واتساب يساعد الزبائن على اختياركم. هل ترغبون في رؤية مثال سريع؟$t$),

  ('first', 'gym', 'en', $t$Hi {name}, I came across your gym on Google Maps in {city} and noticed it doesn't have a website yet. A site with your classes, timings and membership prices makes it easy for new members to join. Would you like to see a quick example?$t$),
  ('first', 'gym', 'ar', $t$مرحباً {name}، وجدت ناديكم الرياضي على خرائط Google في {city} ولاحظت أنه لا يوجد له موقع إلكتروني بعد. موقع يعرض الحصص والمواعيد وأسعار الاشتراك يسهّل على الأعضاء الجدد الانضمام. هل ترغبون في رؤية مثال سريع؟$t$),

  ('first', 'beauty salon', 'en', $t$Hi {name}, I came across your salon on Google Maps in {city} and noticed it doesn't have a website yet. A site with your services, prices, photos and online booking helps new clients find and book you. Would you like to see a quick example?$t$),
  ('first', 'beauty salon', 'ar', $t$مرحباً {name}، وجدت صالونكم على خرائط Google في {city} ولاحظت أنه لا يوجد له موقع إلكتروني بعد. موقع يعرض خدماتكم وأسعاركم وصوركم مع إمكانية الحجز يساعد العملاء الجدد على الوصول إليكم. هل ترغبون في رؤية مثال سريع؟$t$),

  ('first', 'plumber', 'en', $t$Hi {name}, I came across your business on Google Maps in {city} and noticed it doesn't have a website yet. When something breaks, people search online and call whoever they find first. A simple site with your services, areas and a call button helps them find you. Would you like to see a quick example?$t$),
  ('first', 'plumber', 'ar', $t$مرحباً {name}، وجدت خدماتكم على خرائط Google في {city} ولاحظت أنه لا يوجد لكم موقع إلكتروني بعد. عند حدوث عطل يبحث الناس على الإنترنت ويتصلون بأول من يجدونه. موقع بسيط يعرض خدماتكم ومناطق عملكم مع زر اتصال يساعدهم على الوصول إليكم. هل ترغبون في رؤية مثال سريع؟$t$),

  ('first', 'auto repair shop', 'en', $t$Hi {name}, I came across your garage on Google Maps in {city} and noticed it doesn't have a website yet. Drivers search online for a garage they can trust. A simple site with your services, reviews and a call or WhatsApp button helps them choose you. Would you like to see a quick example?$t$),
  ('first', 'auto repair shop', 'ar', $t$مرحباً {name}، وجدت ورشتكم على خرائط Google في {city} ولاحظت أنه لا يوجد لها موقع إلكتروني بعد. أصحاب السيارات يبحثون على الإنترنت عن ورشة يثقون بها. موقع بسيط يعرض خدماتكم وتقييماتكم مع زر اتصال وواتساب يساعدهم على اختياركم. هل ترغبون في رؤية مثال سريع؟$t$),

  ('first', 'accountant', 'en', $t$Hi {name}, I came across your practice on Google Maps in {city} and noticed it doesn't have a website yet. Businesses check an accountant online before they get in touch. A professional site with your services and a contact form builds that trust. Would you like to see a quick example?$t$),
  ('first', 'accountant', 'ar', $t$مرحباً {name}، وجدت مكتبكم على خرائط Google في {city} ولاحظت أنه لا يوجد له موقع إلكتروني بعد. الشركات تبحث عن المحاسب على الإنترنت قبل التواصل معه. موقع احترافي يعرض خدماتكم مع نموذج تواصل يبني هذه الثقة. هل ترغبون في رؤية مثال سريع؟$t$),

  ('first', 'cleaning service', 'en', $t$Hi {name}, I came across your company on Google Maps in {city} and noticed it doesn't have a website yet. A site with your services, areas and a quick quote form helps customers book you directly. Would you like to see a quick example?$t$),
  ('first', 'cleaning service', 'ar', $t$مرحباً {name}، وجدت شركتكم على خرائط Google في {city} ولاحظت أنه لا يوجد لها موقع إلكتروني بعد. موقع يعرض خدماتكم ومناطق عملكم مع نموذج سريع لطلب عرض سعر يساعد العملاء على الحجز مباشرة. هل ترغبون في رؤية مثال سريع؟$t$)
) as t (kind, category, language, message)
on conflict (kind, category, language) do nothing;
