import { describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));

import { buildPlaceView, googleMonth, lookupsUsedUpMessage, nextMonthStart } from "./place-view";
import type { PlaceDetails } from "./places";
import type { Template } from "./whatsapp";

const templates: Template[] = [
  { kind: "first", category: "*", language: "en", body: "Hi {name}, a {type} in {city}" },
  { kind: "first", category: "*", language: "ar", body: "مرحباً {name}" },
  { kind: "follow_up", category: "*", language: "en", body: "Following up, {name}" },
];

const details: PlaceDetails = {
  name: "Joe's Plumbing",
  address: "1 Main St, Austin, TX",
  type: "Plumber",
  phone: "(512) 555-0100",
  internationalPhone: "+1 512-555-0100",
  mapsUrl: "https://maps.google.com/?cid=1",
  website: null,
  businessStatus: "OPERATIONAL",
};

describe("buildPlaceView", () => {
  it("shows Google's details and builds the WhatsApp links from them", () => {
    const view = buildPlaceView(details, { country: "United States", city: "Austin", category: "plumber" }, templates);
    expect(view.details).toEqual({
      name: "Joe's Plumbing",
      address: "1 Main St, Austin, TX",
      type: "Plumber",
      phone: "(512) 555-0100",
      mapsUrl: "https://maps.google.com/?cid=1",
      website: null,
      closed: false,
      tel: "tel:+15125550100",
    });
    expect(view.whatsapp?.language).toBe("en");
    expect(view.whatsapp?.links.en.first).toBe(
      `https://wa.me/15125550100?text=${encodeURIComponent("Hi Joe's Plumbing, a plumber in Austin")}`,
    );
    expect(view.whatsapp?.links.en.followUp).toContain("wa.me/15125550100");
    expect(view.whatsapp?.links.ar.followUp).toBeNull();
  });

  it("defaults to Arabic in the Gulf and has no WhatsApp without a number", () => {
    const gulf = buildPlaceView(details, { country: "Qatar", city: "Doha", category: "gym" }, templates);
    expect(gulf.whatsapp?.language).toBe("ar");
    const noPhone = buildPlaceView(
      { ...details, phone: null, internationalPhone: null, businessStatus: "CLOSED_TEMPORARILY" },
      { country: "Qatar", city: "Doha", category: "gym" },
      templates,
    );
    expect(noPhone.whatsapp).toBeNull();
    expect(noPhone.details.closed).toBe(true);
    expect(noPhone.details.tel).toBeNull();
  });
});

describe("Google's billing month (Pacific time)", () => {
  it("follows the Pacific calendar month, not UTC's", () => {
    // 1 Jan 05:00 UTC is still 31 Dec in California.
    expect(googleMonth(new Date("2027-01-01T05:00:00Z"))).toBe("2026-12");
    expect(googleMonth(new Date("2027-01-01T09:00:00Z"))).toBe("2027-01");
  });

  it("says when a used-up month comes back", () => {
    expect(nextMonthStart("2026-12")).toBe("1 January");
    expect(nextMonthStart("2027-01")).toBe("1 February");
    expect(lookupsUsedUpMessage("2026-12")).toBe(
      "This month's free Google lookups are used up; details come back on 1 January.",
    );
  });
});
