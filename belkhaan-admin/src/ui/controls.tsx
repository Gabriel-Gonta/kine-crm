/* Contrôles de formulaire maison : aucune liste, calendrier ou sélecteur natif du navigateur.
   Même API que les éléments HTML qu'ils remplacent (value + onChange(e) avec e.target.value),
   pour que les écrans existants n'aient qu'à changer de balise. */
import {
  Children, Fragment, isValidElement, useEffect, useId, useLayoutEffect, useMemo, useRef, useState,
  type CSSProperties, type KeyboardEvent, type ReactElement, type ReactNode,
} from "react";
import { createPortal } from "react-dom";

type ChangeEvt = { target: { value: string }; currentTarget: { value: string } };
const evt = (value: string): ChangeEvt => ({ target: { value }, currentTarget: { value } });
const cx = (...c: (string | false | undefined | null)[]) => c.filter(Boolean).join(" ");

// ---------------------------------------------------------------- fenêtre flottante
function Pop({ anchor, open, onClose, children, minWidth, label }: {
  anchor: HTMLElement | null; open: boolean; onClose: () => void; children: ReactNode; minWidth?: number; label?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<CSSProperties>({ visibility: "hidden" });
  const level = useRef(0);
  useLayoutEffect(() => {
    if (!open || !anchor) return;
    const place = () => {
      const r = anchor.getBoundingClientRect();
      const h = ref.current?.offsetHeight ?? 300;
      const w = Math.max(r.width, minWidth ?? 0);
      const below = window.innerHeight - r.bottom - 8;
      const top = below >= h || below >= r.top ? r.bottom + 6 : Math.max(8, r.top - h - 6);
      const left = Math.min(Math.max(8, r.left), window.innerWidth - w - 8);
      setPos({ top, left, width: w });
    };
    place();
    const raf = requestAnimationFrame(place);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => { cancelAnimationFrame(raf); window.removeEventListener("resize", place); window.removeEventListener("scroll", place, true); };
  }, [open, anchor, minWidth]);
  useEffect(() => {
    if (!open) return;
    level.current = document.querySelectorAll(".pop").length; // les fenêtres ouvertes depuis celle-ci sont « au-dessus »
    if (ref.current) ref.current.dataset.level = String(level.current);
    const above = (el: Element | null) => !!el && Number((el as HTMLElement).dataset.level ?? -1) > level.current;
    const down = (e: PointerEvent) => {
      const t = e.target as Element;
      if (ref.current?.contains(t) || anchor?.contains(t) || above(t.closest?.(".pop"))) return;
      onClose();
    };
    const key = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "Escape" || [...document.querySelectorAll(".pop")].some(above)) return;
      e.stopPropagation(); e.preventDefault(); onClose(); anchor?.focus();
    };
    document.addEventListener("pointerdown", down, true);
    document.addEventListener("keydown", key, true);
    return () => { document.removeEventListener("pointerdown", down, true); document.removeEventListener("keydown", key, true); };
  }, [open, anchor, onClose]);
  if (!open || !anchor) return null;
  // Dans une fenêtre modale, on reste dedans (sinon la fenêtre passerait par-dessus).
  const host = (anchor.closest("dialog") as HTMLElement | null) ?? document.body;
  return createPortal(
    <div ref={ref} className="pop" data-level={level.current} style={pos} role="dialog" aria-label={label} onClick={(e) => e.stopPropagation()}
      onMouseDown={(e) => { if (!(e.target as HTMLElement).closest("input, textarea")) e.preventDefault(); /* garder le focus : sinon la page défile et la fenêtre bouge sous le doigt */ }}>{children}</div>,
    host,
  );
}

const Chevron = () => (
  <svg className="ctl-chev" width="16" height="16" viewBox="0 0 16 16" aria-hidden><path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" /></svg>
);
const CalIcon = () => (
  <svg className="ctl-chev" width="16" height="16" viewBox="0 0 16 16" aria-hidden><rect x="2" y="3" width="12" height="11" rx="2.5" fill="none" stroke="currentColor" strokeWidth="1.5" /><path d="M2 6.5h12M5.5 1.5v3M10.5 1.5v3" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" /><circle cx="11" cy="10.5" r="1.3" fill="#C4532F" /></svg>
);
const ClockIcon = () => (
  <svg className="ctl-chev" width="16" height="16" viewBox="0 0 16 16" aria-hidden><circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="1.5" /><path d="M8 4.5V8l2.4 1.6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" fill="none" /></svg>
);

type Common = { className?: string; style?: CSSProperties; disabled?: boolean; required?: boolean; id?: string; name?: string; "aria-label"?: string; title?: string };

// ---------------------------------------------------------------- liste déroulante
type Opt = { value: string; label: string; disabled?: boolean };
function textOf(n: ReactNode): string {
  if (n === null || n === undefined || typeof n === "boolean") return "";
  if (typeof n === "string" || typeof n === "number") return String(n);
  if (Array.isArray(n)) return n.map(textOf).join("");
  if (isValidElement(n)) return textOf((n.props as { children?: ReactNode }).children);
  return "";
}
function readOptions(children: ReactNode, out: Opt[] = []): Opt[] {
  Children.forEach(children, (c) => {
    if (!isValidElement(c)) return;
    const el = c as ReactElement<{ children?: ReactNode; value?: string | number; disabled?: boolean }>;
    if (el.type === Fragment || el.type === "optgroup") readOptions(el.props.children, out);
    else if (el.type === "option") {
      const label = textOf(el.props.children);
      out.push({ value: el.props.value !== undefined ? String(el.props.value) : label, label, disabled: el.props.disabled });
    }
  });
  return out;
}

export function Select({ value, onChange, children, className, style, disabled, id, "aria-label": ariaLabel, title }: Common & {
  value?: string | number; onChange?: (e: ChangeEvt) => void; children?: ReactNode;
}) {
  const opts = useMemo(() => readOptions(children), [children]);
  const v = value === undefined || value === null ? "" : String(value);
  const current = opts.find((o) => o.value === v) ?? (v === "" ? undefined : { value: v, label: v });
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const btn = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const typed = useRef({ text: "", at: 0 });
  const lid = useId();

  const show = () => {
    if (disabled) return;
    setActive(Math.max(0, opts.findIndex((o) => o.value === v)));
    setOpen(true);
  };
  const pick = (o: Opt) => {
    if (o.disabled) return;
    setOpen(false);
    btn.current?.focus();
    if (o.value !== v) onChange?.(evt(o.value));
  };
  useEffect(() => {
    if (open) list.current?.querySelector<HTMLElement>(`[data-i="${active}"]`)?.scrollIntoView?.({ block: "nearest" });
  }, [open, active]);

  const move = (d: number) => {
    let i = active;
    for (let n = 0; n < opts.length; n++) {
      i = (i + d + opts.length) % opts.length;
      if (!opts[i].disabled) break;
    }
    setActive(i);
  };
  const onKey = (e: KeyboardEvent) => {
    if (disabled) return;
    if (!open) {
      if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key)) { e.preventDefault(); show(); }
      return;
    }
    if (e.key === "ArrowDown") { e.preventDefault(); move(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); move(-1); }
    else if (e.key === "Home") { e.preventDefault(); setActive(0); }
    else if (e.key === "End") { e.preventDefault(); setActive(opts.length - 1); }
    else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); if (opts[active]) pick(opts[active]); }
    else if (e.key === "Tab") setOpen(false);
    else if (e.key.length === 1) {
      const now = Date.now();
      typed.current = { text: (now - typed.current.at < 700 ? typed.current.text : "") + e.key.toLowerCase(), at: now };
      const norm = (s: string) => s.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
      const i = opts.findIndex((o) => norm(o.label).startsWith(norm(typed.current.text)));
      if (i >= 0) setActive(i);
    }
  };

  return (
    <>
      <button ref={btn} type="button" id={id} title={title} className={cx("input ctl", className)} style={style} disabled={disabled}
        role="combobox" aria-haspopup="listbox" aria-expanded={open} aria-controls={lid} aria-label={ariaLabel}
        onClick={(e) => { e.preventDefault(); if (open) setOpen(false); else show(); }} onKeyDown={onKey}>
        <span className={cx("ctl-value", !current && "ctl-empty")}>{current?.label || "—"}</span>
        <Chevron />
      </button>
      <Pop anchor={btn.current} open={open} onClose={() => setOpen(false)} label={ariaLabel}>
        <div ref={list} id={lid} role="listbox" className="sel-list" aria-label={ariaLabel}>
          {opts.map((o, i) => (
            <div key={`${o.value}-${i}`} data-i={i} role="option" aria-selected={o.value === v} aria-disabled={o.disabled || undefined}
              className={cx("sel-opt", i === active && "is-active", o.value === v && "is-sel", o.disabled && "is-off")}
              onPointerEnter={() => setActive(i)} onClick={() => pick(o)}>
              <span>{o.label || "—"}</span>
              {o.value === v ? <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden><path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /></svg> : null}
            </div>
          ))}
        </div>
      </Pop>
    </>
  );
}

// ---------------------------------------------------------------- dates
const MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];
const pad = (n: number) => String(n).padStart(2, "0");
const iso = (y: number, m: number, d: number) => `${y}-${pad(m + 1)}-${pad(d)}`;
const todayIso = () => { const t = new Date(); return iso(t.getFullYear(), t.getMonth(), t.getDate()); };
function parseIso(s: string): [number, number, number] | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || "");
  return m ? [Number(m[1]), Number(m[2]) - 1, Number(m[3])] : null;
}
function longDate(s: string) {
  const p = parseIso(s);
  if (!p) return "";
  const d = new Date(p[0], p[1], p[2]);
  return d.toLocaleDateString("fr-FR", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
}

function Calendar({ value, min, max, onPick }: { value: string; min?: string; max?: string; onPick: (v: string) => void }) {
  const sel = parseIso(value);
  const t = parseIso(todayIso())!;
  const [view, setView] = useState<[number, number]>(sel ? [sel[0], sel[1]] : [t[0], t[1]]);
  const [y, m] = view;
  const first = (new Date(y, m, 1).getDay() + 6) % 7; // lundi = 0
  const days = new Date(y, m + 1, 0).getDate();
  const cells: (number | null)[] = [...Array(first).fill(null), ...Array.from({ length: days }, (_, i) => i + 1)];
  while (cells.length % 7) cells.push(null);
  const shift = (d: number) => setView(([yy, mm]) => { const x = new Date(yy, mm + d, 1); return [x.getFullYear(), x.getMonth()]; });
  const years = Array.from({ length: 121 }, (_, i) => t[0] + 5 - i);
  return (
    <div className="dp">
      <div className="dp-head">
        <button type="button" className="dp-nav" onClick={() => shift(-1)} aria-label="Mois précédent">‹</button>
        <span className="dp-title">
          <Select value={m} onChange={(e) => setView([y, Number(e.target.value)])} aria-label="Mois" className="dp-sel">
            {MONTHS.map((n, i) => <option key={n} value={i}>{n}</option>)}
          </Select>
          <Select value={y} onChange={(e) => setView([Number(e.target.value), m])} aria-label="Année" className="dp-sel">
            {years.map((n) => <option key={n} value={n}>{n}</option>)}
          </Select>
        </span>
        <button type="button" className="dp-nav" onClick={() => shift(1)} aria-label="Mois suivant">›</button>
      </div>
      <div className="dp-grid" role="grid">
        {["lu", "ma", "me", "je", "ve", "sa", "di"].map((d) => <span key={d} className="dp-dow">{d}</span>)}
        {cells.map((d, i) => {
          if (!d) return <span key={i} />;
          const v = iso(y, m, d);
          const off = (min && v < min) || (max && v > max);
          return (
            <button key={i} type="button" disabled={!!off} onClick={() => onPick(v)}
              className={cx("dp-day", v === value && "is-sel", v === todayIso() && "is-today", i % 7 >= 5 && "is-we")}>{d}</button>
          );
        })}
      </div>
    </div>
  );
}

export function DateInput({ value, onChange, min, max, className, style, disabled, required, id, "aria-label": ariaLabel }: Common & {
  value?: string; onChange?: (e: ChangeEvt) => void; min?: string; max?: string;
}) {
  const [open, setOpen] = useState(false);
  const btn = useRef<HTMLButtonElement>(null);
  const v = value ?? "";
  const set = (x: string) => { setOpen(false); btn.current?.focus(); if (x !== v) onChange?.(evt(x)); };
  return (
    <>
      <button ref={btn} type="button" id={id} className={cx("input ctl", className)} style={style} disabled={disabled} aria-label={ariaLabel}
        aria-haspopup="dialog" aria-expanded={open} onClick={(e) => { e.preventDefault(); setOpen(!open); }}
        onKeyDown={(e) => { if (e.key === "ArrowDown") { e.preventDefault(); setOpen(true); } }}>
        <span className={cx("ctl-value", !v && "ctl-empty")}>{v ? longDate(v) : "Choisir une date"}</span>
        <CalIcon />
      </button>
      <Pop anchor={btn.current} open={open} onClose={() => setOpen(false)} minWidth={300} label="Calendrier">
        <Calendar value={v} min={min} max={max} onPick={set} />
        <div className="pop-foot">
          <button type="button" className="btn btn-sm" onClick={() => set(todayIso())}>Aujourd'hui</button>
          {!required && v ? <button type="button" className="btn btn-sm btn-ghost" onClick={() => set("")}>Effacer</button> : null}
        </div>
      </Pop>
    </>
  );
}

// ---------------------------------------------------------------- heures
function normTime(s: string): string | null {
  const m = /^\s*(\d{1,2})\s*[:hH.]?\s*(\d{0,2})\s*$/.exec(s);
  if (!m) return null;
  const h = Number(m[1]), mi = Number(m[2] || 0);
  return h < 24 && mi < 60 ? `${pad(h)}:${pad(mi)}` : null;
}

export function TimeInput({ value, onChange, step, className, style, disabled, required, id, "aria-label": ariaLabel }: Common & {
  value?: string; onChange?: (e: ChangeEvt) => void; step?: number; min?: string; max?: string;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const v = (value ?? "").slice(0, 5);
  const every = Math.max(5, Math.round((step && step >= 300 ? step : 900) / 60));
  const slots = useMemo(() => Array.from({ length: Math.ceil(1440 / every) }, (_, i) => `${pad(Math.floor((i * every) / 60))}:${pad((i * every) % 60)}`), [every]);
  useEffect(() => {
    if (!open || !list.current) return;
    const target = v || "08:00";
    const near = slots.reduce((b, s) => (Math.abs(toMin(s) - toMin(target)) < Math.abs(toMin(b) - toMin(target)) ? s : b), slots[0]);
    list.current.querySelector<HTMLElement>(`[data-t="${near}"]`)?.scrollIntoView?.({ block: "center" });
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const commit = (x: string) => { setDraft(null); if (x !== v) onChange?.(evt(x)); };
  return (
    <>
      <div ref={box} className={cx("input ctl ctl-text", className)} style={style} aria-disabled={disabled || undefined}>
        <input ref={input} id={id} className="ctl-bare mono" inputMode="numeric" placeholder="hh:mm" aria-label={ariaLabel} disabled={disabled}
          value={draft ?? v} onChange={(e) => setDraft(e.target.value)} onFocus={() => setOpen(true)}
          onBlur={() => { if (draft !== null) { const n = normTime(draft); commit(n ?? (required ? v : draft.trim() ? v : "")); } }}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); (e.target as HTMLInputElement).blur(); setOpen(false); } }} />
        <button type="button" className="ctl-icon" tabIndex={-1} aria-label="Choisir une heure" disabled={disabled} onClick={(e) => { e.preventDefault(); setOpen(!open); }}><ClockIcon /></button>
      </div>
      <Pop anchor={box.current} open={open} onClose={() => setOpen(false)} minWidth={140} label="Heures">
        <div ref={list} className="sel-list time-list" role="listbox" aria-label={ariaLabel}>
          {slots.map((s) => (
            <div key={s} data-t={s} role="option" aria-selected={s === v} className={cx("sel-opt mono", s === v && "is-sel")}
              onClick={() => { commit(s); setOpen(false); }}>{s}</div>
          ))}
        </div>
      </Pop>
    </>
  );
}
const toMin = (s: string) => Number(s.slice(0, 2)) * 60 + Number(s.slice(3, 5));

export function DateTimeInput({ value, onChange, className, style, disabled, required, "aria-label": ariaLabel }: Common & {
  value?: string; onChange?: (e: ChangeEvt) => void; min?: string; max?: string; step?: number;
}) {
  const v = value ?? "";
  const d = v.slice(0, 10), t = v.slice(11, 16);
  const emit = (dd: string, tt: string) => onChange?.(evt(dd ? `${dd}T${tt || "00:00"}` : ""));
  return (
    <span className={cx("ctl-pair", className)} style={style}>
      <DateInput value={d} required={required} disabled={disabled} aria-label={ariaLabel ? `${ariaLabel} (jour)` : "Jour"} onChange={(e) => emit(e.target.value, t)} />
      <TimeInput value={t} required disabled={disabled} step={300} aria-label={ariaLabel ? `${ariaLabel} (heure)` : "Heure"} onChange={(e) => emit(d || todayIso(), e.target.value)} />
    </span>
  );
}

// ---------------------------------------------------------------- mois
export function MonthInput({ value, onChange, className, style, disabled, "aria-label": ariaLabel }: Common & {
  value?: string; onChange?: (e: ChangeEvt) => void;
}) {
  const [open, setOpen] = useState(false);
  const btn = useRef<HTMLButtonElement>(null);
  const v = value ?? "";
  const vy = Number(v.slice(0, 4)) || new Date().getFullYear();
  const [year, setYear] = useState(vy);
  const label = v ? `${MONTHS[Number(v.slice(5, 7)) - 1]} ${v.slice(0, 4)}` : "Choisir un mois";
  return (
    <>
      <button ref={btn} type="button" className={cx("input ctl", className)} style={style} disabled={disabled} aria-label={ariaLabel} aria-haspopup="dialog" aria-expanded={open}
        onClick={(e) => { e.preventDefault(); setYear(vy); setOpen(!open); }}>
        <span className={cx("ctl-value", !v && "ctl-empty")} style={{ textTransform: "capitalize" }}>{label}</span>
        <CalIcon />
      </button>
      <Pop anchor={btn.current} open={open} onClose={() => setOpen(false)} minWidth={280} label="Mois">
        <div className="dp">
          <div className="dp-head">
            <button type="button" className="dp-nav" onClick={() => setYear(year - 1)} aria-label="Année précédente">‹</button>
            <strong className="dp-title mono">{year}</strong>
            <button type="button" className="dp-nav" onClick={() => setYear(year + 1)} aria-label="Année suivante">›</button>
          </div>
          <div className="month-grid">
            {MONTHS.map((n, i) => {
              const x = `${year}-${pad(i + 1)}`;
              return (
                <button key={n} type="button" className={cx("dp-day month-cell", x === v && "is-sel", x === todayIso().slice(0, 7) && "is-today")}
                  onClick={() => { setOpen(false); btn.current?.focus(); if (x !== v) onChange?.(evt(x)); }}>{n.slice(0, 4).replace(/\.$/, "")}{n.length > 4 ? "." : ""}</button>
              );
            })}
          </div>
        </div>
      </Pop>
    </>
  );
}

// ---------------------------------------------------------------- couleur
const PALETTE = ["#2E5A4C", "#4F7F6E", "#7FB89E", "#B4472A", "#C4532F", "#E08A6B", "#D99A2B", "#E9C46A",
  "#3D5A80", "#5B8BB5", "#8E6CB8", "#B56B9A", "#6B635A", "#9C9184", "#1E1B18", "#A23B3B"];
export function ColorInput({ value, onChange, className, style, disabled, "aria-label": ariaLabel }: Common & {
  value?: string; onChange?: (e: ChangeEvt) => void;
}) {
  const [open, setOpen] = useState(false);
  const [hex, setHex] = useState(value ?? "");
  const btn = useRef<HTMLButtonElement>(null);
  const v = (value ?? "").toUpperCase();
  const set = (x: string) => { setOpen(false); onChange?.(evt(x.toUpperCase())); };
  return (
    <>
      <button ref={btn} type="button" className={cx("input ctl", className)} style={style} disabled={disabled} aria-label={ariaLabel ?? "Couleur"} aria-expanded={open}
        onClick={(e) => { e.preventDefault(); setHex(v); setOpen(!open); }}>
        <span className="row" style={{ gap: 10 }}><span className="swatch" style={{ background: v || "transparent" }} /><span className="mono">{v || "—"}</span></span>
        <Chevron />
      </button>
      <Pop anchor={btn.current} open={open} onClose={() => setOpen(false)} minWidth={240} label="Couleurs">
        <div className="color-grid">
          {PALETTE.map((c) => (
            <button key={c} type="button" className={cx("swatch swatch-btn", c === v && "is-sel")} style={{ background: c }} aria-label={c} onClick={() => set(c)} />
          ))}
        </div>
        <div className="pop-foot">
          <input className="input mono" style={{ minHeight: 36 }} value={hex} aria-label="Code couleur" onChange={(e) => setHex(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && /^#[0-9a-f]{6}$/i.test(hex)) { e.preventDefault(); set(hex); } }} />
          <button type="button" className="btn btn-sm" disabled={!/^#[0-9a-f]{6}$/i.test(hex)} onClick={() => set(hex)}>OK</button>
        </div>
      </Pop>
    </>
  );
}

// ---------------------------------------------------------------- confirmation (remplace window.confirm / alert)
type Ask = { text: string; ok: string; cancel: string | null; resolve: (v: boolean) => void };
let pushAsk: ((a: Ask) => void) | null = null;
export function ask(text: string, ok = "Confirmer", cancel: string | null = "Annuler"): Promise<boolean> {
  return new Promise((resolve) => { if (pushAsk) pushAsk({ text, ok, cancel, resolve }); else resolve(false); });
}
export const tell = (text: string) => ask(text, "OK", null).then(() => undefined);

export function AskHost() {
  const [q, setQ] = useState<Ask[]>([]);
  const ref = useRef<HTMLDialogElement>(null);
  const okRef = useRef<HTMLButtonElement>(null);
  useEffect(() => { pushAsk = (a) => setQ((x) => [...x, a]); return () => { pushAsk = null; }; }, []);
  const cur = q[0];
  useEffect(() => {
    const d = ref.current;
    if (cur && d && !d.open) { d.showModal(); okRef.current?.focus(); }
    if (!cur && d?.open) d.close();
  }, [cur]);
  const done = (v: boolean) => { cur?.resolve(v); setQ((x) => x.slice(1)); };
  return (
    <dialog ref={ref} className="modal ask" onCancel={(e) => { e.preventDefault(); done(false); }}>
      {cur ? (
        <>
          <div className="modal-body"><p style={{ fontSize: 16, lineHeight: 1.5 }}>{cur.text}</p></div>
          <footer className="modal-foot">
            {cur.cancel ? <button type="button" className="btn" onClick={() => done(false)}>{cur.cancel}</button> : null}
            <button ref={okRef} type="button" className="btn btn-primary" onClick={() => done(true)}>{cur.ok}</button>
          </footer>
        </>
      ) : null}
    </dialog>
  );
}
