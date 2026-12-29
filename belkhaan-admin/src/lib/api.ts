/// <reference types="vite/client" />
// Client de l'API du CRM. Session par cookie HttpOnly (jamais de jeton dans le navigateur),
// jeton anti-CSRF gardé en mémoire uniquement et renvoyé dans un en-tête.

const BASE = (import.meta.env.VITE_API_BASE ?? "") + "/admin/api/v2";

let csrf = "";
export function setCsrf(v: string) {
  csrf = v;
}

export class ApiError extends Error {
  status: number;
  data: unknown;
  constructor(status: number, message: string, data: unknown) {
    super(message);
    this.status = status;
    this.data = data;
  }
}

type Listener = () => void;
const unauthorizedListeners = new Set<Listener>();
export function onUnauthorized(fn: Listener) {
  unauthorizedListeners.add(fn);
  return () => { unauthorizedListeners.delete(fn); };
}

async function request<T>(method: string, path: string, body?: unknown, opts: { form?: FormData; portal?: boolean } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  let payload: BodyInit | undefined;
  if (opts.form) payload = opts.form;
  else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  if (method !== "GET") {
    if (opts.portal) headers["X-Requested-With"] = "belkhaan";
    else if (csrf) headers["X-CSRF-Token"] = csrf;
  }
  let res: Response;
  try {
    res = await fetch(BASE + path, { method, headers, body: payload, credentials: "include" });
  } catch {
    throw new ApiError(0, "Connexion au serveur impossible. Vérifiez Internet.", null);
  }
  const ct = res.headers.get("content-type") ?? "";
  const data = ct.includes("application/json") ? await res.json().catch(() => null) : await res.text();
  if (!res.ok) {
    if (res.status === 401 && !opts.portal && !path.startsWith("/auth/login") && !path.startsWith("/auth/mfa"))
      unauthorizedListeners.forEach((f) => f());
    const detail = (data as { detail?: unknown })?.detail;
    let msg = "Une erreur est survenue.";
    if (typeof detail === "string") msg = detail;
    else if (detail && typeof detail === "object" && "message" in detail) msg = String((detail as { message: string }).message);
    const fields = (data as { fields?: { field: string; message: string }[] })?.fields;
    if (fields?.length) msg += " " + fields.map((f) => f.field).filter(Boolean).join(", ");
    throw new ApiError(res.status, msg, detail ?? data);
  }
  return data as T;
}

export const api = {
  get: <T,>(p: string, params?: Record<string, string | number | boolean | undefined | null>) => {
    const q = params
      ? "?" + Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`).join("&")
      : "";
    return request<T>("GET", p + (q === "?" ? "" : q));
  },
  post: <T,>(p: string, body?: unknown) => request<T>("POST", p, body ?? {}),
  put: <T,>(p: string, body?: unknown) => request<T>("PUT", p, body ?? {}),
  patch: <T,>(p: string, body?: unknown) => request<T>("PATCH", p, body ?? {}),
  del: <T,>(p: string) => request<T>("DELETE", p),
  upload: <T,>(p: string, form: FormData) => request<T>("POST", p, undefined, { form }),
  url: (p: string) => BASE + p,
};

export const portalApi = {
  get: <T,>(p: string, params?: Record<string, string>) =>
    request<T>("GET", "/portal" + p + (params ? "?" + new URLSearchParams(params).toString() : ""), undefined, { portal: true }),
  post: <T,>(p: string, body?: unknown) => request<T>("POST", "/portal" + p, body ?? {}, { portal: true }),
  upload: <T,>(p: string, form: FormData) => request<T>("POST", "/portal" + p, undefined, { form, portal: true }),
  del: <T,>(p: string) => request<T>("DELETE", "/portal" + p, undefined, { portal: true }),
  url: (p: string) => BASE + "/portal" + p,
};

export const publicApi = {
  get: <T,>(p: string) => request<T>("GET", p, undefined, { portal: true }),
};
