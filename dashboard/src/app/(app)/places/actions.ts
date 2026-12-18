"use server";

import { refresh } from "next/cache";

import { requireMember } from "@/lib/auth";
import { PLACE_STATUSES, type PlaceStatus } from "@/lib/places";
import { createClient } from "@/lib/supabase/server";
import { NO_MESSAGE_STATUSES } from "@/lib/whatsapp";

export type PlaceResult = { ok: boolean; error?: string };

const PLACE_ID = /^[A-Za-z0-9_-]{10,300}$/;
const NOTES_LIMIT = 5000;

type Changes = {
  status?: PlaceStatus;
  notes?: string | null;
  messaged_at?: string | null;
  messaged_by?: string | null;
  followed_up_at?: string | null;
};

/** Our own status, notes and message dates for a place; Google's details are never saved. */
async function update(
  placeId: string,
  changes: (email: string) => Changes,
  only: { status?: PlaceStatus; notStatus?: readonly PlaceStatus[] } = {},
): Promise<PlaceResult> {
  const { email } = await requireMember();
  if (!PLACE_ID.test(placeId)) return { ok: false, error: "Unknown place." };
  const supabase = await createClient();
  let query = supabase
    .from("places")
    .update({ ...changes(email), updated_by: email })
    .eq("place_id", placeId);
  if (only.status) query = query.eq("status", only.status);
  if (only.notStatus) query = query.not("status", "in", `(${only.notStatus.join(",")})`);
  const { data, error } = await query.select("place_id");
  if (error) return { ok: false, error: `Could not save: ${error.message}` };
  if (!data.length) return { ok: false, error: "This business can't be changed that way (it may have changed)." };
  refresh();
  return { ok: true };
}

export async function setPlaceStatus(placeId: string, status: PlaceStatus): Promise<PlaceResult> {
  if (!PLACE_STATUSES.includes(status)) return { ok: false, error: "Unknown status." };
  return update(placeId, () => ({ status }));
}

export async function savePlaceNotes(placeId: string, notes: string): Promise<PlaceResult> {
  return update(placeId, () => ({ notes: notes.trim().slice(0, NOTES_LIMIT) || null }));
}

/** The first WhatsApp message was opened: the team member sends it in WhatsApp. */
export async function markMessaged(placeId: string): Promise<PlaceResult> {
  return update(
    placeId,
    (email) => ({ status: "messaged", messaged_at: new Date().toISOString(), messaged_by: email, followed_up_at: null }),
    { notStatus: NO_MESSAGE_STATUSES },
  );
}

/** The follow-up message was opened. */
export async function markFollowedUp(placeId: string): Promise<PlaceResult> {
  return update(
    placeId,
    () => ({ followed_up_at: new Date().toISOString() }),
    { status: "messaged" },
  );
}

/** Undo the last message mark: the follow-up if there is one, else the first message. */
export async function undoMessaged(placeId: string, followUp: boolean): Promise<PlaceResult> {
  if (followUp) return update(placeId, () => ({ followed_up_at: null }));
  return update(
    placeId,
    () => ({ status: "new", messaged_at: null, messaged_by: null, followed_up_at: null }),
    { status: "messaged" },
  );
}
