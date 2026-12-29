import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

// ---------------------------------------------------------------- routeur minimal (History API)
const listeners = new Set<() => void>();
export function navigate(to: string, replace = false) {
  if (to === location.pathname + location.search) return;
  if (replace) history.replaceState(null, "", to);
  else history.pushState(null, "", to);
  listeners.forEach((l) => l());
  window.scrollTo({ top: 0 });
}
window.addEventListener("popstate", () => listeners.forEach((l) => l()));
export function useLocation() {
  const path = useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => location.pathname + location.search,
  );
  const url = new URL(path, location.origin);
  return { path: url.pathname, query: url.searchParams };
}

// ---------------------------------------------------------------- chargement de données
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const fnRef = useRef(fn);
  fnRef.current = fn;
  const reload = useCallback(async () => {
    setLoading(true);
    try {
      setData(await fnRef.current());
      setError("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    void reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return { data, error, loading, reload, setData };
}

export function useInterval(fn: () => void, ms: number) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => {
    const id = setInterval(() => ref.current(), ms);
    return () => clearInterval(id);
  }, [ms]);
}

// ---------------------------------------------------------------- formats français
const TZ = "Europe/Paris";
export const fmt = {
  euros: (cents: number | null | undefined) =>
    ((cents ?? 0) / 100).toLocaleString("fr-FR", { style: "currency", currency: "EUR" }),
  time: (iso: string) => new Date(iso).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", timeZone: TZ }).replace(":", " h "),
  hm: (iso: string) => new Date(iso).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit", timeZone: TZ }),
  day: (iso: string) => new Date(iso.length === 10 ? iso + "T12:00:00" : iso).toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long", timeZone: TZ }),
  short: (iso: string) => new Date(iso.length === 10 ? iso + "T12:00:00" : iso).toLocaleDateString("fr-FR", { day: "2-digit", month: "2-digit", year: "numeric", timeZone: TZ }),
  dayShort: (iso: string) => new Date(iso.length === 10 ? iso + "T12:00:00" : iso).toLocaleDateString("fr-FR", { weekday: "short", day: "numeric", month: "short", timeZone: TZ }),
  dateTime: (iso: string) => `${fmt.dayShort(iso)} · ${fmt.hm(iso)}`,
  ago: (iso: string) => {
    const s = (Date.now() - new Date(iso).getTime()) / 1000;
    if (s < 60) return "à l'instant";
    if (s < 3600) return `il y a ${Math.round(s / 60)} min`;
    if (s < 86400) return `il y a ${Math.round(s / 3600)} h`;
    return fmt.short(iso);
  },
  age: (birth: string) => {
    if (!birth) return "";
    const b = new Date(birth);
    const n = new Date();
    let a = n.getFullYear() - b.getFullYear();
    if (n < new Date(n.getFullYear(), b.getMonth(), b.getDate())) a--;
    return `${a} ans`;
  },
  phone: (p: string) => (p?.startsWith("+33") ? "0" + p.slice(3).replace(/(\d)(?=(\d{2})+$)/g, "$1 ") : p ?? ""),
  name: (x: { first_name?: string | null; last_name?: string | null } | null | undefined) =>
    x ? `${x.first_name ?? ""} ${x.last_name ?? ""}`.trim() : "",
  initials: (x: { first_name?: string | null; last_name?: string | null }) => `${(x.first_name ?? "")[0] ?? ""}${(x.last_name ?? "")[0] ?? ""}`.toUpperCase(),
};

/** Date du jour au format AAAA-MM-JJ, à Paris. */
export function todayISO(d = new Date()) {
  return d.toLocaleDateString("sv-SE", { timeZone: TZ });
}
export function addDays(iso: string, n: number) {
  const d = new Date(iso + "T12:00:00");
  d.setDate(d.getDate() + n);
  return d.toLocaleDateString("sv-SE");
}
export function mondayOf(iso: string) {
  const d = new Date(iso + "T12:00:00");
  const wd = (d.getDay() + 6) % 7;
  return addDays(iso, -wd);
}
/** « 2026-12-22 » + « 09:30 » → chaîne locale envoyée au serveur (fuseau de Paris côté serveur). */
export function localISO(day: string, hm: string) {
  return `${day}T${hm}`;
}
export function minutesOfDay(iso: string) {
  const [h, m] = fmt.hm(iso).split(":").map(Number);
  return h * 60 + m;
}

export const STATUS_LABEL: Record<string, string> = {
  booked: "Prévu",
  confirmed: "Confirmé",
  arrived: "Arrivé",
  in_session: "En séance",
  done: "Terminé",
  no_show: "Absent",
  cancelled: "Annulé",
};
export const ROLE_LABEL: Record<string, string> = {
  titulaire: "Kiné titulaire",
  kine: "Kiné collaborateur",
  remplacant: "Kiné remplaçant",
  secretariat: "Secrétariat",
};
export const FLAG_LABEL: Record<string, string> = {
  vigilance: "Vigilance",
  nouveau: "Nouveau patient",
  fin_ordonnance: "Fin d'ordonnance",
  acces_direct_limite: "Accès direct : 8 séances max",
  impaye: "Impayé",
  ordonnance_manquante: "Ordonnance manquante",
};
