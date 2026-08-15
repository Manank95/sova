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
  const resp = await fetch(path);
  if (!resp.ok) throw new Error(`${path} -> ${resp.status}`);
  return resp.json() as Promise<T>;
}

export const fetchHealth = () => getJson<Health>("/health");
export const fetchSummary = () => getJson<Summary>("/api/v0/summary");
