import { backendOrigin } from "./market";

export function getApiConfig() {
  const saved = localStorage.getItem("stockyari_api_url") || "";
  try {
    backendOrigin(saved);
  } catch {
    return { apiUrl: "", apiKey: "" };
  }
  return {
    apiUrl: (localStorage.getItem("stockyari_api_url") || "").replace(/\/$/, ""),
    apiKey: localStorage.getItem("stockyari_api_key") || "",
  };
}

export function saveApiConfig(apiUrl: string, apiKey: string) {
  localStorage.setItem("stockyari_api_url", backendOrigin(apiUrl));
  localStorage.setItem("stockyari_api_key", apiKey.trim());
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const { apiUrl, apiKey } = getApiConfig();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(apiKey ? { "X-Stockyari-API-Key": apiKey } : {}),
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
