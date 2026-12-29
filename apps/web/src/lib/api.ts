import { client } from "@/client/client.gen";
import { AUTH_PUBLIC_ENDPOINTS, REFRESH_ENDPOINT } from "@/lib/constants";

const BASE_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

let inMemoryAccessToken: string | null = null;
let inFlightRefresh: Promise<string | null> | null = null;
let sessionExpiredHandler: (() => void) | null = null;

export function registerSessionExpiredHandler(handler: () => void): void {
  sessionExpiredHandler = handler;
}

export function getAccessToken(): string | null {
  return inMemoryAccessToken;
}

export function setAccessToken(accessToken: string | null): void {
  inMemoryAccessToken = accessToken;
}

export async function refreshSessionViaCookie(): Promise<string | null> {
  if (!inFlightRefresh) {
    inFlightRefresh = (async () => {
      try {
        const response = await globalThis.fetch(`${BASE_URL}${REFRESH_ENDPOINT}`, {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
        });
        if (!response.ok) {
          inMemoryAccessToken = null;
          sessionExpiredHandler?.();
          return null;
        }
        const payload = (await response.json()) as { access_token?: string };
        if (payload.access_token) {
          inMemoryAccessToken = payload.access_token;
          return payload.access_token;
        }
        inMemoryAccessToken = null;
        sessionExpiredHandler?.();
        return null;
      } catch {
        return null;
      } finally {
        inFlightRefresh = null;
      }
    })();
  }
  return inFlightRefresh;
}

const authFetch: typeof globalThis.fetch = async (input, init) => {
  const urlString =
    typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
  const isAuthPublicEndpoint = AUTH_PUBLIC_ENDPOINTS.some((endpoint) =>
    urlString.includes(endpoint)
  );

  const baseHeaders = init?.headers ?? (input instanceof Request ? input.headers : undefined);
  const headers = new Headers(baseHeaders);
  if (headers.get("content-type") === "null") {
    headers.delete("content-type");
  }
  if (!isAuthPublicEndpoint && inMemoryAccessToken && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${inMemoryAccessToken}`);
  }

  const retryInput = input instanceof Request ? input.clone() : input;
  const firstResponse = await globalThis.fetch(input, {
    ...init,
    credentials: "include",
    headers,
  });
  if (firstResponse.status !== 401 || isAuthPublicEndpoint) {
    return firstResponse;
  }

  const newAccessToken = await refreshSessionViaCookie();
  if (!newAccessToken) {
    return firstResponse;
  }

  const retryHeaders = new Headers(baseHeaders);
  if (retryHeaders.get("content-type") === "null") {
    retryHeaders.delete("content-type");
  }
  retryHeaders.set("Authorization", `Bearer ${newAccessToken}`);
  return globalThis.fetch(retryInput, {
    ...init,
    credentials: "include",
    headers: retryHeaders,
  });
};

client.setConfig({
  baseUrl: BASE_URL,
  fetch: authFetch,
});

export { client };
export * from "@/client/sdk.gen";
export * from "@/client/types.gen";
export * from "@/client/zod.gen";
