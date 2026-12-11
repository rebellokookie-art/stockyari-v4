export function getApiConfig() {
  return {
    apiUrl: (localStorage.getItem("stockyari_api_url") || "").replace(/\/$/, ""),
    apiKey: localStorage.getItem("stockyari_api_key") || "stockyari-v3-dev-key",
  };
}

export function saveApiConfig(apiUrl: string, apiKey: string) {
  localStorage.setItem("stockyari_api_url", apiUrl.trim());
  localStorage.setItem("stockyari_api_key", apiKey.trim());
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const { apiUrl, apiKey } = getApiConfig();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-Stockyari-API-Key": apiKey,
    ...(init.headers as Record<string, string> | undefined),
  };
  const resp = await fetch(`${apiUrl}${path}`, { ...init, headers });
  if (!resp.ok) {
    let msg = `HTTP ${resp.status}`;
    try {
      const err = await resp.json();
      msg = err.detail || msg;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return resp.json() as Promise<T>;
}
