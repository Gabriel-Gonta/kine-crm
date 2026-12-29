import { createContext, useContext, useEffect, useId, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from "react";
import { ICONS } from "./iconData";
import { navigate } from "../lib/util";

// ---------------------------------------------------------------- icônes (dessinées pour le cabinet, point argile en signature)
export function Icon({ name, size = 20, color = "currentColor", accent = "#C4532F", title }: { name: string; size?: number; color?: string; accent?: string | null; title?: string }) {
  const g = ICONS[name];
  if (!g) return null;
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" role={title ? "img" : undefined} aria-hidden={title ? undefined : true} aria-label={title} className="icon">
      {g.p.map((d, i) => (
        <path key={i} d={d} stroke={color} strokeWidth={1.6} strokeLinecap="round" strokeLinejoin="round" />
      ))}
      {g.c?.map((c, i) => <circle key={"c" + i} cx={c[0]} cy={c[1]} r={c[2]} stroke={color} strokeWidth={1.6} />)}
      {g.f?.map((c, i) => <circle key={"f" + i} cx={c[0]} cy={c[1]} r={0.95} fill={color} />)}
      {g.d && accent ? <circle cx={g.d[0]} cy={g.d[1]} r={2.1} fill={accent} /> : null}
    </svg>
  );
}

// ---------------------------------------------------------------- boutons et liens
type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "ghost" | "dark" | "danger" | "soft"; icon?: string; small?: boolean; busy?: boolean };
export function Button({ variant = "ghost", icon, small, busy, children, className = "", ...rest }: BtnProps) {
  const inverse = variant === "primary" || variant === "dark" || variant === "danger";
  return (
    <button className={`btn btn-${variant} ${small ? "btn-sm" : ""} ${className}`} disabled={busy || rest.disabled} {...rest}>
      {icon ? <Icon name={icon} size={small ? 16 : 18} accent={inverse ? "#F6D9D2" : "#C4532F"} /> : null}
      {busy ? "Un instant…" : children}
    </button>
  );
}

export function Link({ to, children, className = "", ...rest }: { to: string; children: ReactNode; className?: string; "aria-current"?: "page" | undefined; title?: string }) {
  return (
    <a
      href={to}
      className={className}
      onClick={(e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
        e.preventDefault();
        navigate(to);
      }}
      {...rest}
    >
      {children}
    </a>
  );
}

// ---------------------------------------------------------------- blocs
export function Card({ title, actions, children, className = "", dark, pad = true }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; dark?: boolean; pad?: boolean }) {
  return (
    <section className={`card ${dark ? "card-dark" : ""} ${pad ? "" : "card-flush"} ${className}`}>
      {title || actions ? (
        <header className="card-head">
          {title ? <h2>{title}</h2> : <span />}
          {actions ? <div className="row gap-s">{actions}</div> : null}
        </header>
      ) : null}
      {children}
    </section>
  );
}

export function PageHead({ kicker, title, actions }: { kicker?: ReactNode; title: ReactNode; actions?: ReactNode }) {
  return (
    <header className="page-head">
      <div className="col gap-xs">
        {kicker ? <span className="muted">{kicker}</span> : null}
        <h1>{title}</h1>
      </div>
      {actions ? <div className="row gap-s wrap">{actions}</div> : null}
    </header>
  );
}

export function Badge({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "clay" | "sage" | "ochre" | "alert" | "ink" }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

export function Empty({ icon = "valider", title, children }: { icon?: string; title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <Icon name={icon} size={34} />
      <strong>{title}</strong>
      {children ? <span className="muted">{children}</span> : null}
    </div>
  );
}

export function Loading({ label = "Chargement…" }: { label?: string }) {
  return (
    <div className="loading" role="status">
      <span className="skeleton" />
      <span className="skeleton" style={{ width: "70%" }} />
      <span className="sr-only">{label}</span>
    </div>
  );
}

export function ErrorBox({ error, onRetry }: { error: string; onRetry?: () => void }) {
  if (!error) return null;
  return (
    <div className="error-box" role="alert">
      <Icon name="alerte" size={18} accent="#B3261E" />
      <span>{error}</span>
      {onRetry ? <Button small onClick={onRetry}>Réessayer</Button> : null}
    </div>
  );
}

export function Stat({ label, value, hint, tone }: { label: string; value: ReactNode; hint?: ReactNode; tone?: "clay" | "sage" | "alert" }) {
  return (
    <div className={`stat ${tone ? "stat-" + tone : ""}`}>
      <span className="muted small">{label}</span>
      <strong>{value}</strong>
      {hint ? <span className="small muted">{hint}</span> : null}
    </div>
  );
}

export function Avatar({ person, color }: { person: { first_name?: string | null; last_name?: string | null }; color?: string }) {
  return (
    <span className="avatar" style={color ? { background: color, color: "#FFFDF9" } : undefined}>
      {`${(person.first_name ?? "")[0] ?? ""}${(person.last_name ?? "")[0] ?? ""}`.toUpperCase()}
    </span>
  );
}

// ---------------------------------------------------------------- formulaires
export function Field({ label, hint, children, error }: { label: string; hint?: ReactNode; children: ReactNode; error?: string }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
      {hint ? <span className="field-hint">{hint}</span> : null}
      {error ? <span className="field-error">{error}</span> : null}
    </label>
  );
}

export function Tabs<T extends string>({ value, onChange, items }: { value: T; onChange: (v: T) => void; items: { id: T; label: ReactNode; count?: number }[] }) {
  return (
    <div className="tabs" role="tablist">
      {items.map((it) => (
        <button key={it.id} role="tab" aria-selected={value === it.id} className="tab" onClick={() => onChange(it.id)}>
          {it.label}
          {it.count ? <span className="tab-count">{it.count}</span> : null}
        </button>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- fenêtres
export function Modal({ title, onClose, children, footer, wide }: { title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const d = ref.current;
    d?.showModal();
    return () => d?.close();
  }, []);
  return (
    <dialog ref={ref} className={`modal ${wide ? "modal-wide" : ""}`} aria-labelledby={id} onCancel={(e) => { e.preventDefault(); onClose(); }}>
      <header className="modal-head">
        <h2 id={id}>{title}</h2>
        <button className="icon-btn" onClick={onClose} aria-label="Fermer">✕</button>
      </header>
      <div className="modal-body">{children}</div>
      {footer ? <footer className="modal-foot">{footer}</footer> : null}
    </dialog>
  );
}

// ---------------------------------------------------------------- notifications éphémères
type Toast = { id: number; text: string; tone: "ok" | "error" };
const ToastCtx = createContext<(text: string, tone?: "ok" | "error") => void>(() => {});
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([]);
  const push = (text: string, tone: "ok" | "error" = "ok") => {
    const id = Date.now() + Math.random();
    setItems((x) => [...x, { id, text, tone }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), tone === "error" ? 6000 : 3500);
  };
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" aria-live="polite">
        {items.map((t) => (
          <div key={t.id} className={`toast toast-${t.tone}`}>
            <Icon name={t.tone === "ok" ? "valider" : "alerte"} size={18} color="#FFFDF9" accent={t.tone === "ok" ? "#7FB89E" : "#F6D9D2"} />
            {t.text}
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}
export const useToast = () => useContext(ToastCtx);

/** Exécute une action, affiche le résultat, renvoie true si succès. */
export function useAction() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  async function run<T>(fn: () => Promise<T>, ok?: string): Promise<T | undefined> {
    setBusy(true);
    try {
      const r = await fn();
      if (ok) toast(ok);
      return r;
    } catch (e) {
      toast((e as Error).message, "error");
      return undefined;
    } finally {
      setBusy(false);
    }
  }
  return { busy, run };
}

/** Échelle 0–10 pour la douleur (EVA), utilisable au doigt. */
export function PainScale({ value, onChange, label }: { value: number | null; onChange: (v: number) => void; label: string }) {
  return (
    <fieldset className="pain">
      <legend>{label}</legend>
      <div className="pain-row">
        {Array.from({ length: 11 }, (_, i) => (
          <button type="button" key={i} aria-pressed={value === i} className={`pain-dot pain-${i <= 3 ? "low" : i <= 6 ? "mid" : "high"}`} onClick={() => onChange(i)}>
            {i}
          </button>
        ))}
      </div>
    </fieldset>
  );
}

/** Petit graphique en ligne (douleur, chiffre d'affaires…). */
export function Spark({ values, max, height = 60, color = "#B4472A", labels }: { values: (number | null)[]; max?: number; height?: number; color?: string; labels?: string[] }) {
  const pts = values.map((v, i) => ({ v, i })).filter((p) => p.v !== null) as { v: number; i: number }[];
  if (pts.length < 2) return <span className="muted small">Pas encore assez de points.</span>;
  const m = max ?? Math.max(...pts.map((p) => p.v), 1);
  const w = 300;
  const x = (i: number) => (i / Math.max(values.length - 1, 1)) * (w - 12) + 6;
  const y = (v: number) => height - 6 - (v / m) * (height - 14);
  const d = pts.map((p, k) => `${k ? "L" : "M"}${x(p.i).toFixed(1)} ${y(p.v).toFixed(1)}`).join(" ");
  const last = pts[pts.length - 1];
  return (
    <svg viewBox={`0 0 ${w} ${height}`} className="spark" role="img" aria-label={labels ? labels.map((l, i) => `${l} : ${values[i] ?? "—"}`).join(", ") : undefined}>
      <path d={d} stroke={color} strokeWidth={2.2} fill="none" strokeLinecap="round" strokeLinejoin="round" />
      {pts.map((p) => <circle key={p.i} cx={x(p.i)} cy={y(p.v)} r={2.6} fill="#FFFDF9" stroke={color} strokeWidth={1.6} />)}
      <circle cx={x(last.i)} cy={y(last.v)} r={4.5} fill="#C4532F" />
    </svg>
  );
}

export function Bars({ items, format = (v: number) => String(v) }: { items: { label: string; value: number; color?: string }[]; format?: (v: number) => string }) {
  const max = Math.max(...items.map((i) => i.value), 1);
  return (
    <div className="bars">
      {items.map((it) => (
        <div className="bar-row" key={it.label}>
          <span className="bar-label">{it.label}</span>
          <span className="bar-track">
            <span className="bar-fill" style={{ width: `${(100 * it.value) / max}%`, background: it.color ?? "#2E5A4C" }} />
          </span>
          <span className="bar-value mono">{format(it.value)}</span>
        </div>
      ))}
    </div>
  );
}

export function Confirm({ text, onYes, onClose, danger, yes = "Confirmer" }: { text: ReactNode; onYes: () => void; onClose: () => void; danger?: boolean; yes?: string }) {
  return (
    <Modal title="Confirmer" onClose={onClose} footer={<><Button onClick={onClose}>Annuler</Button><Button variant={danger ? "danger" : "primary"} onClick={() => { onYes(); onClose(); }}>{yes}</Button></>}>
      <p>{text}</p>
    </Modal>
  );
}

// ---------------------------------------------------------------- pagination (10 lignes par page partout)
export const PAGE_SIZE = 10;

export function pageList(cur: number, n: number): (number | "…")[] {
  if (n <= 7) return Array.from({ length: n }, (_, i) => i);
  const out: (number | "…")[] = [0];
  const a = Math.max(1, cur - 1), b = Math.min(n - 2, cur + 1);
  if (a > 1) out.push("…");
  for (let i = a; i <= b; i++) out.push(i);
  if (b < n - 2) out.push("…");
  out.push(n - 1);
  return out;
}

export function Pager({ page, total, size = PAGE_SIZE, onPage }: { page: number; total: number; size?: number; onPage: (p: number) => void }) {
  const n = Math.ceil(total / size);
  if (n <= 1) return null;
  return (
    <nav className="pager" aria-label="Pagination">
      <span className="pager-info">{page * size + 1}–{Math.min((page + 1) * size, total)} <span className="muted">sur {total}</span></span>
      <span className="pager-btns">
        <button type="button" className="pager-btn" disabled={page === 0} onClick={() => onPage(page - 1)} aria-label="Page précédente">‹</button>
        {pageList(page, n).map((p, i) => p === "…"
          ? <span key={`e${i}`} className="pager-gap">…</span>
          : <button key={p} type="button" className="pager-btn" aria-current={p === page ? "page" : undefined} onClick={() => onPage(p)}>{p + 1}</button>)}
        <button type="button" className="pager-btn" disabled={page >= n - 1} onClick={() => onPage(page + 1)} aria-label="Page suivante">›</button>
      </span>
    </nav>
  );
}

/* Découpe une liste déjà chargée en pages de 10. `table` : la pagination se met dans une ligne du tableau. */
export function Paged<T>({ items, size = PAGE_SIZE, table, children }: { items: T[] | null | undefined; size?: number; table?: boolean; children: (page: T[]) => ReactNode }) {
  const list = items ?? [];
  const [page, setPage] = useState(0);
  const len = list.length;
  useEffect(() => { setPage(0); }, [len]); // nouvelle recherche ou nouveau filtre : retour à la première page
  const n = Math.max(1, Math.ceil(list.length / size));
  const cur = Math.min(page, n - 1);
  const rows = children(list.slice(cur * size, cur * size + size));
  const pager = <Pager page={cur} total={list.length} size={size} onPage={setPage} />;
  if (list.length <= size) return <>{rows}</>;
  return table
    ? <>{rows}<tr className="pager-row"><td colSpan={99}>{pager}</td></tr></>
    : <>{rows}{pager}</>;
}
