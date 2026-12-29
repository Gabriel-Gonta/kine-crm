import { useState } from "react";
import { api } from "../lib/api";
import { fmt, ROLE_LABEL, useAsync } from "../lib/util";
import { Avatar, Badge, Button, Card, Field, Loading, Modal, PageHead, useAction, Paged } from "../ui/kit";
import { useMe } from "../App";
import { ask, ColorInput, DateInput, DateTimeInput, Select, tell, TimeInput } from "../ui/controls";

type U = { id: string; email: string; first_name: string; last_name: string; role: string; color: string; rpps: string; specialties: string; active: number; totp_enabled: number; access_start: string; access_end: string; last_login_at: string };
const DAYS = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"];

export default function Equipe() {
  const me = useMe();
  const isOwner = me.user.role === "titulaire";
  const { data, reload } = useAsync(() => api.get<{ items: U[] }>("/users"));
  const [edit, setEdit] = useState<U | "new" | null>(null);
  const [hours, setHours] = useState<U | null>(null);
  const [secret, setSecret] = useState<{ who: string; pwd: string } | null>(null);
  const { run } = useAction();
  if (!data) return <Loading />;
  return (
    <>
      <PageHead title="Équipe" kicker={`${data.items.filter((u) => u.active).length} personnes actives`} actions={isOwner ? <Button variant="primary" icon="plus" onClick={() => setEdit("new")}>Ajouter quelqu'un</Button> : null} />
      <div className="grid-3">
        {<Paged items={data.items}>{(pg) => pg.map((u) => (
          <Card key={u.id} className={u.active ? "" : "muted"}>
            <div className="row gap-m"><Avatar person={u} color={u.color} /><div className="col grow"><strong>{fmt.name(u)}</strong><span className="small muted">{ROLE_LABEL[u.role]}</span></div>{!u.active && <Badge>Désactivé</Badge>}</div>
            <span className="small">{u.email}</span>
            {u.rpps ? <span className="small mono">RPPS {u.rpps}</span> : null}
            {u.specialties ? <span className="small">{u.specialties}</span> : null}
            {u.access_end ? <span className="small">Accès du {u.access_start ? fmt.short(u.access_start) : "…"} au {fmt.short(u.access_end)}</span> : null}
            <span className="row gap-xs wrap">{u.totp_enabled ? <Badge tone="sage">Double authentification</Badge> : <Badge tone="ochre">2FA à activer</Badge>}{u.last_login_at ? <Badge>vu {fmt.ago(u.last_login_at)}</Badge> : null}</span>
            <div className="row gap-s wrap">
              {(isOwner || u.id === me.user.id) && u.role !== "secretariat" && <Button small icon="horloge" onClick={() => setHours(u)}>Horaires</Button>}
              {isOwner && <Button small onClick={() => setEdit(u)}>Modifier</Button>}
              {isOwner && u.id !== me.user.id && <Button small onClick={async () => { if (!(await ask(`Réinitialiser l'accès de ${u.first_name} ? Son mot de passe et sa double authentification seront à refaire.`))) return; const r = await run(() => api.post<{ temporary_password: string }>(`/users/${u.id}/reset`)); if (r) setSecret({ who: u.first_name, pwd: r.temporary_password }); }}>Réinitialiser</Button>}
            </div>
          </Card>
        ))}</Paged>}
      </div>
      {edit && <UserForm u={edit === "new" ? null : edit} onClose={() => setEdit(null)} onDone={(pwd, who) => { void reload(); if (pwd) setSecret({ who, pwd }); }} />}
      {hours && <Hours u={hours} onClose={() => setHours(null)} />}
      {secret && (
        <Modal title="Mot de passe provisoire" onClose={() => setSecret(null)} footer={<Button variant="primary" onClick={() => setSecret(null)}>C'est noté</Button>}>
          <p>À transmettre à {secret.who} de vive voix (jamais par e-mail). Il devra le changer et activer la double authentification à sa première connexion.</p>
          <div className="code-big" style={{ fontSize: 28 }}>{secret.pwd}</div>
          <p className="small muted">Ce mot de passe ne sera plus affiché.</p>
        </Modal>
      )}
    </>
  );
}

function UserForm({ u, onClose, onDone }: { u: U | null; onClose: () => void; onDone: (pwd: string | null, who: string) => void }) {
  const [f, setF] = useState({ email: u?.email ?? "", first_name: u?.first_name ?? "", last_name: u?.last_name ?? "", role: u?.role ?? "kine", color: u?.color ?? "#2E5A4C", rpps: u?.rpps ?? "", specialties: u?.specialties ?? "", access_start: u?.access_start ?? "", access_end: u?.access_end ?? "", active: u ? !!u.active : true });
  const { busy, run } = useAction();
  async function save() {
    if (u) {
      const { email: _e, ...rest } = f;
      const r = await run(() => api.patch(`/users/${u.id}`, rest), "Enregistré");
      if (r) { onDone(null, f.first_name); onClose(); }
    } else {
      const { active: _a, ...rest } = f;
      const r = await run(() => api.post<{ temporary_password: string }>("/users", rest), "Compte créé");
      if (r) { onDone(r.temporary_password, f.first_name); onClose(); }
    }
  }
  return (
    <Modal title={u ? "Modifier" : "Nouveau membre de l'équipe"} onClose={onClose} footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" busy={busy} onClick={save}>Enregistrer</Button></>}>
      <div className="form-grid">
        <Field label="Prénom"><input value={f.first_name} onChange={(e) => setF({ ...f, first_name: e.target.value })} /></Field>
        <Field label="Nom"><input value={f.last_name} onChange={(e) => setF({ ...f, last_name: e.target.value })} /></Field>
        {!u && <Field label="E-mail"><input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>}
        <Field label="Rôle"><Select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>{Object.entries(ROLE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
        <Field label="Couleur dans l'agenda"><ColorInput value={f.color} onChange={(e) => setF({ ...f, color: e.target.value.toUpperCase() })} /></Field>
        {f.role !== "secretariat" && <Field label="RPPS"><input className="mono" value={f.rpps} onChange={(e) => setF({ ...f, rpps: e.target.value.replace(/\D/g, "").slice(0, 11) })} /></Field>}
      </div>
      {f.role !== "secretariat" && <Field label="Spécialités" hint="Visibles par les patients lors de la réservation en ligne."><input value={f.specialties} onChange={(e) => setF({ ...f, specialties: e.target.value })} placeholder="Sport, pédiatrie, périnée…" /></Field>}
      <div className="form-grid">
        <Field label="Accès à partir du" hint="Pour un remplaçant : l'accès s'ouvre et se ferme tout seul."><DateInput value={f.access_start} onChange={(e) => setF({ ...f, access_start: e.target.value })} /></Field>
        <Field label="Jusqu'au"><DateInput value={f.access_end} onChange={(e) => setF({ ...f, access_end: e.target.value })} /></Field>
      </div>
      {u && <label className="check"><input type="checkbox" checked={f.active} onChange={(e) => setF({ ...f, active: e.target.checked })} />Compte actif</label>}
    </Modal>
  );
}

function Hours({ u, onClose }: { u: U; onClose: () => void }) {
  const { data, reload } = useAsync(() => api.get<{ slots: { weekday: number; start_time: string; end_time: string }[]; absences: { id: string; start_at: string; end_at: string; reason: string }[] }>(`/users/${u.id}/schedules`));
  const [slots, setSlots] = useState<{ weekday: number; start_time: string; end_time: string }[] | null>(null);
  const [abs, setAbs] = useState({ start: "", end: "", reason: "Congés" });
  const { busy, run } = useAction();
  const cur = slots ?? data?.slots ?? [];
  return (
    <Modal title={`Horaires de ${u.first_name}`} onClose={onClose} wide footer={<><Button onClick={onClose}>Fermer</Button><Button variant="primary" busy={busy} onClick={async () => { const r = await run(() => api.put(`/users/${u.id}/schedules`, { slots: cur }), "Horaires enregistrés"); if (r) { setSlots(null); void reload(); } }}>Enregistrer les horaires</Button></>}>
      {!data ? <Loading /> : (
        <>
          {DAYS.map((d, i) => (
            <div key={d} className="row gap-s wrap">
              <strong style={{ width: 90 }}>{d}</strong>
              {cur.filter((s) => s.weekday === i).map((s, k) => {
                const idx = cur.indexOf(s);
                return (
                  <span key={k} className="row gap-xs">
                    <TimeInput className="input" style={{ width: 120, minHeight: 36 }} value={s.start_time} aria-label="Début" onChange={(e) => setSlots(cur.map((x, j) => (j === idx ? { ...x, start_time: e.target.value } : x)))} />
                    <span>→</span>
                    <TimeInput className="input" style={{ width: 120, minHeight: 36 }} value={s.end_time} aria-label="Fin" onChange={(e) => setSlots(cur.map((x, j) => (j === idx ? { ...x, end_time: e.target.value } : x)))} />
                    <button className="icon-btn" aria-label="Retirer" onClick={() => setSlots(cur.filter((_, j) => j !== idx))}>✕</button>
                  </span>
                );
              })}
              <Button small onClick={() => setSlots([...cur, { weekday: i, start_time: cur.some((s) => s.weekday === i) ? "14:00" : "08:30", end_time: cur.some((s) => s.weekday === i) ? "19:30" : "12:30" }])}>+ plage</Button>
            </div>
          ))}
          <h3>Absences et congés</h3>
          {<Paged items={data.absences}>{(pg) => pg.map((a) => <div key={a.id} className="row gap-s"><span className="grow">{fmt.dateTime(a.start_at)} → {fmt.dateTime(a.end_at)} · {a.reason}</span><Button small onClick={async () => { await run(() => api.del(`/absences/${a.id}`)); void reload(); }}>Supprimer</Button></div>)}</Paged>}
          <div className="row gap-s wrap">
            <DateTimeInput className="input" style={{ width: "auto" }} value={abs.start} onChange={(e) => setAbs({ ...abs, start: e.target.value })} aria-label="Début de l'absence" />
            <DateTimeInput className="input" style={{ width: "auto" }} value={abs.end} onChange={(e) => setAbs({ ...abs, end: e.target.value })} aria-label="Fin de l'absence" />
            <input className="input" style={{ width: 160 }} value={abs.reason} onChange={(e) => setAbs({ ...abs, reason: e.target.value })} aria-label="Motif" />
            <Button busy={busy} disabled={!abs.start || !abs.end} onClick={async () => { const r = await run(() => api.post<{ conflicts: unknown[] }>(`/users/${u.id}/absences`, { start_at: abs.start, end_at: abs.end, reason: abs.reason }), "Absence ajoutée"); if (r) { if (r.conflicts.length) void tell(`${r.conflicts.length} rendez-vous tombent pendant cette absence : pensez à les déplacer depuis l'agenda.`); void reload(); } }}>Ajouter l'absence</Button>
          </div>
        </>
      )}
    </Modal>
  );
}
