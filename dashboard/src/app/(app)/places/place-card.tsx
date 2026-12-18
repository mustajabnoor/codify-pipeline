"use client";

import { ExternalLink, MessageCircle, Phone } from "lucide-react";
import { useState, useTransition } from "react";

import { NativeSelect } from "@/components/native-select";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";

import { type PlaceResult, savePlaceNotes, setPlaceStatus } from "./actions";

const STATUS_OPTIONS = [
  ["new", "New"],
  ["called", "Called"],
  ["interested", "Interested"],
  ["not_interested", "Not interested"],
  ["dismissed", "Dismissed"],
] as const;
type Status = (typeof STATUS_OPTIONS)[number][0];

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
      links: { tel: string; whatsapp: string } | null;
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
  details: LiveDetails;
};

export function PlaceCard({ place }: { place: PlaceRow }) {
  const [status, setStatus] = useState<Status>(place.status);
  const [notes, setNotes] = useState(place.notes ?? "");
  const [result, setResult] = useState<PlaceResult | null>(null);
  const [pending, startTransition] = useTransition();
  const d = place.details;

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
                {d.links && (
                  <>
                    <a className="inline-flex items-center gap-1 underline" href={d.links.tel}>
                      <Phone className="size-3.5" /> Call
                    </a>
                    <a
                      className="inline-flex items-center gap-1 underline"
                      href={d.links.whatsapp}
                      target="_blank"
                      rel="noreferrer"
                    >
                      <MessageCircle className="size-3.5" /> WhatsApp
                    </a>
                  </>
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
              {STATUS_OPTIONS.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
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
