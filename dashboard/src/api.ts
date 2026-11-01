// One base URL for every API call (docs/design/deployment-shapes.md).
//
// Self-hosted: the dashboard is served by `sova gateway` from the same origin as the API,
// so the base is "" and paths stay relative ("/api/v0/summary"). The Vite dev server
// (`pnpm dev`) proxies the same paths to the gateway (vite.config.ts).
// Managed/hosted: the bundle lives on S3 + CloudFront and the API elsewhere; build with
// VITE_API_BASE=https://api.example.com and every call goes there. A bearer token
// (SOVA_API_AUTH=token on the server) can be supplied at runtime with `setApiToken`,
// which keeps it in sessionStorage - never bake a token into the bundle.
const API_BASE = (import.meta.env.VITE_API_BASE ?? "").replace(/\/+$/, "");
const TOKEN_KEY = "sova_api_token";

export function apiUrl(path: string): string {
  return `${API_BASE}${path}`;
}

export function setApiToken(token: string | null): void {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
}

function authHeaders(): HeadersInit {
  const token = sessionStorage.getItem(TOKEN_KEY);
  return token ? { Authorization: `Bearer ${token}` } : {};
}

export interface Health {
  status: string;
  database: string;
}

export interface Summary {
  events: number;
  predictions_total: number;
  predictions_open: number;
  strategies: number;
  execution_mode: string;
}

async function getJson<T>(path: string): Promise<T> {
  const resp = await fetch(apiUrl(path), { headers: authHeaders() });
  if (!resp.ok) throw new Error(`${path} -> ${resp.status}`);
  return resp.json() as Promise<T>;
}

export const fetchHealth = () => getJson<Health>("/health");
export const fetchSummary = () => getJson<Summary>("/api/v0/summary");
