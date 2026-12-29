import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { addDays, fmt, minutesOfDay, navigate, todayISO, useAsync, useInterval } from "../lib/util";
import { Badge, Button, Card, Empty, ErrorBox, Icon, Link, Loading, PageHead, useAction, Paged } from "../ui/kit";
import { useMe } from "../App";
import { AppointmentModal, Flags, MessageTrail, NewAppointmentModal, StatusBadge, type Appt } from "./shared";

type Today = {
  day: string; appointments: Appt[]; tasks: { id: string; title: string; due_on: string; patient_id: string | null }[];
  open_escalations: number; draft_notes: number; unread_notifications: number; counts: { total: number; done: number; arrived: number };
};

const MIN_HOUR_PX = 200; // une heure fait au moins 180 px : un rendez-vous de 30 min garde l'horaire et le nom lisibles
const LANE_H = 66;
const HEAD_H = 34;

const STRIP_STATUS: Record<string, { label: string; cls: string }> = {
  booked: { label: "À venir", cls: "st-avenir" }, confirmed: { label: "À venir", cls: "st-avenir" },
  arrived: { label: "Arrivé", cls: "st-arrive" }, in_session: { label: "En séance", cls: "st-seance" },
  done: { label: "Terminé", cls: "st-fini" }, no_show: { label: "Absent", cls: "st-absent" },
};
const LEGEND = ["st-avenir", "st-arrive", "st-seance", "st-fini", "st-absent"];
const hhmm = (m: number) => `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}`;

/* Frise de la journée : graduée à la demi-heure, une ligne par chevauchement, le temps écoulé grisé,
   défilement horizontal si l'écran est étroit. */
function DayStrip({ appts, selected, onSelect, now }: { appts: Appt[]; selected: string | null; onSelect: (id: string) => void; now: number | null }) {
  const list = appts.filter((a) => a.status !== "cancelled").map((a) => ({ a, s: minutesOfDay(a.start_at), e: Math.max(minutesOfDay(a.end_at), minutesOfDay(a.start_at) + 15) }));
  const first = list.length ? Math.min(...list.map((x) => x.s)) : 8 * 60;
  const last = list.length ? Math.max(...list.map((x) => x.e)) : 19 * 60;
  const h0 = Math.min(8, Math.floor(first / 60));
  const h1 = Math.max(19, Math.ceil(last / 60));
  const lanes: number[] = [];
  const placed = [...list].sort((x, y) => x.s - y.s).map((x) => {
    let lane = lanes.findIndex((end) => end <= x.s);
    if (lane < 0) { lane = lanes.length; lanes.push(0); }
    lanes[lane] = x.e;
    return { ...x, lane };
  });
  const nLanes = Math.max(lanes.length, 1);
  const box = useRef<HTMLDivElement>(null);
  const [boxW, setBoxW] = useState(0);
  const HOUR_PX = Math.max(MIN_HOUR_PX, boxW / (h1 - h0));
  const px = (m: number) => ((m - h0 * 60) / 60) * HOUR_PX;
  const width = (h1 - h0) * HOUR_PX;
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setBoxW(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  useEffect(() => {
    const el = box.current;
    if (el && boxW && !el.dataset.done) { el.dataset.done = "1"; el.scrollLeft = Math.max(0, px(Math.floor((now ?? first) / 60) * 60) - HOUR_PX / 2); }
  }, [boxW]); // eslint-disable-line react-hooks/exhaustive-deps
  const halves = Array.from({ length: (h1 - h0) * 2 + 1 }, (_, i) => h0 * 60 + i * 30);
  const nowIn = now !== null && now >= h0 * 60 && now <= h1 * 60;
  const used = new Set(placed.map((x) => (STRIP_STATUS[x.a.status] ?? STRIP_STATUS.booked).cls));
  return (
    <div className="strip-wrap">
      <div className="strip-scroll" ref={box}>
        <div className="strip" style={{ width, height: HEAD_H + nLanes * LANE_H + 10 }}>
          {nowIn ? <div className="strip-past" style={{ width: px(now!), top: HEAD_H }} /> : null}
          {halves.map((m) => (
            <div key={m} className={m % 60 ? "strip-tick half" : "strip-tick"} style={{ left: px(m), top: m % 60 ? HEAD_H : 0 }}>
              {m % 60 === 0 && !(nowIn && Math.abs(now! - m) < 22) ? <span>{hhmm(m)}</span> : null}
            </div>
          ))}
          {placed.map(({ a, s, e, lane }) => {
            const st = STRIP_STATUS[a.status] ?? STRIP_STATUS.booked;
            const name = fmt.name({ first_name: a.patient_first_name, last_name: a.patient_last_name }) || a.title || "Créneau";
            const where = [a.motif_name, a.room_name].filter(Boolean).join(" · ");
            const w = Math.max(px(e) - px(s) - 6, 44);
            const roomy = w >= 130;
            const short = a.patient_first_name ? `${a.patient_first_name}${a.patient_last_name ? " " + a.patient_last_name[0] + "." : ""}` : name;
            return (
              <button key={a.id} className={`strip-appt ${st.cls}`} aria-pressed={selected === a.id} onClick={() => onSelect(a.id)}
                title={`${fmt.hm(a.start_at)}–${fmt.hm(a.end_at)} · ${name}${where ? " · " + where : ""} · ${st.label}`}
                style={{ left: px(s) + 3, width: w, top: HEAD_H + 6 + lane * LANE_H }}>
                <span className="strip-time">{fmt.hm(a.start_at)}{roomy ? <span className="strip-end"> – {fmt.hm(a.end_at)}</span> : null}</span>
                <span className="strip-name">{roomy ? name : short}</span>
              </button>
            );
          })}
          {nowIn ? (
            <div className="strip-now" style={{ left: px(now!) }}>
              <span className="strip-now-pill">{hhmm(now!)}</span>
            </div>
          ) : null}
        </div>
      </div>
      <div className="strip-foot">
        <span className="small muted">Touchez un rendez-vous pour l'ouvrir</span>
        <span className="strip-legend">
          {LEGEND.filter((c) => used.has(c)).map((c) => {
            const label = Object.values(STRIP_STATUS).find((v) => v.cls === c)!.label;
            return <span key={c}><i className={c} />{label}</span>;
          })}
        </span>
      </div>
    </div>
  );
}

export default function Journee() {
  const me = useMe();
  const [day, setDay] = useState(todayISO());
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [sel, setSel] = useState<string | null>(null);
  const { data, error, loading, reload } = useAsync(() => api.get<Today>("/today", { day }), [day]);
  const { run } = useAction();
  useInterval(() => { if (day === todayISO()) void reload(); }, 30000);

  const appts = data?.appointments ?? [];
  const now = minutesOfDay(new Date().toISOString());
  const current = appts.find((a) => a.id === sel) ?? appts.find((a) => a.status === "in_session") ?? appts.find((a) => a.status === "arrived") ??
    appts.find((a) => ["booked", "confirmed"].includes(a.status) && minutesOfDay(a.end_at) >= now) ?? null;
  const hour = new Date().getHours();
  const hello = hour < 18 ? "Bonjour" : "Bonsoir";
  const absent = appts.filter((a) => a.status === "no_show").length;

  return (
    <>
      <PageHead
        kicker={`${fmt.day(day)}${day === todayISO() ? " · " + fmt.time(new Date().toISOString()) : ""}`}
        title={day === todayISO() ? `${hello} ${me.user.first_name}` : fmt.day(day)}
        actions={
          <>
            <div className="row gap-m card" style={{ padding: "10px 18px", borderRadius: 999, flexDirection: "row" }}>
              <span><strong className="mono">{data?.counts.total ?? "–"}</strong> patients</span>
              <span style={{ color: "var(--sauge)" }}><strong className="mono">{data?.counts.done ?? "–"}</strong> terminés</span>
              {absent ? <span style={{ color: "var(--alerte)" }}><strong className="mono">{absent}</strong> absent{absent > 1 ? "s" : ""}</span> : null}
            </div>
            <Button onClick={() => setDay(addDays(day, -1))} aria-label="Jour précédent">←</Button>
            {day !== todayISO() && <Button onClick={() => setDay(todayISO())}>Aujourd'hui</Button>}
            <Button onClick={() => setDay(addDays(day, 1))} aria-label="Jour suivant">→</Button>
            <Button variant="primary" icon="plus" onClick={() => setCreating(true)}>Nouveau rendez-vous</Button>
          </>
        }
      />
      <ErrorBox error={error} onRetry={reload} />
      {loading && !data ? <Loading /> : (
        <>
          <Card title="Ma journée" actions={(() => {
            const next = appts.find((a) => ["booked", "confirmed", "arrived"].includes(a.status) && minutesOfDay(a.start_at) >= now);
            return day === todayISO() && next ? <span className="small muted">Prochain : <strong style={{ color: "var(--encre)" }}>{fmt.hm(next.start_at)} · {fmt.name({ first_name: next.patient_first_name, last_name: next.patient_last_name }) || next.title}</strong></span> : null;
          })()}>
            <DayStrip appts={appts} selected={current?.id ?? null} onSelect={setSel} now={day === todayISO() ? now : null} />
          </Card>

          <div className="grid-2" style={{ gridTemplateColumns: "minmax(0,2fr) minmax(280px,1fr)" }}>
            {current ? (
              <Card dark>
                <div className="row between wrap gap-s">
                  <span className="muted">{fmt.time(current.start_at)} · {current.motif_name ?? "Séance"}{current.room_name ? ` · ${current.room_name}` : ""}</span>
                  <StatusBadge status={current.status} />
                </div>
                <h2 style={{ fontSize: 32 }}>{fmt.name({ first_name: current.patient_first_name, last_name: current.patient_last_name }) || current.title || "Créneau"}</h2>
                <Flags flags={current.flags} />
                <div style={{ background: "#2C2824", borderRadius: 16, padding: 14, color: "#E9E1D5" }}><MessageTrail a={current} dark /></div>
                <div className="row gap-s wrap">
                  {current.patient_id ? <Button variant="primary" icon="seance" onClick={() => navigate(`/seance/${current.id}`)}>{current.status === "in_session" ? "Reprendre la séance" : "Ouvrir la séance"}</Button> : null}
                  {current.status === "arrived" || current.status === "booked" || current.status === "confirmed" ? (
                    <Button variant="dark" style={{ borderColor: "#4A443D" }} onClick={async () => { await run(() => api.post(`/appointments/${current.id}/status`, { status: "in_session" }), "Patient appelé (affiché en salle d'attente)"); void reload(); }}>Appeler en salle</Button>
                  ) : null}
                  <Button variant="dark" style={{ borderColor: "#4A443D" }} onClick={() => setOpen(current.id)}>Détails</Button>
                  {current.patient_id ? <Button variant="dark" style={{ borderColor: "#4A443D" }} onClick={() => navigate(`/patients/${current.patient_id}`)}>Fiche patient</Button> : null}
                </div>
              </Card>
            ) : (
              <Card><Empty icon="journee" title={appts.length ? "Journée terminée" : "Aucun rendez-vous ce jour"}>Profitez-en pour valider vos notes de séance.</Empty></Card>
            )}
            <div className="col gap-m">
              <Card title="À faire">
                <div className="list">
                  {data!.draft_notes ? <Link to="/seance" className="list-item"><Icon name="document" /><span className="grow">{data!.draft_notes} note{data!.draft_notes > 1 ? "s" : ""} de séance à valider</span></Link> : null}
                  {data!.open_escalations ? <Link to="/messagerie?filter=escalades" className="list-item"><Icon name="escalade" /><span className="grow">{data!.open_escalations} escalade{data!.open_escalations > 1 ? "s" : ""} ouverte{data!.open_escalations > 1 ? "s" : ""}</span></Link> : null}
                  {<Paged items={data!.tasks}>{(pg) => pg.map((t) => (
                    <button key={t.id} className="list-item" onClick={async () => { await run(() => api.patch(`/tasks/${t.id}`, { done: true }), "Tâche faite"); void reload(); }}>
                      <span className="icon-btn" style={{ width: 26, height: 26 }} aria-hidden />
                      <span className="grow">{t.title}</span>
                      {t.due_on && t.due_on < todayISO() ? <Badge tone="alert">En retard</Badge> : null}
                    </button>
                  ))}</Paged>}
                  {!data!.draft_notes && !data!.open_escalations && !data!.tasks.length ? <p className="muted">Rien en attente.</p> : null}
                </div>
              </Card>
            </div>
          </div>

          <Card title="Tous les rendez-vous" pad>
            {!appts.length ? <Empty icon="agenda" title="Aucun rendez-vous" /> : (
              <div className="list">
                {<Paged items={appts}>{(pg) => pg.map((a) => (
                  <button key={a.id} className="list-item" onClick={() => setOpen(a.id)} style={a.status === "cancelled" ? { opacity: 0.55 } : undefined}>
                    <span className="mono" style={{ width: 54 }}>{fmt.hm(a.start_at)}</span>
                    <span className="grow col">
                      <strong>{fmt.name({ first_name: a.patient_first_name, last_name: a.patient_last_name }) || a.title || "Créneau"}</strong>
                      <span className="small muted">{a.motif_name ?? "Séance"}{a.room_name ? ` · ${a.room_name}` : ""}{a.cancel_requested_at && a.status !== "cancelled" ? " · demande d'annulation" : ""}</span>
                    </span>
                    <Flags flags={a.flags?.slice(0, 2)} />
                    {a.status === "cancelled" && !a.cancel_confirmation_sent_at ? <Badge tone="ochre">Confirmation non envoyée</Badge> : null}
                    <StatusBadge status={a.status} />
                  </button>
                ))}</Paged>}
              </div>
            )}
          </Card>
        </>
      )}
      {open && <AppointmentModal id={open} onClose={() => setOpen(null)} onChanged={reload} />}
      {creating && <NewAppointmentModal onClose={() => setCreating(false)} onDone={reload} defaults={{ day }} />}
    </>
  );
}
