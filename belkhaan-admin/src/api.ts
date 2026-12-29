/// <reference types="vite/client" />

const API_BASE = import.meta.env.VITE_API_BASE ?? "";

const TOKEN_KEY = "belkhaan_admin_token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Content-Type", "application/json");
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (res.status === 401) {
    const isLogin = path.includes("/admin/api/login");
    if (!isLogin) {
      setToken(null);
      throw new Error("Session expirée — reconnectez-vous.");
    }
    let detail = "Mot de passe incorrect.";
    try {
      const j = await res.json();
      if (typeof j.detail === "string" && j.detail.trim()) detail = j.detail;
    } catch {
      /* ignore */
    }
    throw new Error(detail === "identifiants invalides" ? "Mot de passe incorrect." : detail);
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = j.detail || detail;
    } catch {
      /* ignore */
    }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return res.json() as Promise<T>;
}

export type MessageItem = {
  id: string;
  label: string;
  category: string;
  description: string;
  placeholders: string[];
  content: string;
  exists: boolean;
  example_patient?: string;
  example_context?: string;
  example_placeholder_values?: Record<string, string>;
};

export type ReplyVariant = {
  id: string;
  text: string;
};

export type UseCaseItem = {
  id: string;
  label: string;
  category: string;
  description: string;
  builtin: boolean;
  enabled: boolean;
  trigger: "inbound" | "system" | string;
  priority: number;
  keywords: string[];
  example_patient?: string;
  example_context?: string;
  example_placeholder_values?: Record<string, string>;
  placeholders?: string[];
  replies: ReplyVariant[];
};

export type FieldSchema = { key: string; label: string; type: string };

export type EscalationItem = {
  patient_phone: string;
  patient_name?: string;
  appointment_date?: string;
  appointment_time?: string;
  last_inbound_at?: string;
  updated_at?: string;
};

export type ConversationMessage = {
  id: number;
  timestamp: string;
  event_type: string;
  detail: string;
  channel: string;
  role: "patient" | "admin" | "bot";
};

export const adminApi = {
  login: (password: string) =>
    api<{ token: string; username: string }>("/admin/api/login", {
      method: "POST",
      body: JSON.stringify({ username: "admin", password }),
    }),
  me: () => api<{ ok: boolean; username: string }>("/admin/api/me"),
  useCases: () => api<{ use_cases: UseCaseItem[] }>("/admin/api/use-cases"),
  createUseCase: (body: {
    label: string;
    keywords: string[];
    reply: string;
    category?: string;
    description?: string;
    example_patient?: string;
  }) =>
    api<{ ok: boolean; use_case: UseCaseItem }>("/admin/api/use-cases", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  saveUseCase: (
    id: string,
    body: Partial<{
      label: string;
      category: string;
      description: string;
      enabled: boolean;
      priority: number;
      keywords: string[];
      example_patient: string;
      example_context: string;
      replies: ReplyVariant[];
    }>,
  ) =>
    api<{ ok: boolean; use_case: UseCaseItem }>(`/admin/api/use-cases/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  deleteUseCase: (id: string) =>
    api<{ ok: boolean }>(`/admin/api/use-cases/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  messages: () => api<{ messages: MessageItem[] }>("/admin/api/messages"),
  saveMessage: (id: string, content: string) =>
    api<{ ok: boolean }>(`/admin/api/messages/${encodeURIComponent(id)}`, {
      method: "PUT",
      body: JSON.stringify({ content }),
    }),
  cabinet: () =>
    api<{ fields_schema: FieldSchema[]; values: Record<string, string> }>("/admin/api/cabinet"),
  saveCabinet: (fields: Record<string, string>) =>
    api<{ ok: boolean }>("/admin/api/cabinet", {
      method: "PUT",
      body: JSON.stringify({ fields }),
    }),
  escalations: () =>
    api<{ escalations: EscalationItem[]; count: number }>("/admin/api/escalations"),
  escalation: (phone: string) =>
    api<{
      patient_phone: string;
      patient_name: string;
      appointment_date: string;
      appointment_time: string;
      escalade_active: boolean;
      messages: ConversationMessage[];
    }>(`/admin/api/escalations/${encodeURIComponent(phone.replace(/^\+/, ""))}`),
  replyEscalation: (phone: string, message: string) =>
    api<{ ok: boolean }>(`/admin/api/escalations/${encodeURIComponent(phone.replace(/^\+/, ""))}/reply`, {
      method: "POST",
      body: JSON.stringify({ message }),
    }),
  closeEscalation: (phone: string) =>
    api<{ ok: boolean }>(`/admin/api/escalations/${encodeURIComponent(phone.replace(/^\+/, ""))}/close`, {
      method: "POST",
      body: JSON.stringify({}),
    }),
  sendRdv: (body: {
    patient_phone: string;
    patient_name?: string;
    patient_email?: string;
    appointment_date?: string;
    appointment_time?: string;
    appointment_id?: string;
    send_whatsapp?: boolean;
  }) =>
    api<{
      ok: boolean;
      processed: boolean;
      reason: string;
      action: string | null;
      appointment_id: string | null;
    }>("/admin/api/rdv", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  doctolibPro: () =>
    api<{ email: string; configured: boolean; password_set: boolean }>("/admin/api/doctolib-pro"),
  saveDoctolibPro: (email: string, password: string) =>
    api<{ ok: boolean; configured: boolean }>("/admin/api/doctolib-pro", {
      method: "PUT",
      body: JSON.stringify({ email, password }),
    }),
  agenda: (dateFrom: string, dateTo: string) =>
    api<{
      date_from: string;
      date_to: string;
      slots: AgendaSlot[];
      session: { connected: boolean; cache_updated_at?: string; cache_error?: string; error?: string };
      cache_updated_at: string;
      live_error: string;
    }>(`/admin/api/agenda?date_from=${encodeURIComponent(dateFrom)}&date_to=${encodeURIComponent(dateTo)}`),
  refreshAgenda: () =>
    api<{ ok: boolean; updated_at: string; events: number; session: { connected: boolean } }>(
      "/admin/api/agenda/refresh",
      { method: "POST", body: JSON.stringify({}) },
    ),
  doctolibSession: () =>
    api<{ connected: boolean; cache_updated_at?: string; cache_error?: string; error?: string }>(
      "/admin/api/doctolib-session",
    ),
};

export type AgendaSlot = {
  appointment_date: string;
  appointment_time: string;
  label: string;
  patient_phone: string;
  whatsapp_sent: boolean;
  cancelled: boolean;
  cancel_whatsapp_sent: boolean;
  first_seen_at: string;
  source: string;
};
