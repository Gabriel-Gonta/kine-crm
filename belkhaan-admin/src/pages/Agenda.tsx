import { useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import { addDays, fmt, minutesOfDay, mondayOf, navigate, todayISO, useAsync, useInterval, useLocation } from "../lib/util";
import { Badge, Button, Card, ErrorBox, Loading, PageHead, Tabs, useAction } from "../ui/kit";
import { useMe } from "../App";
import { AppointmentModal, NewAppointmentModal, useRefData, type Appt } from "./shared";

type AgendaRes = {
  appointments: Appt[];
  absences: { user_id: string; start_at: string; end_at: string; reason: string }[];
  schedules: { user_id: string; weekday: number; start_time: string; end_time: string }[];
};
const H0 = 7, H1 = 21, PX = 1.6; // pixels par minute

export default function Agenda() {
  const me = useMe();
  const { query } = useLocation();
  const ref = useRefData();
  const [view, setView] = useState<"jour" | "semaine">(window.innerWidth < 900 ? "jour" : "semaine");
  const [day, setDay] = useState(todayISO());
  const [kines, setKines] = useState<string[]>([]);
  const [open, setOpen] = useState<string | null>(query.get("rdv"));
  const [create, setCreate] = useState<{ day: string; time: string; kine_id?: string } | null>(null);
  const [doctolib, setDoctolib] = useState<{ last_sync_at: string | null; configured: boolean; cache_error: string } | null>(null);
  const { busy, run } = useAction();
  const clinicians = ref.users.filter((u) => u.role !== "secretariat");
  useEffect(() => {
    if (!kines.length && clinicians.length) setKines(me.user.role === "secretariat" || me.user.role === "titulaire" ? clinicians.map((u) => u.id) : [me.user.id]);
  }, [clinicians.length]);
  useEffect(() => { const r = query.get("rdv"); if (r) setOpen(r); }, [query.get("rdv")]);
  useEffect(() => { api.get<typeof doctolib>("/doctolib/status").then(setDoctolib).catch(() => undefined); }, []);

  const start = view === "semaine" ? mondayOf(day) : day;
  const days = view === "semaine" ? Array.from({ length: 6 }, (_, i) => addDays(start, i)) : [day];
  const end = addDays(days[days.length - 1], 1);
  const { data, error, loading, reload } = useAsync(() => api.get<AgendaRes>("/agenda", { start: `${start}T00:00`, end: `${end}T00:00`, kine_ids: kines.join(",") }), [start, end, kines.join(",")]);
  useInterval(reload, 60000);

  // Colonnes : en semaine, une par jour ; en vue jour, une par kiné.
  const columns = view === "semaine" ? days.map((d) => ({ key: d, day: d, kine: "" })) : clinicians.filter((u) => kines.includes(u.id)).map((u) => ({ key: u.id, day, kine: u.id }));
  const users = useMemo(() => Object.fromEntries(ref.users.map((u) => [u.id, u])), [ref.users]);
  const height = (H1 - H0) * 60 * PX;

  return (
    <>
      <PageHead
        kicker={view === "semaine" ? `Semaine du ${fmt.dayShort(start)}` : fmt.day(day)}
        title="Agenda du cabinet"
        actions={
          <>
            <Tabs value={view} onChange={setView} items={[{ id: "jour", label: "Jour" }, { id: "semaine", label: "Semaine" }]} />
            <Button onClick={() => setDay(addDays(day, view === "semaine" ? -7 : -1))} aria-label="Précédent">←</Button>
            <Button onClick={() => setDay(todayISO())}>Aujourd'hui</Button>
            <Button onClick={() => setDay(addDays(day, view === "semaine" ? 7 : 1))} aria-label="Suivant">→</Button>
            <Button variant="primary" icon="plus" onClick={() => setCreate({ day, time: "09:00" })}>Nouveau rendez-vous</Button>
          </>
        }
      />
      <div className="row gap-s wrap">
        {clinicians.map((u) => {
          const on = kines.includes(u.id);
          return (
            <button key={u.id} className="btn btn-sm" aria-pressed={on} onClick={() => setKines(on ? kines.filter((k) => k !== u.id) : [...kines, u.id])}
              style={on ? { background: u.color, color: "#FFFDF9", borderColor: u.color } : undefined}>
              {fmt.name(u)}
            </button>
          );
        })}
        <span className="grow" />
        {doctolib ? (
          <span className="row gap-s small muted">
            Doctolib : {doctolib.last_sync_at ? `synchronisé ${fmt.ago(doctolib.last_sync_at)}` : "pas encore synchronisé"}
            {doctolib.cache_error ? <Badge tone="alert">session à vérifier</Badge> : null}
            <Button small busy={busy} onClick={async () => { await run(() => api.post("/doctolib/sync"), "Agenda Doctolib recopié"); void reload(); }}>Synchroniser</Button>
          </span>
        ) : null}
      </div>
      <ErrorBox error={error} onRetry={reload} />
      {loading && !data ? <Loading /> : (
        <Card pad={false}>
          <div className="table-wrap" style={{ maxHeight: "72vh", overflowY: "auto" }}>
            <div className="cal" style={{ gridTemplateColumns: `52px repeat(${columns.length}, minmax(${view === "semaine" ? 130 : 180}px, 1fr))`, minWidth: 52 + columns.length * 130 }}>
              <div className="cal-head" />
              {columns.map((c) => (
                <div key={c.key} className="cal-head" style={c.day === todayISO() && view === "semaine" ? { color: "var(--argile)" } : undefined}>
                  {view === "semaine" ? fmt.dayShort(c.day) : fmt.name(users[c.kine])}
                  <span className="small muted">{(data?.appointments ?? []).filter((a) => a.status !== "cancelled" && (view === "semaine" ? a.start_at.startsWith(c.day) : a.kine_id === c.kine)).length} rdv</span>
                </div>
              ))}
              <div className="cal-hours" style={{ position: "relative", height }}>
                {Array.from({ length: H1 - H0 }, (_, i) => <span key={i} style={{ position: "absolute", top: i * 60 * PX - 6, right: 6 }}>{H0 + i} h</span>)}
              </div>
              {columns.map((c) => {
                const wd = (new Date(c.day + "T12:00:00").getDay() + 6) % 7;
                const colKines = view === "semaine" ? kines : [c.kine];
                const sched = (data?.schedules ?? []).filter((s) => colKines.includes(s.user_id) && s.weekday === wd);
                const appts = (data?.appointments ?? []).filter((a) => a.start_at.startsWith(c.day) && (view === "semaine" || a.kine_id === c.kine));
                // chevauchements en semaine (plusieurs kinés) : répartition en sous-colonnes
                const lanes: string[][] = [];
                const laneOf: Record<string, number> = {};
                [...appts].sort((a, b) => a.start_at.localeCompare(b.start_at)).forEach((a) => {
                  let l = lanes.findIndex((lane) => !lane.some((id) => { const o = appts.find((x) => x.id === id)!; return o.end_at > a.start_at && o.start_at < a.end_at; }));
                  if (l < 0) { lanes.push([]); l = lanes.length - 1; }
                  lanes[l].push(a.id);
                  laneOf[a.id] = l;
                });
                const nl = Math.max(lanes.length, 1);
                const now = minutesOfDay(new Date().toISOString());
                return (
                  <div key={c.key} className="cal-col" style={{ height }}>
                    <div className="cal-off" style={{ top: 0, height }} />
                    {sched.map((s, i) => {
                      const [h1, m1] = s.start_time.split(":").map(Number);
                      const [h2, m2] = s.end_time.split(":").map(Number);
                      return <div key={i} style={{ position: "absolute", left: 0, right: 0, top: ((h1 - H0) * 60 + m1) * PX, height: ((h2 - h1) * 60 + m2 - m1) * PX, background: "var(--craie)" }} />;
                    })}
                    {Array.from({ length: H1 - H0 }, (_, i) => <div key={i} className="cal-hour" style={{ top: i * 60 * PX }} />)}
                    {Array.from({ length: (H1 - H0) * 2 }, (_, i) => {
                      const mins = H0 * 60 + i * 30;
                      const t = `${String(Math.floor(mins / 60)).padStart(2, "0")}:${String(mins % 60).padStart(2, "0")}`;
                      return <button key={i} className="cal-slot" style={{ top: i * 30 * PX, height: 30 * PX }} aria-label={`Créer un rendez-vous ${fmt.dayShort(c.day)} à ${t}`}
                        onClick={() => setCreate({ day: c.day, time: t, kine_id: c.kine || (kines.length === 1 ? kines[0] : undefined) })} />;
                    })}
                    {appts.map((a) => {
                      const top = (minutesOfDay(a.start_at) - H0 * 60) * PX;
                      const h = Math.max((minutesOfDay(a.end_at) - minutesOfDay(a.start_at)) * PX, 22);
                      const color = a.motif_color && a.motif_color !== "#FFFDF9" ? a.motif_color : "#FFFDF9";
                      const k = users[a.kine_id];
                      return (
                        <button key={a.id} className={`cal-appt ${a.status === "cancelled" ? "cancelled" : ""}`} onClick={() => setOpen(a.id)}
                          style={{ top, height: h, background: a.status === "in_session" ? "#1E1B18" : a.status === "arrived" ? "#F6EBD2" : color, color: a.status === "in_session" ? "#F5EFE6" : "#1E1B18",
                            left: `calc(${(100 / nl) * laneOf[a.id]}% + 3px)`, width: `calc(${100 / nl}% - 6px)`, right: "auto", boxShadow: `inset 0 -3px 0 ${k?.color ?? "#2E5A4C"}` }}>
                          <span className="mono" style={{ fontWeight: 700, fontSize: 11 }}>{fmt.hm(a.start_at)}{a.source === "doctolib" ? " · D" : a.source === "portail" ? " · web" : ""}</span>
                          <strong style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{fmt.name({ first_name: a.patient_first_name, last_name: a.patient_last_name }) || a.title || "Bloqué"}</strong>
                          {h > 40 ? <span className="small" style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{a.motif_name ?? ""}{a.participants ? ` · ${a.participants} inscrits` : ""}</span> : null}
                          {a.cancel_requested_at && a.status !== "cancelled" ? <span className="small" style={{ color: "#B3261E", fontWeight: 700 }}>Demande d'annulation</span> : null}
                        </button>
                      );
                    })}
                    {c.day === todayISO() && now > H0 * 60 && now < H1 * 60 ? <div className="cal-now" style={{ top: (now - H0 * 60) * PX }} /> : null}
                  </div>
                );
              })}
            </div>
          </div>
        </Card>
      )}
      <p className="small muted">Touchez un créneau vide pour créer un rendez-vous. « D » = pris sur Doctolib, « web » = pris dans l'espace patient. Le trait de couleur en bas indique le kiné.</p>
      {open && <AppointmentModal id={open} onClose={() => { setOpen(null); if (query.get("rdv")) navigate("/agenda", true); }} onChanged={reload} />}
      {create && <NewAppointmentModal onClose={() => setCreate(null)} onDone={reload} defaults={create} />}
    </>
  );
}
