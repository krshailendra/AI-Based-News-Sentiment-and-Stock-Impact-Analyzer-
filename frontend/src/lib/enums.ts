/** Mirrors backend/app/enums.py. */
export const EVENT_TYPES = [
  "results",
  "acquisition",
  "merger",
  "divestment",
  "management_change",
  "auditor_resignation",
  "order_win",
  "credit_rating",
  "dividend",
  "buyback",
  "bonus_split",
  "fundraise",
  "pledge",
  "insider_trade",
  "regulatory_action",
  "litigation",
  "capex_expansion",
  "operational_disruption",
  "guidance_update",
  "macro_policy",
  "board_meeting_notice",
  "routine",
] as const;
export type EventType = (typeof EVENT_TYPES)[number];

export const SENTIMENTS = ["positive", "negative", "neutral"] as const;
export const COVERAGES = ["filing_only", "media_only", "both_filing_first", "both_media_first"] as const;
export const SOURCE_GROUPS = ["filing", "media", "regulator"] as const;

export const COVERAGE_LABEL: Record<string, string> = {
  filing_only: "Filing only",
  media_only: "Media only",
  both_filing_first: "Filing first, then media",
  both_media_first: "Media first, then filing",
};

/** Marker groups for the price chart: shape = group. */
export type MarkerGroup = "earnings" | "corporate" | "governance" | "risk" | "capital" | "other";

export const EVENT_GROUP: Record<string, MarkerGroup> = {
  results: "earnings",
  guidance_update: "earnings",
  acquisition: "corporate",
  merger: "corporate",
  divestment: "corporate",
  order_win: "corporate",
  capex_expansion: "corporate",
  management_change: "governance",
  auditor_resignation: "governance",
  insider_trade: "governance",
  board_meeting_notice: "governance",
  credit_rating: "risk",
  pledge: "risk",
  regulatory_action: "risk",
  litigation: "risk",
  operational_disruption: "risk",
  dividend: "capital",
  buyback: "capital",
  bonus_split: "capital",
  fundraise: "capital",
  macro_policy: "other",
  routine: "other",
};

export const GROUP_LABEL: Record<MarkerGroup, string> = {
  earnings: "Results & guidance",
  corporate: "Deals & orders",
  governance: "Management & governance",
  risk: "Ratings, legal & disruption",
  capital: "Dividends & capital",
  other: "Other",
};
