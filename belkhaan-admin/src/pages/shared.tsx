import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { fmt, FLAG_LABEL, localISO, navigate, STATUS_LABEL, todayISO } from "../lib/util";
import { Badge, Button, Field, Icon, Link, Modal, useAction, useToast } from "../ui/kit";
import { isClinical, useMe } from "../App";
import { DateInput, Select, TimeInput } from "../ui/controls";

export type Appt = {
  id: string; patient_id: string | null; kine_id: string; room_id: string | null; motif_id: string | null; episode_id: string | null;
  start_at: string; end_at: string; status: string; source: string; title: string; notes: string; home_address: string; series_id: string;
  patient_first_name: string | null; patient_last_name: string | null; patient_phone: string | null;
  motif_name: string | null; motif_kind: string | null; motif_color: string | null; room_name: string | null;
  kine_first_name: string; kine_last_name: string; kine_color: string; participants: number;
  arrived_at: string; cancelled_reason: string; cancelled_late: number; flags?: string[];
  confirmation_sent_at: string; confirmation_channel: string; cancel_requested_at: string; cancel_request_message: string;
  cancel_request_email_sent: number; cancel_confirmation_sent_at: string; cancel_confirmation_by: string; cancelled_at: string; cancelled_source: string;
};
export type UserLite = { id: string; first_name: string; last_name: string; role: string; color: string; active: number; specialties?: string };
export type Motif = { id: string; name: string; kind: string; duration_min: number; color: string; capacity: number; online_bookable: number; active: number };
export type Room = { id: string; name: string; kind: string; active: number };

export function useRefData() {
  const [data, setData] = useState<{ users: UserLite[]; motifs: Motif[]; rooms: Room[] }>({ users: [], motifs: [], rooms: [] });
  useEffect(() => {
    Promise.all([api.get<{ items: UserLite[] }>("/users"), api.get<{ items: Motif[] }>("/motifs"), api.get<{ items: Room[] }>("/rooms")])
      .then(([u, m, r]) => setData({ users: u.items.filter((x) => x.active), motifs: m.items.filter((x) => x.active), rooms: r.items.filter((x) => x.active) }))
      .catch(() => undefined);
  }, []);
  return data;
}

const STATUS_TONE: Record<string, "neutral" | "clay" | "sage" | "ochre" | "alert" | "ink"> = {
  booked: "neutral", confirmed: "sage", arrived: "ochre", in_session: "clay", done: "ink", no_show: "alert", cancelled: "alert",
};
export function StatusBadge({ status }: { status: string }) {
  return <Badge tone={STATUS_TONE[status] ?? "neutral"}>{STATUS_LABEL[status] ?? status}</Badge>;
}

export function Flags({ flags }: { flags?: string[] }) {
  if (!flags?.length) return null;
  const tone = (f: string) => (f === "vigilance" || f === "impaye" ? "alert" : f === "nouveau" ? "sage" : "ochre");
  return <span className="row gap-xs wrap">{flags.map((f) => <Badge key={f} tone={tone(f)}>{FLAG_LABEL[f] ?? f}</Badge>)}</span>;
}

/** Suivi des messages envoyés au patient pour ce rendez-vous. */
export function MessageTrail({ a, dark }: { a: Appt; dark?: boolean }) {
  const ch = (c: string) => (c === "whatsapp" ? "WhatsApp" : c === "sms" ? "SMS" : c === "email" ? "e-mail" : c);
  const lines: { icon: string; tone: string; text: string }[] = [];
  if (a.confirmation_sent_at) lines.push({ icon: "valider", tone: "#2E5A4C", text: `Message de confirmation ${ch(a.confirmation_channel || "whatsapp")} envoyé · ${fmt.dateTime(a.confirmation_sent_at)}` });
  else if (a.status !== "cancelled") lines.push({ icon: "alerte", tone: "#B3261E", text: "Aucun message de confirmation envoyé" });
  if (a.cancel_requested_at)
    lines.push({ icon: "messages", tone: "#7A5410", text: `Le patient a demandé l'annulation · ${fmt.dateTime(a.cancel_requested_at)}${a.cancel_request_email_sent ? " · e-mail reçu au cabinet" : ""}${a.cancel_request_message ? ` · « ${a.cancel_request_message.slice(0, 120)} »` : ""}` });
  if (a.status === "cancelled") {
    const by = a.cancelled_source === "doctolib" ? "sur Doctolib" : a.cancelled_source === "patient" ? "par le patient" : "par le cabinet";
    lines.push({ icon: "agenda", tone: "#6B635A", text: `Rendez-vous annulé ${by}${a.cancelled_at ? " · " + fmt.dateTime(a.cancelled_at) : ""}${a.cancelled_late ? " · annulation tardive" : ""}` });
    if (a.cancel_confirmation_sent_at) lines.push({ icon: "valider", tone: "#2E5A4C", text: `Message de confirmation d'annulation envoyé · ${fmt.dateTime(a.cancel_confirmation_sent_at)}${a.cancel_confirmation_by ? " par " + a.cancel_confirmation_by : ""}` });
    else lines.push({ icon: "alerte", tone: "#B3261E", text: "Confirmation d'annulation non envoyée (jamais automatique)" });
  }
  if (dark) {
    const light: Record<string, string> = { "#2E5A4C": "#9FD1B8", "#B3261E": "#F3A79F", "#7A5410": "#F0C878", "#6B635A": "#D9CFC1" };
    lines.forEach((l) => { l.tone = light[l.tone] ?? l.tone; });
  }
  return (
    <ul className="col gap-xs" style={{ listStyle: "none", padding: 0, margin: 0 }} aria-label="Messages envoyés au patient">
      {lines.map((l, i) => (
        <li key={i} className="row gap-s small" style={{ color: l.tone, alignItems: "flex-start" }}>
          <Icon name={l.icon} size={18} color={l.tone} accent={null} />
          <span>{l.text}</span>
        </li>
      ))}
    </ul>
  );
}

/** Fiche d'un rendez-vous : statut, messages, actions. */
export function AppointmentModal({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const me = useMe();
  const [a, setA] = useState<Appt | null>(null);
  const [brief, setBrief] = useState<{ text: string; ai: boolean } | null>(null);
  const [cancelMode, setCancelMode] = useState(false);
  const [reason, setReason] = useState("");
  const [confirmCancelMsg, setConfirmCancelMsg] = useState(false);
  const { busy, run } = useAction();
  const load = () => api.get<Appt>(`/appointments/${id}`).then(setA).catch(() => onClose());
  useEffect(() => void load(), [id]);
  if (!a) return null;
  const setStatus = async (status: string, extra: Record<string, unknown> = {}) => {
    const r = await run(() => api.post<Appt>(`/appointments/${id}/status`, { status, ...extra }), "Rendez-vous mis à jour");
    if (r) { setA({ ...a, ...r }); onChanged(); }
  };
  const sendConfirm = async () => {
    const r = await run(() => api.post<{ sent: boolean; appointment: Appt }>(`/appointments/${id}/send-confirmation`), "Confirmation envoyée");
    if (r) { setA(r.appointment); onChanged(); }
  };
  const sendCancelConfirm = async () => {
    const r = await run(() => api.post<{ sent: boolean; appointment: Appt }>(`/appointments/${id}/send-cancel-confirmation?cancel_too=${a.status !== "cancelled"}`), "Confirmation d'annulation envoyée au patient");
    if (r) { setA(r.appointment); onChanged(); }
  };
  const active = ["booked", "confirmed"].includes(a.status);
  const name = fmt.name({ first_name: a.patient_first_name, last_name: a.patient_last_name }) || a.title || "Créneau sans patient";
  return (
    <Modal title={name} onClose={onClose} wide footer={
      <>
        {a.patient_id ? <Button icon="patients" onClick={() => { onClose(); navigate(`/patients/${a.patient_id}`); }}>Fiche patient</Button> : null}
        {a.patient_phone ? <Button icon="messages" onClick={() => { onClose(); navigate(`/messagerie?phone=${encodeURIComponent(a.patient_phone!)}`); }}>Conversation</Button> : null}
        {isClinical(me.user) && ["arrived", "in_session", "booked", "confirmed"].includes(a.status) && a.patient_id ? (
          <Button variant="primary" icon="seance" onClick={() => { onClose(); navigate(`/seance/${a.id}`); }}>Ouvrir la séance</Button>
        ) : null}
      </>
    }>
      <div className="row gap-m wrap between">
        <div className="col gap-xs">
          <strong style={{ fontSize: 18 }}>{fmt.day(a.start_at)} · {fmt.time(a.start_at)} → {fmt.time(a.end_at)}</strong>
          <span className="muted">{a.motif_name ?? "Séance"} · {a.kine_first_name} {a.kine_last_name}{a.room_name ? ` · ${a.room_name}` : ""}{a.source === "doctolib" ? " · pris sur Doctolib" : a.source === "portail" ? " · pris en ligne" : ""}</span>
          {a.home_address ? <span className="row gap-xs small"><Icon name="domicile" size={16} />{a.home_address}</span> : null}
        </div>
        <StatusBadge status={a.status} />
      </div>
      <Flags flags={a.flags} />
      <section className="card" style={{ background: "var(--lin)", border: 0, padding: 16 }}>
        <h3>Messages au patient</h3>
        <MessageTrail a={a} />
        <div className="row gap-s wrap">
          {active && a.patient_phone ? <Button small icon="messages" busy={busy} onClick={sendConfirm}>{a.confirmation_sent_at ? "Renvoyer la confirmation" : "Envoyer la confirmation"}</Button> : null}
          {(a.status === "cancelled" || a.cancel_requested_at) && !a.cancel_confirmation_sent_at && a.patient_phone ? (
            <Button small variant="primary" icon="valider" busy={busy} onClick={() => setConfirmCancelMsg(true)}>
              {a.status === "cancelled" ? "Envoyer la confirmation d'annulation" : "Annuler et envoyer la confirmation"}
            </Button>
          ) : null}
        </div>
      </section>
      {a.notes && isClinical(me.user) ? <p><strong>Note : </strong>{a.notes}</p> : null}
      {isClinical(me.user) && a.patient_id && active ? (
        <div className="col gap-s">
          <Button small icon="ecoute" onClick={async () => { const b = await run(() => api.get<{ text: string; ai: boolean }>(`/appointments/${id}/brief`)); if (b) setBrief(b); }}>Brief avant séance</Button>
          {brief ? <p className="card" style={{ padding: 14 }}>{brief.text}{brief.ai ? <span className="muted small"> · préparé par l'IA, à vérifier</span> : null}</p> : null}
        </div>
      ) : null}
      <div className="row gap-s wrap">
        {a.status === "booked" && <Button small onClick={() => setStatus("confirmed")}>Marquer confirmé</Button>}
        {active && <Button small icon="porte" onClick={() => setStatus("arrived")}>Arrivé</Button>}
        {isClinical(me.user) && ["arrived", "booked", "confirmed"].includes(a.status) && <Button small variant="dark" onClick={() => setStatus("in_session")}>Appeler en séance</Button>}
        {isClinical(me.user) && a.status === "in_session" && <Button small variant="dark" icon="valider" onClick={() => setStatus("done")}>Séance terminée</Button>}
        {active && <Button small onClick={() => setStatus("no_show")}>Absent</Button>}
        {["cancelled", "no_show"].includes(a.status) && <Button small onClick={() => setStatus("booked")}>Rétablir</Button>}
        {active && !cancelMode && <Button small variant="danger" onClick={() => setCancelMode(true)}>Annuler le rendez-vous</Button>}
        {a.series_id && active && <Button small onClick={async () => { const r = await run(() => api.post<{ cancelled: number }>(`/appointments/${id}/cancel-series`)); if (r) { onChanged(); onClose(); } }}>Annuler toute la série à venir</Button>}
      </div>
      {cancelMode && (
        <div className="col gap-s card" style={{ padding: 14 }}>
          <Field label="Motif (interne)"><input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Ex. : demande du patient par téléphone" /></Field>
          <p className="small muted">Aucun message ne part au patient. Vous pourrez envoyer la confirmation d'annulation ensuite, d'un clic.</p>
          <div className="row gap-s"><Button small onClick={() => setCancelMode(false)}>Retour</Button><Button small variant="danger" busy={busy} onClick={() => { void setStatus("cancelled", { reason }); setCancelMode(false); }}>Confirmer l'annulation</Button></div>
        </div>
      )}
      {confirmCancelMsg && (
        <Modal title="Message de confirmation d'annulation" onClose={() => setConfirmCancelMsg(false)} footer={<><Button onClick={() => setConfirmCancelMsg(false)}>Ne pas envoyer</Button><Button variant="primary" busy={busy} onClick={() => { setConfirmCancelMsg(false); void sendCancelConfirm(); }}>Envoyer maintenant</Button></>}>
          <p>{a.status === "cancelled" ? "" : "Le rendez-vous va être annulé, puis "}{name} recevra sur WhatsApp la confirmation que son rendez-vous du {fmt.day(a.start_at)} à {fmt.time(a.start_at)} est annulé.</p>
          <p className="muted small">Ce message ne part jamais tout seul : uniquement quand vous cliquez ici. Pensez à annuler aussi sur Doctolib si le rendez-vous vient de là.</p>
        </Modal>
      )}
    </Modal>
  );
}

/** Prise de rendez-vous (avec série, salle, domicile, conflits). */
export function NewAppointmentModal({ onClose, onDone, defaults }: { onClose: () => void; onDone: () => void; defaults?: { day?: string; time?: string; kine_id?: string; patient_id?: string } }) {
  const me = useMe();
  const ref = useRefData();
  const [patientQ, setPatientQ] = useState("");
  const [patients, setPatients] = useState<{ id: string; first_name: string; last_name: string; phone: string }[]>([]);
  const [patient, setPatient] = useState<{ id: string; label: string } | null>(defaults?.patient_id ? { id: defaults.patient_id, label: "Patient sélectionné" } : null);
  const [form, setForm] = useState({ kine_id: defaults?.kine_id ?? (me.user.role !== "secretariat" ? me.user.id : ""), motif_id: "", room_id: "", day: defaults?.day ?? todayISO(), time: defaults?.time ?? "09:00", duration: 30, notes: "", home: "", repeat: false, weekdays: [] as number[], count: 10, notify: true });
  const [conflicts, setConflicts] = useState<{ start_at: string; issues: string[] }[] | null>(null);
  useEffect(() => {
    if (patientQ.length < 2) return setPatients([]);
    const t = setTimeout(() => api.get<{ items: typeof patients }>("/patients", { q: patientQ, limit: 8 }).then((r) => setPatients(r.items)).catch(() => undefined), 200);
    return () => clearTimeout(t);
  }, [patientQ]);
  useEffect(() => {
    if (!form.kine_id && ref.users.length) setForm((f) => ({ ...f, kine_id: ref.users.find((u) => u.role !== "secretariat")?.id ?? "" }));
  }, [ref.users]);
  const set = (k: string, v: unknown) => setForm((f) => ({ ...f, [k]: v }));
  const weekday = (new Date(form.day + "T12:00:00").getDay() + 6) % 7;
  const toast = useToast();
  const [saving, setSaving] = useState(false);
  async function submit(force = false) {
    const body = {
      patient_id: patient?.id ?? null, kine_id: form.kine_id, motif_id: form.motif_id || null, room_id: form.room_id || null,
      start_at: localISO(form.day, form.time), duration_min: form.duration, notes: form.notes, home_address: form.home, force, notify_patient: form.notify,
      repeat: form.repeat ? { weekdays: form.weekdays.length ? form.weekdays : [weekday], count: form.count } : null,
    };
    setSaving(true);
    try {
      const r = await api.post<{ ids: string[] }>("/appointments", body);
      toast(r.ids.length > 1 ? `${r.ids.length} rendez-vous créés` : "Rendez-vous créé");
      onDone();
      onClose();
    } catch (e) {
      const d = (e as { data?: { conflicts?: { start_at: string; issues: string[] }[] } }).data;
      if (d && typeof d === "object" && "conflicts" in d && d.conflicts) setConflicts(d.conflicts);
      else toast((e as Error).message, "error");
    } finally {
      setSaving(false);
    }
  }
  const days = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"];
  return (
    <Modal title="Nouveau rendez-vous" onClose={onClose} wide footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" busy={saving} onClick={() => submit(false)}>Enregistrer</Button></>}>
      <Field label="Patient" hint={patient ? undefined : "Laissez vide pour bloquer un créneau (réunion, pause…)."}>
        {patient ? (
          <div className="row gap-s"><Badge tone="sage">{patient.label}</Badge><Button small onClick={() => setPatient(null)}>Changer</Button></div>
        ) : (
          <>
            <input placeholder="Nom ou téléphone…" value={patientQ} onChange={(e) => setPatientQ(e.target.value)} />
            {patients.length > 0 && (
              <div className="list card" style={{ padding: 6 }}>
                {patients.map((p) => <button key={p.id} className="list-item" onClick={() => { setPatient({ id: p.id, label: fmt.name(p) }); setPatientQ(""); }}>{fmt.name(p)} <span className="muted small">{fmt.phone(p.phone)}</span></button>)}
              </div>
            )}
            <Link to="/patients?nouveau=1" className="small">Créer un nouveau patient</Link>
          </>
        )}
      </Field>
      <div className="form-grid">
        <Field label="Kiné"><Select value={form.kine_id} onChange={(e) => set("kine_id", e.target.value)}>{ref.users.filter((u) => u.role !== "secretariat").map((u) => <option key={u.id} value={u.id}>{fmt.name(u)}</option>)}</Select></Field>
        <Field label="Motif"><Select value={form.motif_id} onChange={(e) => { const m = ref.motifs.find((x) => x.id === e.target.value); set("motif_id", e.target.value); if (m) set("duration", m.duration_min); }}><option value="">Séance</option>{ref.motifs.map((m) => <option key={m.id} value={m.id}>{m.name} ({m.duration_min} min)</option>)}</Select></Field>
        <Field label="Salle"><Select value={form.room_id} onChange={(e) => set("room_id", e.target.value)}><option value="">—</option>{ref.rooms.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</Select></Field>
        <Field label="Jour"><DateInput value={form.day} onChange={(e) => set("day", e.target.value)} /></Field>
        <Field label="Heure"><TimeInput step={300} value={form.time} onChange={(e) => set("time", e.target.value)} /></Field>
        <Field label="Durée (min)"><input type="number" min={5} max={480} step={5} value={form.duration} onChange={(e) => set("duration", Number(e.target.value))} /></Field>
      </div>
      <Field label="Adresse (séance à domicile)"><input value={form.home} onChange={(e) => set("home", e.target.value)} placeholder="Laisser vide au cabinet" /></Field>
      <Field label="Note interne"><input value={form.notes} onChange={(e) => set("notes", e.target.value)} /></Field>
      <label className="check"><input type="checkbox" checked={form.repeat} onChange={(e) => set("repeat", e.target.checked)} />Créer une série (plusieurs séances)</label>
      {form.repeat && (
        <div className="row gap-m wrap">
          <div className="row gap-xs" role="group" aria-label="Jours">
            {days.map((d, i) => {
              const on = (form.weekdays.length ? form.weekdays : [weekday]).includes(i);
              return <button key={d} type="button" className="btn btn-sm" aria-pressed={on} style={on ? { background: "var(--sauge)", color: "var(--craie)" } : undefined} onClick={() => set("weekdays", on ? form.weekdays.filter((x) => x !== i) : [...(form.weekdays.length ? form.weekdays : [weekday]), i])}>{d}</button>;
            })}
          </div>
          <Field label="Nombre de séances"><input type="number" min={1} max={60} value={form.count} onChange={(e) => set("count", Number(e.target.value))} /></Field>
        </div>
      )}
      {patient && <label className="check"><input type="checkbox" checked={form.notify} onChange={(e) => set("notify", e.target.checked)} />Envoyer la confirmation au patient (WhatsApp, sinon SMS)</label>}
      {conflicts && (
        <div className="error-box" style={{ flexDirection: "column", alignItems: "flex-start" }}>
          <strong>Conflits détectés</strong>
          {conflicts.map((c) => <span key={c.start_at} className="small">{fmt.dateTime(c.start_at)} : {c.issues.join(" ")}</span>)}
          <Button small variant="danger" onClick={() => submit(true)}>Enregistrer quand même</Button>
        </div>
      )}
    </Modal>
  );
}
