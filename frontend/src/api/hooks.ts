/** TanStack Query hooks, one per endpoint. */
import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { get, send, USER_ID } from "./client";
import {
  AlertDetailSchema,
  AlertSchema,
  CoverageTablesSchema,
  DeliverySchema,
  EvaluationSchema,
  EventDetailSchema,
  EventSchema,
  FeedItemSchema,
  OverviewSchema,
  HealthSchema,
  pageOf,
  PriceBarSchema,
  SearchHitSchema,
  SectorIndexSchema,
  SectorSchema,
  StockProfileSchema,
  StoryDetailSchema,
  StudyDetailSchema,
  StudyTableSchema,
  WatchlistItemSchema,
  WatchlistSchema,
  WebhookCreatedSchema,
  WebhookSchema,
} from "./schemas";

const ALERT_POLL_MS = 45_000;

export interface AlertFilters {
  symbol?: string;
  sector?: string;
  min_confidence?: number;
  min_relevance?: number;
  link_kind?: string;
  limit: number;
  offset: number;
}

export function useAlerts(f: AlertFilters) {
  return useQuery({
    queryKey: ["alerts", f],
    queryFn: () => get(pageOf(AlertSchema), "/alerts", { ...f, user_id: USER_ID }),   // this user's watchlists only
    refetchInterval: ALERT_POLL_MS,
    placeholderData: keepPreviousData,
  });
}

export const useAlert = (id: number) =>
  useQuery({ queryKey: ["alert", id], queryFn: () => get(AlertDetailSchema, `/alerts/${id}`) });

export const useStory = (id: number) =>
  useQuery({ queryKey: ["story", id], queryFn: () => get(StoryDetailSchema, `/stories/${id}`) });

export const useEvent = (id: number) =>
  useQuery({ queryKey: ["event", id], queryFn: () => get(EventDetailSchema, `/events/${id}`) });

export const useStock = (symbol: string) =>
  useQuery({ queryKey: ["stock", symbol], queryFn: () => get(StockProfileSchema, `/stocks/${symbol}`) });

export const useStockPrices = (symbol: string, from?: string) =>
  useQuery({
    queryKey: ["prices", symbol, from],
    queryFn: () => get(z.array(PriceBarSchema), `/stocks/${symbol}/prices`, { date_from: from }),
    staleTime: 10 * 60_000,
    // keep the chart mounted while another range loads (no blank flash); a new symbol starts fresh
    placeholderData: (prev, prevQuery) => (prevQuery?.queryKey[1] === symbol ? prev : undefined),
  });

export const useStockEvents = (symbol: string, q: { event_type?: string; include_routine?: boolean; limit: number; offset: number }) =>
  useQuery({
    queryKey: ["stock-events", symbol, q],
    queryFn: () => get(pageOf(EventSchema), `/stocks/${symbol}/events`, { ...q }),
    placeholderData: keepPreviousData,
  });

/** All non-routine events in range, for chart markers (paged, at most 500). */
export const useStockMarkers = (symbol: string) =>
  useQuery({
    queryKey: ["stock-markers", symbol],
    queryFn: async () => {
      const out: z.infer<typeof EventSchema>[] = [];
      for (let offset = 0; offset < 500; offset += 100) {
        const p = await get(pageOf(EventSchema), `/stocks/${symbol}/events`, { limit: 100, offset });
        out.push(...p.items);
        if (offset + 100 >= p.total) break;
      }
      return out;
    },
    staleTime: 5 * 60_000,
  });

export const useSectors = () =>
  useQuery({ queryKey: ["sectors"], queryFn: () => get(z.array(SectorSchema), "/sectors"), staleTime: 10 * 60_000 });

export const useSectorEvents = (sector: string, q: { event_type?: string; limit: number; offset: number }) =>
  useQuery({
    queryKey: ["sector-events", sector, q],
    queryFn: () => get(pageOf(EventSchema), `/sectors/${encodeURIComponent(sector)}/events`, { ...q }),
    placeholderData: keepPreviousData,
  });

export const useSectorIndex = (sector: string, from?: string) =>
  useQuery({
    queryKey: ["sector-index", sector, from],
    queryFn: () => get(SectorIndexSchema, `/sectors/${encodeURIComponent(sector)}/index`, { date_from: from }),
    staleTime: 10 * 60_000,
  });

export interface SearchParams {
  q: string;
  mode: string;
  symbol?: string;
  sector?: string;
  event_type?: string;
  sentiment?: string;
  source?: string;
  date_from?: string;
  date_to?: string;
  sort?: string;
  limit: number;
  offset: number;
}

export const useSearch = (p: SearchParams) =>
  useQuery({
    queryKey: ["search", p],
    queryFn: () => get(pageOf(SearchHitSchema), "/search", { ...p }),
    enabled: p.q.trim().length >= 2,
    placeholderData: keepPreviousData,
  });

export const useStudyTable = (scope: string, coverage?: string) =>
  useQuery({
    queryKey: ["study-table", scope, coverage],
    queryFn: () => get(StudyTableSchema, "/studies/event-types", { scope, coverage }),
    staleTime: 10 * 60_000,
  });

export const useStudyDetail = (eventType: string, split?: string) =>
  useQuery({
    queryKey: ["study-detail", eventType, split],
    queryFn: () => get(StudyDetailSchema, `/studies/event-types/${eventType}`, { split }),
    staleTime: 10 * 60_000,
    placeholderData: keepPreviousData,
  });

export const useCoverageTables = () =>
  useQuery({ queryKey: ["coverage"], queryFn: () => get(CoverageTablesSchema, "/studies/coverage"), staleTime: 10 * 60_000 });

export const useEvaluation = () =>
  useQuery({ queryKey: ["evaluation"], queryFn: () => get(EvaluationSchema, "/evaluation"), staleTime: 10 * 60_000 });

export const useHealth = () =>
  useQuery({ queryKey: ["health"], queryFn: () => get(HealthSchema, "/health"), refetchInterval: 60_000 });

// -- watchlists & webhooks (scoped to this dashboard's user_id) -----------------------------
const uid = { user_id: USER_ID };

export const useWatchlists = () =>
  useQuery({ queryKey: ["watchlists"], queryFn: () => get(z.array(WatchlistSchema), "/watchlists", uid) });

export function useWatchlistMutations() {
  const qc = useQueryClient();
  const done = () => {
    void qc.invalidateQueries({ queryKey: ["watchlists"] });
    // the alert feed follows the watchlists; adding an item also back-fills 30 days of alerts in the background
    void qc.invalidateQueries({ queryKey: ["alerts"] });
    setTimeout(() => void qc.invalidateQueries({ queryKey: ["alerts"] }), 8000);
  };
  return {
    create: useMutation({
      mutationFn: (body: { name: string; include_sector_exposure: boolean; min_relevance: number; min_confidence: number }) =>
        send(WatchlistSchema, "POST", "/watchlists", uid, { ...body, items: [] }),
      onSuccess: done,
    }),
    remove: useMutation({ mutationFn: (id: number) => send(null, "DELETE", `/watchlists/${id}`, uid), onSuccess: done }),
    addItem: useMutation({
      mutationFn: (v: { id: number; symbol?: string; sector?: string }) =>
        send(WatchlistItemSchema, "POST", `/watchlists/${v.id}/items`, uid, { symbol: v.symbol ?? null, sector: v.sector ?? null }),
      onSuccess: done,
    }),
    removeItem: useMutation({
      mutationFn: (v: { id: number; itemId: number }) => send(null, "DELETE", `/watchlists/${v.id}/items/${v.itemId}`, uid),
      onSuccess: done,
    }),
  };
}

export const useWebhooks = () =>
  useQuery({ queryKey: ["webhooks"], queryFn: () => get(z.array(WebhookSchema), "/webhooks", uid) });

export const useDeliveries = (id: number | null) =>
  useQuery({
    queryKey: ["deliveries", id],
    queryFn: () => get(z.array(DeliverySchema), `/webhooks/${id}/deliveries`, uid),
    enabled: id !== null,
    refetchInterval: 15_000,
  });

export function useWebhookMutations() {
  const qc = useQueryClient();
  return {
    create: useMutation({
      mutationFn: (url: string) => send(WebhookCreatedSchema, "POST", "/webhooks", uid, { url }),
      onSuccess: () => qc.invalidateQueries({ queryKey: ["webhooks"] }),
    }),
    remove: useMutation({
      mutationFn: (id: number) => send(null, "DELETE", `/webhooks/${id}`, uid),
      onSuccess: () => qc.invalidateQueries({ queryKey: ["webhooks"] }),
    }),
    test: useMutation({
      mutationFn: (id: number) => send(DeliverySchema, "POST", `/webhooks/${id}/test`, uid),
      onSuccess: (_d, id) => qc.invalidateQueries({ queryKey: ["deliveries", id] }),
    }),
  };
}

// -- news pulse ------------------------------------------------------------------------------------
export const PULSE_POLL_MS = 60_000;

export interface FeedFilters {
  q?: string;
  event_type?: string;
  source?: string;
  sentiment?: string;
  hours?: number;
  symbol?: string;
  sector?: string;
  sort?: string;
  include_untyped?: boolean;
}

const FEED_PAGE = 15;

export const useFeed = (f: FeedFilters) =>
  useInfiniteQuery({
    queryKey: ["pulse-feed", f],
    queryFn: ({ pageParam }) => get(pageOf(FeedItemSchema), "/pulse/feed", { ...f, limit: FEED_PAGE, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last) => (last.offset + last.limit < last.total ? last.offset + last.limit : undefined),
    refetchInterval: PULSE_POLL_MS,
    placeholderData: keepPreviousData,
  });

export const useOverview = (days: number) =>
  useQuery({
    queryKey: ["pulse-overview", days],
    queryFn: () => get(OverviewSchema, "/pulse/overview", { days }),
    refetchInterval: PULSE_POLL_MS,
    placeholderData: keepPreviousData,
  });
