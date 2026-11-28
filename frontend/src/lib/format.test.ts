import { describe, expect, it } from "vitest";
import { fmtDate, fmtDateTime, fmtInr, fmtInrCompact, fmtPct, fmtSigned, minutesLabel } from "./format";

describe("format", () => {
  it("formats signed percentages with a sign, never colour alone", () => {
    expect(fmtPct(0.0104)).toBe("+1.04%");
    expect(fmtPct(-0.0034)).toBe("−0.34%");
    expect(fmtPct(0)).toBe("0.00%");
    expect(fmtPct(null)).toBe("–");
    expect(fmtPct(Number.NaN)).toBe("–");
  });

  it("uses Indian digit grouping for rupees", () => {
    expect(fmtInr(124500)).toBe("₹1,24,500.00");
    expect(fmtInrCompact(25_00_00_000)).toBe("₹25 cr");
    expect(fmtInrCompact(4_50_000)).toBe("₹4.5 lakh");
  });

  it("shows UTC timestamps in IST", () => {
    expect(fmtDateTime("2025-03-03T05:00:00Z")).toContain("10:30");
    expect(fmtDateTime("2025-03-03T05:00:00")).toContain("10:30");
    expect(fmtDateTime("2025-03-03T05:00:00+00:00")).toContain("IST");
  });

  it("does not shift calendar dates across midnight", () => {
    expect(fmtDate("2025-03-03")).toContain("03");
    expect(fmtDate("2025-03-03")).toContain("Mar");
  });

  it("signs scores and describes media lead", () => {
    expect(fmtSigned(0.123)).toBe("+0.12");
    expect(fmtSigned(-0.004)).toBe("0.00");
    // media_lead_minutes > 0 means the media item came first (backend: first filing − first media)
    expect(minutesLabel(90)).toBe("media 1.5 h before the filing");
    expect(minutesLabel(-30)).toBe("media 30 min after the filing");
    expect(minutesLabel(0.2)).toBe("media and filing in the same minute");
  });
});
