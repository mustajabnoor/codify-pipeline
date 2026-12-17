"use server";

import { refresh } from "next/cache";

import { requireMember } from "@/lib/auth";
import { PLACE_STATUSES, type PlaceStatus } from "@/lib/places";
import { createClient } from "@/lib/supabase/server";

export type PlaceResult = { ok: boolean; error?: string };

const PLACE_ID = /^[A-Za-z0-9_-]{10,300}$/;
const NOTES_LIMIT = 5000;

/** Our own status and notes for a place; Google's details are never saved. */
async function update(placeId: string, changes: { status?: PlaceStatus; notes?: string | null }): Promise<PlaceResult> {
  const { email } = await requireMember();
  if (!PLACE_ID.test(placeId)) return { ok: false, error: "Unknown place." };
  const supabase = await createClient();
  const { data, error } = await supabase
    .from("places")
    .update({ ...changes, updated_by: email })
    .eq("place_id", placeId)
    .select("place_id");
  if (error) return { ok: false, error: `Could not save: ${error.message}` };
  if (!data.length) return { ok: false, error: "Unknown place." };
  refresh();
  return { ok: true };
}

export async function setPlaceStatus(placeId: string, status: PlaceStatus): Promise<PlaceResult> {
  if (!PLACE_STATUSES.includes(status)) return { ok: false, error: "Unknown status." };
  return update(placeId, { status });
}

export async function savePlaceNotes(placeId: string, notes: string): Promise<PlaceResult> {
  return update(placeId, { notes: notes.trim().slice(0, NOTES_LIMIT) || null });
}
