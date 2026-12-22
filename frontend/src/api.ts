import { Capacitor, registerPlugin } from "@capacitor/core";
import { backendOrigin } from "./market";

interface SecureStoragePluginInterface {
  set(options: { key: string; value: string }): Promise<{ ok: boolean }>;
  get(options: { key: string }): Promise<{ value: string }>;
}

const SecureStorage = registerPlugin<SecureStoragePluginInterface>("SecureStorage");
const API_URL_STORAGE_KEY = "stockyari_api_url";
const API_KEY_STORAGE_KEY = "stockyari_api_key";

let _cachedApiKey = typeof localStorage !== "undefined" ? localStorage.getItem(API_KEY_STORAGE_KEY) || "" : "";
let _secureStorageReady = false;

export function isAndroidNative(): boolean {
  try {
    if (Capacitor.isNativePlatform()) return true;
  } catch {
    // ignore in non-browser tests
  }
  if (typeof window !== "undefined") {
    const origin = window.location?.origin || "";
    return origin === "capacitor://localhost" || (origin === "https://localhost" && !window.location?.port);
  }
  return false;
}

export async function initApiConfig(): Promise<{ apiUrl: string; apiKey: string }> {
  if (_secureStorageReady) return getApiConfig();
  _secureStorageReady = true;
  try {
    if (Capacitor.isNativePlatform()) {
      const res = await SecureStorage.get({ key: API_KEY_STORAGE_KEY });
      if (res?.value) {
        _cachedApiKey = res.value;
        if (typeof localStorage !== "undefined") {
          localStorage.removeItem(API_KEY_STORAGE_KEY);
        }
      } else if (typeof localStorage !== "undefined") {
        const legacy = localStorage.getItem(API_KEY_STORAGE_KEY) || "";
        if (legacy) {
          _cachedApiKey = legacy;
          await SecureStorage.set({ key: API_KEY_STORAGE_KEY, value: legacy });
          localStorage.removeItem(API_KEY_STORAGE_KEY);
        }
      }
    }
  } catch {
    // Fallback to in-memory / localStorage if plugin unavailable
  }
  return getApiConfig();
}

export function getApiConfig() {
  const saved = typeof localStorage !== "undefined" ? localStorage.getItem(API_URL_STORAGE_KEY) || "" : "";
  try {
    backendOrigin(saved);
  } catch {
    return { apiUrl: "", apiKey: _cachedApiKey };
  }
  return {
    apiUrl: saved.replace(/\/$/, ""),
    apiKey: _cachedApiKey || (typeof localStorage !== "undefined" ? localStorage.getItem(API_KEY_STORAGE_KEY) || "" : ""),
  };
}

export async function saveApiConfig(apiUrl: string, apiKey: string) {
  const normalizedUrl = backendOrigin(apiUrl);
  const trimmedKey = apiKey.trim();
  _cachedApiKey = trimmedKey;
  if (typeof localStorage !== "undefined") {
    localStorage.setItem(API_URL_STORAGE_KEY, normalizedUrl);
  }
  if (Capacitor.isNativePlatform()) {
    try {
      await SecureStorage.set({ key: API_KEY_STORAGE_KEY, value: trimmedKey });
    } catch {
      // Never write the key to unencrypted storage on a phone.
      throw new Error("Android Keystore could not store the API key. It works until you close the app.");
    }
    localStorage.removeItem(API_KEY_STORAGE_KEY);
    return;
  }
  if (typeof localStorage !== "undefined") {
    localStorage.setItem(API_KEY_STORAGE_KEY, trimmedKey);
  }
}

export async function apiFetch<T>(path: string, init: RequestInit = {}, timeoutMs = 10000): Promise<T> {
  const { apiUrl, apiKey } = getApiConfig();
  if (!apiUrl && isAndroidNative()) {
    throw new Error("Backend HTTPS URL not configured. Open Control → Connection Diagnostics to connect.");
  }
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(apiKey ? { "X-Stockyari-API-Key": apiKey } : {}),
    ...(init.headers as Record<string, string> | undefined),
  };
  const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
  try {
    const resp = await fetch(`${apiUrl}${path}`, {
      ...init,
      headers,
      signal: init.signal || controller?.signal,
    });
    const contentType = resp.headers.get("content-type") || "";
    if (!resp.ok) {
      let msg = `HTTP ${resp.status}`;
      if (contentType.includes("application/json")) {
        try {
          const err = await resp.json();
          msg = err.detail || msg;
        } catch {
          // ignore
        }
      }
      throw new Error(msg);
    }
    if (!contentType.includes("application/json")) {
      throw new Error("Unexpected non-JSON response from backend. Verify your Backend HTTPS URL.");
    }
    return (await resp.json()) as T;
  } catch (err: unknown) {
    if (err instanceof Error && err.name === "AbortError") {
      throw new Error(`Request timed out after ${Math.round(timeoutMs / 1000)}s`);
    }
    throw err;
  } finally {
    if (timer) clearTimeout(timer);
  }
}
