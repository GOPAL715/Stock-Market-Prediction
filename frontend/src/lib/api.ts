export interface BackendHealth {
  status: string;
  mode: string;
  symbols: number;
  real_symbols: number;
  simulated_symbols: number;
  cached_symbols: number;
  readiness?: { ready: boolean };
}

export async function getBackendHealth(
  signal?: AbortSignal,
): Promise<BackendHealth> {
  const response = await fetch("/api/health", { cache: "no-store", signal });
  if (!response.ok) {
    throw new Error(`Flask API returned HTTP ${response.status}`);
  }
  return (await response.json()) as BackendHealth;
}

