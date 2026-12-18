import { describe, expect, it } from "vitest";

import {
  defaultLanguage,
  fillTemplate,
  hasOptOut,
  internationalDigits,
  pickTemplate,
  type Template,
  whatsappLink,
} from "./whatsapp";

const templates: Template[] = [
  { kind: "first", category: "*", language: "en", body: "Hi {name}, any type in {city}" },
  { kind: "first", category: "*", language: "ar", body: "مرحباً {name}، في {city}" },
  { kind: "first", category: "dentist", language: "en", body: "Hi {name}, your clinic" },
  { kind: "follow_up", category: "*", language: "en", body: "Following up, {name}" },
];

describe("pickTemplate", () => {
  it("uses the business type's template, else the one for any type", () => {
    expect(pickTemplate(templates, "first", "dentist", "en")?.body).toBe("Hi {name}, your clinic");
    expect(pickTemplate(templates, "first", "dentist", "ar")?.body).toBe("مرحباً {name}، في {city}");
    expect(pickTemplate(templates, "first", "gym", "en")?.category).toBe("*");
    expect(pickTemplate(templates, "follow_up", "gym", "en")?.body).toBe("Following up, {name}");
  });

  it("returns null when there is no template at all", () => {
    expect(pickTemplate(templates, "follow_up", "gym", "ar")).toBeNull();
    expect(pickTemplate([], "first", "gym", "en")).toBeNull();
  });
});

describe("fillTemplate", () => {
  it("fills name, city and type", () => {
    expect(fillTemplate("Hi {name}, a {type} in {city}. {name}!", { name: "Smile Dental", city: "Austin", type: "dentist" })).toBe(
      "Hi Smile Dental, a dentist in Austin. Smile Dental!",
    );
  });

  it("keeps the greeting readable without a name", () => {
    expect(fillTemplate("Hi {name}, hello", { name: null, city: "Austin", type: "gym" })).toBe("Hi there, hello");
    expect(fillTemplate("مرحباً {name}، أهلاً", { name: " ", city: "Riyadh", type: "gym" }, "ar")).toBe("مرحباً، أهلاً");
  });
});

describe("hasOptOut", () => {
  it("finds the English or Arabic opt-out word", () => {
    expect(hasOptOut("Reply STOP and I won't message again.")).toBe(true);
    expect(hasOptOut("أرسلوا «توقف».")).toBe(true);
    expect(hasOptOut("Would you like an example?")).toBe(false);
    expect(hasOptOut("Unstoppable growth")).toBe(false);
  });
});

describe("whatsappLink", () => {
  it("opens WhatsApp with the message typed, encoding Arabic and line breaks", () => {
    expect(whatsappLink("+1 512-555-0100", "Hi there,\n\nBye & thanks")).toBe(
      "https://wa.me/15125550100?text=Hi%20there%2C%0A%0ABye%20%26%20thanks",
    );
    const link = whatsappLink("+966 11 123 4567", "مرحباً");
    expect(link?.startsWith("https://wa.me/966111234567?text=%D9%85")).toBe(true);
    expect(decodeURIComponent(link?.split("text=")[1] ?? "")).toBe("مرحباً");
  });

  it("needs an international number", () => {
    expect(whatsappLink("(512) 555-0100", "Hi")).toBeNull();
    expect(whatsappLink(null, "Hi")).toBeNull();
    expect(internationalDigits("+44 20 7946 0958")).toBe("442079460958");
  });
});

describe("defaultLanguage", () => {
  it("opens in Arabic for Saudi Arabia, the UAE and Qatar", () => {
    expect(defaultLanguage("Saudi Arabia")).toBe("ar");
    expect(defaultLanguage("United Arab Emirates")).toBe("ar");
    expect(defaultLanguage("Qatar")).toBe("ar");
    expect(defaultLanguage("United Kingdom")).toBe("en");
  });
});
