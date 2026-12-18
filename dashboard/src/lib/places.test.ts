import { describe, expect, it, vi } from "vitest";

vi.mock("server-only", () => ({}));

import { parseDetails, placesKey, telLink } from "./places";

describe("parseDetails", () => {
  it("reads Places API (New) fields, including localized text objects", () => {
    expect(
      parseDetails({
        id: "ChIJ123",
        displayName: { text: "Joe's Plumbing", languageCode: "en" },
        formattedAddress: "1 Main St, Austin, TX 78701, USA",
        primaryTypeDisplayName: { text: "Plumber" },
        nationalPhoneNumber: "(512) 555-0100",
        internationalPhoneNumber: "+1 512-555-0100",
        googleMapsUri: "https://maps.google.com/?cid=1",
        businessStatus: "OPERATIONAL",
      }),
    ).toEqual({
      name: "Joe's Plumbing",
      address: "1 Main St, Austin, TX 78701, USA",
      type: "Plumber",
      phone: "(512) 555-0100",
      internationalPhone: "+1 512-555-0100",
      mapsUrl: "https://maps.google.com/?cid=1",
      website: null,
      businessStatus: "OPERATIONAL",
    });
  });

  it("copes with missing or odd fields", () => {
    expect(parseDetails(null).name).toBeNull();
    expect(parseDetails({ displayName: { text: " " }, websiteUri: 5 })).toMatchObject({ name: null, website: null });
  });
});

describe("telLink", () => {
  it("builds a tel: link from an international number", () => {
    expect(telLink("+1 512-555-0100")).toBe("tel:+15125550100");
    expect(telLink("+971 4 123 4567")).toBe("tel:+97141234567");
  });

  it("refuses numbers without a country code", () => {
    expect(telLink("(512) 555-0100")).toBeNull();
    expect(telLink(null)).toBeNull();
  });
});

describe("placesKey", () => {
  it("is null when unset", () => {
    expect(placesKey({})).toBeNull();
    expect(placesKey({ GOOGLE_PLACES_API_KEY: " k " })).toBe("k");
  });
});
