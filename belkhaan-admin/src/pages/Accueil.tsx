import { useState } from "react";
import { api } from "../lib/api";
import { fmt, navigate, todayISO, useAsync, useInterval } from "../lib/util";
import { Badge, Button, Card, Empty, Field, Loading, Modal, PageHead, Stat, useAction, Paged } from "../ui/kit";
import { AppointmentModal, NewAppointmentModal, StatusBadge, useRefData, type Appt } from "./shared";
import { Select } from "../ui/controls";

type Today = { appointments: Appt[]; tasks: { id: string; title: string }[] };
type Wait = { id: string; first_name: string; last_name: string; phone: string; motif_name: string | null; kine_first_name: string | null; preferences: string; status: string; created_at: string };

export default function Accueil() {
  const ref = useRefData();
  const day = useAsync(() => api.get<Today>("/today", { day: todayISO(), all: true }));
  const wait = useAsync(() => api.get<{ items: Wait[] }>("/waitlist"));
  const notifs = useAsync(() => api.get<{ items: { id: string; kind: string; text: string; link: string; read: number; created_at: string }[] }>("/notifications"));
  useInterval(() => { void day.reload(); void notifs.reload(); }, 20000);
  const [open, setOpen] = useState<string | null>(null);
  const [create, setCreate] = useState(false);
  const [addWait, setAddWait] = useState(false);
  const { run } = useAction();
  const appts = day.data?.appointments ?? [];
  const arrived = appts.filter((a) => a.status === "arrived");
  const upcoming = appts.filter((a) => ["booked", "confirmed"].includes(a.status));
  const cancelPending = appts.filter((a) => (a.status === "cancelled" || a.cancel_requested_at) && !a.cancel_confirmation_sent_at);
  const requests = (notifs.data?.items ?? []).filter((n) => !n.read && (n.kind === "annulation_demande" || n.kind === "annulation"));
  return (
    <>
      <PageHead kicker={fmt.day(todayISO())} title="Accueil du jour" actions={<Button variant="primary" icon="plus" onClick={() => setCreate(true)}>Nouveau rendez-vous</Button>} />
      <div className="grid-4">
        <Stat label="Rendez-vous" value={appts.filter((a) => a.status !== "cancelled").length} />
        <Stat label="En salle d'attente" value={arrived.length} tone={arrived.length ? "clay" : undefined} />
        <Stat label="Terminés" value={appts.filter((a) => a.status === "done").length} tone="sage" />
        <Stat label="Annulations à confirmer" value={cancelPending.length} tone={cancelPending.length ? "alert" : undefined} hint="La confirmation n'est jamais envoyée toute seule" />
      </div>
      {requests.length > 0 && (
        <Card title="Demandes d'annulation et annulations">
          <div className="list">{<Paged items={requests}>{(pg) => pg.map((n) => (
            <button key={n.id} className="list-item" onClick={() => navigate(n.link)}><Badge tone="alert">Annulation</Badge><span className="grow">{n.text}</span><span className="small muted">{fmt.ago(n.created_at)}</span></button>
          ))}</Paged>}</div>
        </Card>
      )}
      <div className="grid-2">
        <Card title="En salle d'attente">
          {!day.data ? <Loading /> : !arrived.length ? <Empty icon="salle" title="Personne en attente" /> : (
            <div className="list">{<Paged items={arrived}>{(pg) => pg.map((a) => (
              <button key={a.id} className="list-item" onClick={() => setOpen(a.id)}>
                <span className="mono" style={{ width: 54 }}>{fmt.hm(a.start_at)}</span>
                <span className="grow col"><strong>{fmt.name({ first_name: a.patient_first_name, last_name: a.patient_last_name })}</strong><span className="small muted">arrivé à {a.arrived_at ? fmt.hm(a.arrived_at) : "?"} · avec {a.kine_first_name}</span></span>
              </button>
            ))}</Paged>}</div>
          )}
        </Card>
        <Card title="Prochains patients">
          {!upcoming.length ? <Empty icon="agenda" title="Plus d'arrivée prévue" /> : (
            <div className="list">{<Paged items={upcoming}>{(pg) => pg.map((a) => (
              <div key={a.id} className="list-item">
                <span className="mono" style={{ width: 54 }}>{fmt.hm(a.start_at)}</span>
                <button className="grow col" style={{ background: "none", border: 0, textAlign: "left", cursor: "pointer", padding: 0 }} onClick={() => setOpen(a.id)}><strong>{fmt.name({ first_name: a.patient_first_name, last_name: a.patient_last_name })}</strong><span className="small muted">{a.kine_first_name} · {a.motif_name ?? "Séance"}{a.flags?.includes("ordonnance_manquante") ? " · ordonnance manquante" : ""}</span></button>
                <Button small onClick={async () => { await run(() => api.post(`/appointments/${a.id}/status`, { status: "arrived" }), "Arrivée enregistrée, le kiné est prévenu"); void day.reload(); }}>Arrivé</Button>
              </div>
            ))}</Paged>}</div>
          )}
        </Card>
      </div>
      <Card title="Toute la journée">
        <div className="table-wrap"><table className="table"><thead><tr><th>Heure</th><th>Patient</th><th>Kiné</th><th>Messages</th><th>Statut</th></tr></thead>
          <tbody>{<Paged items={appts} table>{(pg) => pg.map((a) => (
            <tr key={a.id} onClick={() => setOpen(a.id)} style={{ cursor: "pointer" }}>
              <td className="mono">{fmt.hm(a.start_at)}</td>
              <td>{fmt.name({ first_name: a.patient_first_name, last_name: a.patient_last_name }) || a.title}</td>
              <td>{a.kine_first_name}</td>
              <td className="small">{a.status === "cancelled" ? (a.cancel_confirmation_sent_at ? <Badge tone="sage">Annulation confirmée</Badge> : <Badge tone="ochre">Confirmation d'annulation à envoyer</Badge>) : a.cancel_requested_at ? <Badge tone="alert">Demande d'annulation</Badge> : a.confirmation_sent_at ? <Badge tone="sage">Confirmation WA envoyée</Badge> : <Badge>Pas de confirmation</Badge>}</td>
              <td><StatusBadge status={a.status} /></td>
            </tr>
          ))}</Paged>}</tbody></table></div>
      </Card>
      <Card title="Liste d'attente" actions={<Button small icon="plus" onClick={() => setAddWait(true)}>Ajouter</Button>}>
        <p className="small muted">Quand un créneau se libère, il est proposé automatiquement au premier patient de la liste.</p>
        {!wait.data ? <Loading /> : !wait.data.items.length ? <span className="muted">Personne en attente.</span> : (
          <div className="list">{<Paged items={wait.data.items}>{(pg) => pg.map((w) => (
            <div key={w.id} className="list-item" style={{ cursor: "default" }}>
              <span className="grow col"><strong>{fmt.name(w)}</strong><span className="small muted">{w.motif_name ?? "Séance"}{w.kine_first_name ? ` · avec ${w.kine_first_name}` : ""}{w.preferences ? ` · ${w.preferences}` : ""} · depuis {fmt.short(w.created_at)}</span></span>
              {w.status === "propose" ? <Badge tone="ochre">Créneau proposé</Badge> : null}
              <Button small onClick={async () => { await run(() => api.patch(`/waitlist/${w.id}?status=place`), "Retiré de la liste"); void wait.reload(); }}>Placé</Button>
              <Button small onClick={async () => { await run(() => api.patch(`/waitlist/${w.id}?status=annule`)); void wait.reload(); }}>Retirer</Button>
            </div>
          ))}</Paged>}</div>
        )}
      </Card>
      {open && <AppointmentModal id={open} onClose={() => setOpen(null)} onChanged={() => { void day.reload(); void notifs.reload(); }} />}
      {create && <NewAppointmentModal onClose={() => setCreate(false)} onDone={day.reload} />}
      {addWait && <WaitForm kines={ref.users.filter((u) => u.role !== "secretariat")} motifs={ref.motifs} onClose={() => setAddWait(false)} onDone={wait.reload} />}
    </>
  );
}

function WaitForm({ kines, motifs, onClose, onDone }: { kines: { id: string; first_name: string; last_name: string }[]; motifs: { id: string; name: string }[]; onClose: () => void; onDone: () => void }) {
  const [q, setQ] = useState("");
  const [list, setList] = useState<{ id: string; first_name: string; last_name: string }[]>([]);
  const [f, setF] = useState({ patient_id: "", label: "", kine_id: "", motif_id: "", preferences: "" });
  const { busy, run } = useAction();
  return (
    <Modal title="Ajouter à la liste d'attente" onClose={onClose} footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" busy={busy} disabled={!f.patient_id} onClick={async () => { const r = await run(() => api.post("/waitlist", { patient_id: f.patient_id, kine_id: f.kine_id || null, motif_id: f.motif_id || null, preferences: f.preferences }), "Ajouté"); if (r) { onDone(); onClose(); } }}>Ajouter</Button></>}>
      <Field label="Patient">{f.patient_id ? <Badge tone="sage">{f.label}</Badge> : <><input value={q} onChange={async (e) => { setQ(e.target.value); if (e.target.value.length >= 2) setList((await api.get<{ items: typeof list }>("/patients", { q: e.target.value, limit: 6 })).items); }} />{list.map((p) => <button key={p.id} className="list-item" onClick={() => setF({ ...f, patient_id: p.id, label: fmt.name(p) })}>{fmt.name(p)}</button>)}</>}</Field>
      <div className="form-grid">
        <Field label="Kiné"><Select value={f.kine_id} onChange={(e) => setF({ ...f, kine_id: e.target.value })}><option value="">Peu importe</option>{kines.map((k) => <option key={k.id} value={k.id}>{fmt.name(k)}</option>)}</Select></Field>
        <Field label="Motif"><Select value={f.motif_id} onChange={(e) => setF({ ...f, motif_id: e.target.value })}><option value="">Séance</option>{motifs.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}</Select></Field>
      </div>
      <Field label="Disponibilités"><input value={f.preferences} onChange={(e) => setF({ ...f, preferences: e.target.value })} placeholder="Ex. : plutôt le matin, pas le mercredi" /></Field>
    </Modal>
  );
}
