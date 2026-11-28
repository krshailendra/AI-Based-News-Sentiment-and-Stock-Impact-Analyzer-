/** fetch wrapper: base URL + API key from env, timeout, backend error shape, Zod parsing. */
import type { z } from "zod";

// "same-origin": the API serves the dashboard itself (single-container deployment)
const RAW_API_URL = (import.meta.env.VITE_API_URL as string | undefined) ?? "http://localhost:8000";
export const API_URL: string = RAW_API_URL === "same-origin" ? window.location.origin : RAW_API_URL;
const API_KEY: string = (import.meta.env.VITE_API_KEY as string | undefined) ?? "dev-change-me";
export const USER_ID: string = (import.meta.env.VITE_USER_ID as string | undefined) ?? "demo";
const TIMEOUT_MS = 20_000;

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

type Query = Record<string, string | number | boolean | null | undefined>;

export function buildUrl(path: string, query?: Query): string {
  const u = new URL(`/api${path}`, API_URL);
  for (const [k, v] of Object.entries(query ?? {})) {
    if (v !== undefined && v !== null && v !== "") u.searchParams.set(k, String(v));
  }
  return u.toString();
}

async function request(method: string, path: string, query?: Query, body?: unknown): Promise<unknown> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
  try {
    const res = await fetch(buildUrl(path, query), {
      method,
      signal: ctrl.signal,
      headers: { "X-API-Key": API_KEY, ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (res.status === 204) return null;
    const data: unknown = await res.json().catch(() => null);
    if (!res.ok) {
      const err = (data as { error?: { code?: string; message?: string } } | null)?.error;
      throw new ApiError(res.status, err?.code ?? "http_error", err?.message ?? `Request failed (${res.status})`);
    }
    return data;
  } catch (e) {
    if (e instanceof ApiError) throw e;
    if (e instanceof DOMException && e.name === "AbortError") throw new ApiError(0, "timeout", "The server took too long to answer.");
    throw new ApiError(0, "network", "Cannot reach the API. Is the backend running on " + API_URL + "?");
  } finally {
    clearTimeout(timer);
  }
}

function parse<T extends z.ZodTypeAny>(schema: T, data: unknown, path: string): z.infer<T> {
  const r = schema.safeParse(data);
  if (!r.success) {
    if (import.meta.env.DEV) console.error(`Response for ${path} did not match its schema`, r.error.issues);
    throw new ApiError(0, "schema", "The server sent data in an unexpected shape.");
  }
  return r.data;
}

export async function get<T extends z.ZodTypeAny>(schema: T, path: string, query?: Query): Promise<z.infer<T>> {
  return parse(schema, await request("GET", path, query), path);
}

export async function send<T extends z.ZodTypeAny>(
  schema: T | null,
  method: "POST" | "DELETE",
  path: string,
  query?: Query,
  body?: unknown,
): Promise<z.infer<T> | null> {
  const data = await request(method, path, query, body);
  return schema ? parse(schema, data, path) : null;
}
