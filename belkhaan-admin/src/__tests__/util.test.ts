import { describe, expect, it } from "vitest";
import { addDays, fmt, mondayOf, todayISO } from "../lib/util";
import { pageList } from "../ui/kit";

describe("dates", () => {
  it("ajoute des jours sans décaler au changement d'heure", () => {
    expect(addDays("2026-03-28", 1)).toBe("2026-03-29");
    expect(addDays("2026-10-24", 2)).toBe("2026-10-26");
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
  });
  it("trouve le lundi de la semaine", () => {
    expect(mondayOf("2026-12-27")).toBe("2026-12-21"); // dimanche
    expect(mondayOf("2026-12-21")).toBe("2026-12-21");
  });
  it("donne la date du jour au format ISO", () => {
    expect(todayISO(new Date("2026-12-29T23:30:00Z"))).toBe("2026-12-30"); // déjà le 30 à Paris
  });
});

describe("formats", () => {
  it("affiche les montants en euros", () => {
    expect(fmt.euros(3750).replace(/\s/g, " ")).toBe("37,50 €");
    expect(fmt.euros(null).replace(/\s/g, " ")).toBe("0,00 €");
  });
  it("affiche un numéro français lisible", () => {
    expect(fmt.phone("+33612345678")).toBe("06 12 34 56 78");
  });
  it("assemble nom et initiales sans planter sur les vides", () => {
    expect(fmt.name({ first_name: "Léa", last_name: "Martin" })).toBe("Léa Martin");
    expect(fmt.name(null)).toBe("");
    expect(fmt.initials({ first_name: "léa", last_name: "martin" })).toBe("LM");
  });
});

describe("pagination", () => {
  it("montre toutes les pages quand il y en a peu", () => {
    expect(pageList(0, 5)).toEqual([0, 1, 2, 3, 4]);
  });
  it("resserre avec des … quand il y en a beaucoup", () => {
    expect(pageList(5, 12)).toEqual([0, "…", 4, 5, 6, "…", 11]);
    expect(pageList(0, 12)).toEqual([0, 1, "…", 11]);
    expect(pageList(11, 12)).toEqual([0, "…", 10, 11]);
  });
});
