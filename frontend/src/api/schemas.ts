/** Zod mirrors of backend/app/schemas/api.py. Every response is parsed. */
import { z } from "zod";

const num = z.number();
const nnum = z.number().nullable();
const nstr = z.string().nullable();

export const pageOf = <T extends z.ZodTypeAny>(item: T) =>
  z.object({ items: z.array(item), total: z.number().int(), limit: z.number().int(), offset: z.number().int() });

export const DocumentSchema = z.object({
  id: z.number().int(),
  source: z.string(),
  source_group: z.string(),
  category: nstr,
  title: z.string(),
  snippet: nstr,
  url: nstr,
  published_at: z.string(),
  time_precision: z.string(),
  filer_symbol: nstr,
});

export const EntitySchema = z.object({
  symbol: nstr,
  org_name: z.string(),
  mention_type: z.string(),
  salience: num,
  link_confidence: num,
  is_listed: z.boolean(),
});

export const SentimentSchema = z.object({
  symbol: nstr.optional(),
  sector: nstr.optional(),
  label: z.string(),
  prob: num,
  score: num,
  method: z.string(),
  calibrated: z.boolean(),
});

export const ReturnsSchema = z.object({
  symbol: nstr,
  sector: nstr,
  scope: z.string(),
  link_kind: z.string(),
  benchmark: nstr,
  day0: z.string(),
  ar0: nnum,
  car_0_1: nnum,
  car_0_5: nnum,
  car_0_20: nnum,
  pre_drift: nnum,
  abn_volume: nnum,
  abn_delivery: nnum,
  beta: nnum,
  est_n: z.number().int(),
  confounded: z.boolean(),
  run_label: z.string(),
});

export const EventSchema = z.object({
  id: z.number().int(),
  document_id: z.number().int(),
  story_id: z.number().int().nullable(),
  symbol: nstr,
  sector: nstr,
  event_type: z.string(),
  fields: z.record(z.string(), z.unknown()).nullable(),
  extraction_method: z.string(),
  extraction_confidence: num,
  needs_review: z.boolean(),
  event_time: z.string(),
  event_day: nstr,
  intraday: z.boolean().nullable(),
});

export const AnalogsSchema = z
  .object({
    n: z.number().int().optional(),
    enough: z.boolean().optional(),
    pool_size: z.number().int().optional(),
    median_car_5: nnum.optional(),
    pct_positive: nnum.optional(),
    iqr: z.array(z.number()).nullable().optional(),
    message: nstr.optional(),
  })
  .passthrough()
  .nullable();

export const EventDetailSchema = EventSchema.extend({
  document: DocumentSchema,
  entities: z.array(EntitySchema),
  sentiment: z.array(SentimentSchema),
  returns: z.array(ReturnsSchema),
  analogs: AnalogsSchema.optional(),
  sue: z.record(z.string(), z.unknown()).nullable().optional(),
});

export const AffectedSchema = z.object({
  symbol: nstr,
  sector: nstr,
  link_kind: z.string(),
  relevance: num,
  via_sector: nstr,
  turnover_rank: z.number().int().nullable(),
  name: nstr.optional(),
  label: z.string(),
});

export const StorySchema = z.object({
  id: z.number().int(),
  first_seen_at: z.string(),
  first_source: z.string(),
  first_filing_at: nstr,
  first_media_at: nstr,
  media_lead_minutes: nnum,
  coverage: nstr,
  coverage_final: z.boolean(),
  time_precision: z.string(),
  primary_event_type: nstr,
});

export const StorySentimentSchema = z.object({
  symbol: nstr,
  sector: nstr,
  day0_label: nstr,
  day0_prob: nnum,
  day0_score: nnum,
  day0_n_docs: z.number().int(),
  latest_label: nstr,
  latest_prob: nnum,
  latest_score: nnum,
});

export const StoryDetailSchema = StorySchema.extend({
  timeline: z.array(DocumentSchema),
  affected: z.array(AffectedSchema),
  affected_total: z.number().int(),
  sentiment: z.array(StorySentimentSchema),
  returns: z.array(ReturnsSchema),
  coverage_note: z.string(),
});

export const AlertSchema = z.object({
  id: z.number().int(),
  story_id: z.number().int(),
  event_id: z.number().int().nullable(),
  symbol: nstr,
  sector: nstr,
  name: nstr.optional(),
  link_kind: z.string(),
  event_type: nstr,
  relevance: num,
  confidence: num,
  direction: nstr,
  direction_basis: nstr.optional(),
  tone: nstr.optional(),
  tone_score: nnum.optional(),
  tone_basis: nstr.optional(),
  explanation: nstr,
  explanation_method: nstr,
  status: z.string(),
  first_alerted_at: z.string(),
  updated_at: z.string(),
  latency_seconds: nnum,
  headline: nstr.optional(),
});

export const AlertDetailSchema = AlertSchema.extend({
  confidence_parts: z.record(z.string(), z.unknown()),
  analogs: AnalogsSchema,
  story: StoryDetailSchema,
});

export const StockProfileSchema = z.object({
  symbol: z.string(),
  name: z.string(),
  isin: nstr,
  bse_code: nstr,
  industry: nstr,
  in_nifty500: z.boolean(),
  exchanges: z.string(),
  last_close: nnum,
  last_date: nstr,
  latest_events: z.array(EventSchema),
  sentiment_trend: z.array(z.object({ date: z.string(), mean_score: num, n: z.number().int() })),
  reaction_by_type: z.array(
    z.object({ event_type: z.string(), n: z.number().int(), mean_car_0_1: nnum, mean_car_0_5: nnum, run: z.string() }),
  ),
});

export const PriceBarSchema = z.object({
  date: z.string(),
  open: nnum,
  high: nnum,
  low: nnum,
  close: nnum,
  volume: z.number().nullable(),
  deliv_per: nnum,
});

export const SectorSchema = z.object({
  sector: z.string(),
  companies: z.number().int(),
  benchmark: nstr,
  stories_30d: z.number().int(),
});

export const SectorIndexSchema = z.object({
  sector: z.string(),
  index: nstr,
  series: z.array(z.object({ date: z.string(), close: num })),
  note: z.string().optional(),
});

export const SearchHitSchema = z.object({
  document: DocumentSchema,
  score: num,
  snippet: nstr,
  keyword_rank: z.number().int().nullable(),
  semantic_rank: z.number().int().nullable(),
  symbols: z.array(z.string()),
  event_types: z.array(z.string()),
});

export const WatchlistItemSchema = z.object({ id: z.number().int(), symbol: nstr, sector: nstr });
export const WatchlistSchema = z.object({
  id: z.number().int(),
  user_id: z.string(),
  name: z.string(),
  include_sector_exposure: z.boolean(),
  min_relevance: num,
  min_confidence: num,
  items: z.array(WatchlistItemSchema),
  created_at: z.string(),
});

export const WebhookSchema = z.object({
  id: z.number().int(),
  user_id: z.string(),
  url: z.string(),
  active: z.boolean(),
  created_at: z.string(),
});
export const WebhookCreatedSchema = WebhookSchema.extend({ secret: z.string() });
export const DeliverySchema = z.object({
  id: z.number().int(),
  kind: z.string(),
  status: z.string(),
  attempts: z.number().int(),
  last_status_code: z.number().int().nullable(),
  last_error: nstr,
  delivered_at: nstr,
});

export const HealthSchema = z.object({
  status: z.enum(["ok", "degraded"]),
  llm_mode: z.enum(["mock", "live"]),
  models: z.record(z.string(), z.object({ installed: z.boolean(), fallback: nstr })),
  jobs: z.array(
    z.object({ job: z.string(), last_success: nstr, last_run: nstr, last_status: nstr, last_error: nstr }),
  ),
  counts: z.record(z.string(), z.number()),
  data_range: z.record(z.string(), z.unknown()),
  lite_mode: z.boolean().default(false),
  semantic_search: z.boolean().default(true),
});

/** One aggregate row: a group (event_type, coverage, sentiment, ...) x metric. */
export const AggRowSchema = z
  .object({
    metric: z.string(),
    n: z.number(),
    n_incl_confounded: z.number().optional(),
    mean: nnum,
    median: nnum.optional(),
    pct_positive: nnum.optional(),
    ci_lo: nnum,
    ci_hi: nnum,
  })
  .catchall(z.union([z.string(), z.number(), z.boolean(), z.null()]));

export const StudyTableSchema = z.object({
  run: nstr,
  scope: z.string().optional(),
  coverage: nstr.optional(),
  rows: z.array(AggRowSchema),
  note: z.string().optional(),
});

export const CurvePointSchema = z.object({ day: z.number(), n: z.number(), car: nnum, ci_lo: nnum, ci_hi: nnum });

export const StudyDetailSchema = z.object({
  run: nstr,
  event_type: z.string(),
  curve: z.array(CurvePointSchema),
  sector_curve: z.array(CurvePointSchema).optional(),
  split_by: nstr.optional(),
  split: z.array(AggRowSchema),
});

export const CoverageTablesSchema = z.object({
  run: nstr,
  tables: z.record(z.string(), z.array(z.record(z.string(), z.unknown()))),
  note: z.string().optional(),
});

export const EvaluationSchema = z.object({
  gold_tasks: z.record(z.string(), z.unknown()),
  impact: z.record(z.string(), z.unknown()).nullable(),
  models: z.record(z.string(), z.unknown()),
  gold_counts: z.record(z.string(), z.number()),
  reports: z.record(z.string(), z.string()),
});

export type Document = z.infer<typeof DocumentSchema>;
export type Event = z.infer<typeof EventSchema>;
export type EventDetail = z.infer<typeof EventDetailSchema>;
export type Story = z.infer<typeof StoryDetailSchema>;
export type Affected = z.infer<typeof AffectedSchema>;
export type Returns = z.infer<typeof ReturnsSchema>;
export type Alert = z.infer<typeof AlertSchema>;
export type AlertDetail = z.infer<typeof AlertDetailSchema>;
export type StockProfile = z.infer<typeof StockProfileSchema>;
export type PriceBar = z.infer<typeof PriceBarSchema>;
export type Sector = z.infer<typeof SectorSchema>;
export type SearchHit = z.infer<typeof SearchHitSchema>;
export type Watchlist = z.infer<typeof WatchlistSchema>;
export type Webhook = z.infer<typeof WebhookSchema>;
export type Delivery = z.infer<typeof DeliverySchema>;
export type Health = z.infer<typeof HealthSchema>;
export type AggRow = z.infer<typeof AggRowSchema>;
export type CurvePoint = z.infer<typeof CurvePointSchema>;
export type Analogs = z.infer<typeof AnalogsSchema>;

// -- news pulse ----------------------------------------------------------------------------------
export const FeedChipSchema = z.object({
  symbol: z.string(),
  name: nstr,
  industry: nstr,
  relevance: num,
  sentiment: nstr,
  sentiment_score: nnum,
  p_large: nnum,
  p_up: nnum,
  last_close: nnum,
  change_1d: nnum,
  spark: z.array(num),
  alert_id: z.number().int().nullable(),
});

export const FeedItemSchema = z.object({
  story_id: z.number().int(),
  first_seen_at: z.string(),
  time_precision: z.string(),
  event_type: nstr,
  coverage: nstr,
  coverage_final: z.boolean(),
  first_source: z.string(),
  headline: z.string(),
  snippet: nstr,
  url: nstr,
  attachment_url: nstr,
  source: nstr,
  category: nstr,
  n_filings: z.number().int(),
  n_media: z.number().int(),
  n_regulator: z.number().int(),
  sentiment: nstr,
  sentiment_score: nnum,
  sentiment_n: z.number().int(),
  impact: nnum,
  impact_note: nstr.optional(),
  chips: z.array(FeedChipSchema),
  more_companies: z.number().int(),
  sectors: z.array(z.string()),
  sector_exposed: z.number().int(),
});

const MoverSchema = z.object({
  symbol: z.string(),
  name: nstr,
  industry: nstr,
  last_close: nnum,
  change_1d: nnum,
  spark: z.array(num),
  stories: z.number().int().nullable().optional(),
  relevance_sum: nnum.optional(),
  sentiment_score: nnum.optional(),
  sentiment_n: z.number().int().nullable().optional(),
});

export const OverviewSchema = z.object({
  as_of: nstr,
  latest_filing_at: nstr.optional(),
  window_days: z.number().int(),
  generated_at: z.string(),
  indices: z.array(z.object({ name: z.string(), close: num, change_1d: num, spark: z.array(num) })),
  gainers: z.array(MoverSchema),
  losers: z.array(MoverSchema),
  breadth: z.record(z.string(), z.number()),
  stories: z.number().int(),
  by_source: z.record(z.string(), z.number()),
  by_event_type: z.record(z.string(), z.number()),
  by_coverage: z.record(z.string(), z.number()),
  sentiment: z.object({ positive: num, neutral: num, negative: num, mean_score: nnum, n: num }),
  most_affected: z.array(MoverSchema),
  sector_heat: z.array(
    z.object({ sector: z.string(), stories: num, sentiment_score: nnum, sentiment_n: num, change_1d: nnum, n_stocks: num }),
  ),
  high_impact: z.array(
    z.object({ story_id: z.number().int(), symbol: z.string(), p_large: num, p_up: nnum, headline: z.string(), event_type: nstr }),
  ),
  ticker: z.array(
    z.object({ story_id: z.number().int(), headline: z.string(), first_seen_at: z.string(), symbol: nstr, sentiment: nstr, event_type: nstr }),
  ),
});
export type FeedItem = z.infer<typeof FeedItemSchema>;
export type FeedChip = z.infer<typeof FeedChipSchema>;
export type Overview = z.infer<typeof OverviewSchema>;
export type Mover = z.infer<typeof MoverSchema>;
