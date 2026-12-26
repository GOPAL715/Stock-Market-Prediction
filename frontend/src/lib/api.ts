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
  const payload: unknown = await response.json();
  if (!isBackendHealth(payload)) {
    throw new Error("Flask API returned an invalid health response");
  }
  return payload;
}

function isBackendHealth(value: unknown): value is BackendHealth {
  if (typeof value !== "object" || value === null) return false;
  const payload = value as Record<string, unknown>;
  return (
    typeof payload.status === "string" &&
    typeof payload.mode === "string" &&
    isNonNegativeInteger(payload.symbols) &&
    isNonNegativeInteger(payload.real_symbols) &&
    isNonNegativeInteger(payload.simulated_symbols) &&
    isNonNegativeInteger(payload.cached_symbols)
  );
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

