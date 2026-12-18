"use client";

import { useState, useTransition } from "react";

import { NativeSelect } from "@/components/native-select";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import {
  ANY_CATEGORY,
  fillTemplate,
  hasOptOut,
  type Language,
  LANGUAGE_LABELS,
  LANGUAGES,
  type Template,
  TEMPLATE_KINDS,
  TEMPLATE_LIMIT,
  type TemplateKind,
} from "@/lib/whatsapp";

import { saveTemplates, type TemplateBodies, type TemplateResult } from "./actions";

const KIND_LABELS: Record<TemplateKind, string> = { first: "First message", follow_up: "Follow-up" };
const SAMPLE = { en: "Smile Dental", ar: "عيادة الابتسامة" } as const;

function bodiesFor(templates: Template[], category: string): TemplateBodies {
  const bodies: TemplateBodies = {};
  for (const t of templates) if (t.category === category) bodies[`${t.kind}:${t.language}`] = t.body;
  return bodies;
}

export function TemplatesForm({ templates, categories }: { templates: Template[]; categories: string[] }) {
  const [category, setCategory] = useState(ANY_CATEGORY);
  const [bodies, setBodies] = useState<TemplateBodies>(() => bodiesFor(templates, ANY_CATEGORY));
  const [result, setResult] = useState<TemplateResult | null>(null);
  const [pending, startTransition] = useTransition();
  const saved = bodiesFor(templates, category);
  const changed = TEMPLATE_KINDS.some((k) =>
    LANGUAGES.some((l) => (bodies[`${k}:${l}`] ?? "").trim() !== (saved[`${k}:${l}`] ?? "").trim()),
  );
  const fallback = (kind: TemplateKind, language: Language) =>
    templates.find((t) => t.kind === kind && t.category === ANY_CATEGORY && t.language === language)?.body;

  return (
    <div className="space-y-4">
      <label className="flex items-center gap-2 text-sm">
        <span className="text-muted-foreground">Business type</span>
        <NativeSelect
          value={category}
          onChange={(e) => {
            setCategory(e.target.value);
            setBodies(bodiesFor(templates, e.target.value));
            setResult(null);
          }}
        >
          <option value={ANY_CATEGORY}>Any type (default)</option>
          {categories.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </NativeSelect>
      </label>

      {TEMPLATE_KINDS.map((kind) => (
        <section key={kind} className="space-y-3 rounded-lg border p-3">
          <h2 className="font-medium">{KIND_LABELS[kind]}</h2>
          <div className="grid gap-4 md:grid-cols-2">
            {LANGUAGES.map((language) => {
              const key = `${kind}:${language}` as const;
              const body = bodies[key] ?? "";
              const shown = body.trim() || (category === ANY_CATEGORY ? "" : (fallback(kind, language) ?? ""));
              return (
                <div key={language} className="space-y-2 text-sm">
                  <p className="text-muted-foreground">{LANGUAGE_LABELS[language]}</p>
                  <Textarea
                    aria-label={`${KIND_LABELS[kind]}, ${LANGUAGE_LABELS[language]}`}
                    dir={language === "ar" ? "rtl" : "ltr"}
                    rows={7}
                    maxLength={TEMPLATE_LIMIT}
                    value={body}
                    placeholder={category === ANY_CATEGORY ? "" : "Empty: uses the message for any type"}
                    onChange={(e) => setBodies({ ...bodies, [key]: e.target.value })}
                  />
                  {shown && !hasOptOut(shown) && (
                    <p className="text-destructive">
                      Add an opt-out line (&ldquo;Reply STOP…&rdquo; / &ldquo;أرسلوا «توقف»&rdquo;).
                    </p>
                  )}
                  {shown && (
                    <div className="rounded-md bg-muted p-2 whitespace-pre-wrap" dir={language === "ar" ? "rtl" : "ltr"}>
                      <p className="mb-1 text-xs text-muted-foreground" dir="ltr">
                        Preview{body.trim() ? "" : " (message for any type)"}
                      </p>
                      {fillTemplate(
                        shown,
                        { name: SAMPLE[language], city: "Riyadh", type: category === ANY_CATEGORY ? "dentist" : category },
                        language,
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      ))}

      <div className="flex items-center gap-2 text-sm">
        <Button
          disabled={pending || !changed}
          onClick={() =>
            startTransition(async () => {
              setResult(null);
              setResult(await saveTemplates(category, bodies));
            })
          }
        >
          Save {category === ANY_CATEGORY ? "default messages" : `messages for ${category}`}
        </Button>
        {result && (
          <span role="status" className={result.ok ? "text-muted-foreground" : "text-destructive"}>
            {result.ok ? "Saved." : result.error}
          </span>
        )}
      </div>
    </div>
  );
}
