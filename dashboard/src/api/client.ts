// One base URL for every API call (docs/design/deployment-shapes.md).
//
// Self-hosted: the dashboard is served by `sova gateway` from the same origin as the API,
// so the base is "" and paths stay relative ("/api/v1/me"). The Vite dev server (`pnpm dev`)
// proxies the same paths to the gateway (vite.config.ts).
// Managed/hosted: the bundle lives on object storage and the API elsewhere; build with
// VITE_API_BASE=https://api.example.com and every call goes there. A bearer token
// (SOVA_API_AUTH=token on the server) is supplied at runtime with `setApiToken`, which keeps
// it in sessionStorage - never bake a token into the bundle.
const API_BASE = (import.meta.env.VITE_API_BASE ?? "").replace(/\/+$/, "");
const TOKEN_KEY = "sova_api_token";
const VIEW_AS_KEY = "sova_view_as";

export function apiUrl(path: string): string {
  return `${API_BASE}${path}`;
}

/** Path of a /api/v1 endpoint: `v1("/me")`. */
export function v1(path: string): string {
  return `/api/v1${path}`;
}

export function setApiToken(token: string | null): void {
  if (token) sessionStorage.setItem(TOKEN_KEY, token);
  else sessionStorage.removeItem(TOKEN_KEY);
}

/** The user id an admin is previewing, or null. Sent as X-Sova-View-As on every request. */
export function getViewAs(): string | null {
  return sessionStorage.getItem(VIEW_AS_KEY);
}

export function setViewAs(userId: string | null): void {
  if (userId) sessionStorage.setItem(VIEW_AS_KEY, userId);
  else sessionStorage.removeItem(VIEW_AS_KEY);
}

export function requestHeaders(extra: Record<string, string> = {}): Record<string, string> {
  const headers: Record<string, string> = { Accept: "application/json", ...extra };
  const token = sessionStorage.getItem(TOKEN_KEY);
  if (token) headers.Authorization = `Bearer ${token}`;
  const viewAs = getViewAs();
  if (viewAs) headers["X-Sova-View-As"] = viewAs;
  return headers;
}

/** `status` is null when no HTTP response arrived (API down, network, CORS). */
export class ApiError extends Error {
  readonly status: number | null;
  readonly path: string;

  constructor(path: string, status: number | null, message: string) {
    super(message);
    this.name = "ApiError";
    this.path = path;
    this.status = status;
  }
}

export async function failureDetail(resp: Response): Promise<string> {
  try {
    const body: unknown = await resp.json();
    if (body && typeof body === "object" && "detail" in body) {
      if (typeof body.detail === "string") return body.detail;
      // A body that failed validation: FastAPI lists the fields.
      if (Array.isArray(body.detail)) {
        return body.detail
          .map((item: unknown) => (item && typeof item === "object" && "msg" in item ? String(item.msg) : ""))
          .filter(Boolean)
          .join("; ");
      }
    }
  } catch {
    // not JSON: the status line is all there is
  }
  return resp.statusText || `HTTP ${resp.status}`;
}

export async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(apiUrl(path), { headers: requestHeaders(), signal });
  } catch (cause) {
    if (signal?.aborted) throw cause;
    throw new ApiError(path, null, "no response from the API");
  }
  if (!resp.ok) throw new ApiError(path, resp.status, await failureDetail(resp));
  return (await resp.json()) as T;
}
