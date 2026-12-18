"use client";

import { ExternalLink, MessageCircle, Phone } from "lucide-react";
import { useState, useTransition } from "react";

import { NativeSelect } from "@/components/native-select";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";

import {
  type Language,
  LANGUAGE_LABELS,
  LANGUAGES,
  NO_MESSAGE_STATUSES,
  PLACE_STATUS_LABELS,
  PLACE_STATUSES,
  type PlaceStatus as Status,
} from "@/lib/whatsapp";

import {
  markFollowedUp,
  markMessaged,
  type PlaceResult,
  savePlaceNotes,
  setPlaceStatus,
  undoMessaged,
} from "./actions";

/** wa.me links with the message typed in, per language; built per page view, never stored. */
export type WhatsAppLinks = {
  language: Language;
  links: Record<Language, { first: string | null; followUp: string | null }>;
};

/** Google's details for one place, fetched for this page view only. */
export type LiveDetails =
  | {
      ok: true;
      name: string | null;
      address: string | null;
      type: string | null;
      phone: string | null;
      mapsUrl: string | null;
      website: string | null;
      closed: boolean;
      tel: string | null;
    }
  | { ok: false; error: string };

export type PlaceRow = {
  placeId: string;
  country: string;
  city: string;
  category: string;
  status: Status;
  notes: string | null;
  firstSeen: string;
  messagedAt: string | null;
  messagedBy: string | null;
  followedUpAt: string | null;
  followUpDue: boolean;
  details: LiveDetails;
  whatsapp: WhatsAppLinks | null;
};

export function PlaceCard({ place }: { place: PlaceRow }) {
  const [status, setStatus] = useState<Status>(place.status);
  // Keep the menu in step when the status changes on the server (e.g. after "Message on WhatsApp").
  const [shownStatus, setShownStatus] = useState<Status>(place.status);
  if (place.status !== shownStatus) {
    setShownStatus(place.status);
    setStatus(place.status);
  }
  const [notes, setNotes] = useState(place.notes ?? "");
  const [result, setResult] = useState<PlaceResult | null>(null);
  const [pending, startTransition] = useTransition();
  const [language, setLanguage] = useState<Language>(place.whatsapp?.language ?? "en");
  const d = place.details;
  const other = LANGUAGES.find((l) => l !== language) ?? "en";
  const links = place.whatsapp?.links[language];
  const canMessage = !NO_MESSAGE_STATUSES.includes(place.status);
  const firstLink = canMessage && place.status !== "messaged" ? links?.first : null;
  const followUpLink = place.followUpDue ? links?.followUp : null;

  const save = (work: () => Promise<PlaceResult>) =>
    startTransition(async () => {
      setResult(null);
      setResult(await work());
    });

  return (
    <li className="space-y-3 rounded-lg border p-3 text-sm">
      {/* Google Maps content: shown live, never stored (Google Maps Platform Terms). */}
      <div className="space-y-1">
        {d.ok ? (
          <>
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <p className="text-base font-medium">{d.name ?? "Unnamed business"}</p>
              <span className="text-xs text-muted-foreground">Google Maps</span>
            </div>
            <p className="text-muted-foreground">{[d.type, d.address].filter(Boolean).join(" · ")}</p>
            {d.phone ? (
              <p className="flex flex-wrap items-center gap-3">
                <span>{d.phone}</span>
                {d.tel && (
                  <a className="inline-flex items-center gap-1 underline" href={d.tel}>
                    <Phone className="size-3.5" /> Call
                  </a>
                )}
              </p>
            ) : (
              <p className="text-muted-foreground">No phone number on Google Maps</p>
            )}
            {d.mapsUrl && (
              <a className="inline-flex items-center gap-1 underline" href={d.mapsUrl} target="_blank" rel="noreferrer">
                <ExternalLink className="size-3.5" /> Open in Google Maps
              </a>
            )}
            {d.website && (
              <p className="text-amber-700 dark:text-amber-400">Now lists a website on Google Maps: {d.website}</p>
            )}
            {d.closed && <p className="text-destructive">Google Maps no longer lists it as open.</p>}
          </>
        ) : (
          <p className="text-muted-foreground">Details unavailable: {d.error}</p>
        )}
      </div>

      {/* WhatsApp: opens with the message typed in; the team member presses Send. */}
      {place.whatsapp && (firstLink || followUpLink || place.messagedAt) && (
        <div className="flex flex-wrap items-center gap-2 border-t pt-2">
          {firstLink && (
            <Button size="sm" asChild>
              <a
                href={firstLink}
                target="_blank"
                rel="noreferrer"
                onClick={() => save(() => markMessaged(place.placeId))}
              >
                <MessageCircle className="size-3.5" /> Message on WhatsApp
              </a>
            </Button>
          )}
          {followUpLink && (
            <Button size="sm" asChild>
              <a
                href={followUpLink}
                target="_blank"
                rel="noreferrer"
                onClick={() => save(() => markFollowedUp(place.placeId))}
              >
                <MessageCircle className="size-3.5" /> Follow up on WhatsApp
              </a>
            </Button>
          )}
          {(firstLink || followUpLink) && place.whatsapp.links[other].first && (
            <button type="button" className="text-xs underline" onClick={() => setLanguage(other)}>
              {LANGUAGE_LABELS[other]}
            </button>
          )}
          {place.messagedAt && (
            <span className="text-xs text-muted-foreground">
              Messaged {place.messagedAt}
              {place.messagedBy ? ` by ${place.messagedBy}` : ""}
              {place.followedUpAt ? ` · followed up ${place.followedUpAt}` : place.followUpDue ? " · follow-up due" : ""}
              {place.status === "messaged" && (
                <>
                  {" · "}
                  <button
                    type="button"
                    className="underline"
                    disabled={pending}
                    onClick={() => save(() => undoMessaged(place.placeId, Boolean(place.followedUpAt)))}
                  >
                    Undo
                  </button>
                </>
              )}
            </span>
          )}
        </div>
      )}

      {/* Ours: the search it came from, status and notes. */}
      <div className="space-y-2 border-t pt-2">
        <p className="text-xs text-muted-foreground">
          Found searching “{place.category}” in {place.city}, {place.country} · {place.firstSeen}
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-2">
            <span className="text-muted-foreground">Status</span>
            <NativeSelect
              value={status}
              disabled={pending}
              onChange={(e) => {
                const next = e.target.value as Status;
                setStatus(next);
                save(() => setPlaceStatus(place.placeId, next));
              }}
            >
              {PLACE_STATUSES.map((value) => (
                <option key={value} value={value}>
                  {PLACE_STATUS_LABELS[value]}
                </option>
              ))}
            </NativeSelect>
          </label>
        </div>
        <Textarea
          aria-label="Notes"
          placeholder="Notes (yours: who you spoke to, owner's name, next step…)"
          value={notes}
          rows={2}
          onChange={(e) => setNotes(e.target.value)}
        />
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            disabled={pending || notes === (place.notes ?? "")}
            onClick={() => save(() => savePlaceNotes(place.placeId, notes))}
          >
            Save notes
          </Button>
          {result && (
            <span role="status" className={result.ok ? "text-muted-foreground" : "text-destructive"}>
              {result.ok ? "Saved." : result.error}
            </span>
          )}
        </div>
      </div>
    </li>
  );
}
