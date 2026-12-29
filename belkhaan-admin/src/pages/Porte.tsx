import { useState } from "react";
import { api } from "../lib/api";
import { fmt, todayISO, useAsync, useInterval } from "../lib/util";
import { Badge, Button, Card, Confirm, Empty, Field, Icon, Loading, Modal, PageHead, Stat, useAction, Paged } from "../ui/kit";
import { useMe } from "../App";
import { useRefData } from "./shared";
import { DateTimeInput, Select, TimeInput } from "../ui/controls";

type Status = {
  devices: { id: string; name: string; online: boolean; last_seen_at: string; locked_until: string }[];
  codes: { id: string; kind: string; label: string; valid_from: string; valid_to: string; status: string; sent_at: string; sent_channel: string; used_at: string; first_name: string | null; last_name: string | null; start_at: string | null }[];
  events: { id: number; at: string; result: string; first_name: string | null; last_name: string | null; user_first_name: string | null; detail: string }[];
  counts: { entries: number; refused: number };
};

export default function Porte() {
  const me = useMe();
  const { data, reload } = useAsync(() => api.get<Status>("/door/status"));
  useInterval(reload, 10000);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [newCode, setNewCode] = useState(false);
  const [shown, setShown] = useState<{ code: string; label: string } | null>(null);
  const { run } = useAction();
  if (!data) return <Loading />;
  const dev = data.devices[0];
  const canManage = me.user.role === "titulaire" || me.user.role === "secretariat";
  const patientCodes = data.codes.filter((c) => c.kind === "patient");
  const otherCodes = data.codes.filter((c) => c.kind !== "patient");
  const label: Record<string, [string, "sage" | "neutral" | "alert" | "ochre"]> = { actif: ["Actif", "sage"], utilise: ["Utilisé", "neutral"], expire: ["Expiré", "neutral"], revoque: ["Révoqué", "alert"] };
  return (
    <>
      <PageHead kicker="Digicode Sewosy + boîtier connecté" title="Porte et accès" actions={<Button variant="primary" icon="porte" onClick={() => setConfirmOpen(true)} disabled={!dev}>Ouvrir la porte</Button>} />
      <div className="grid-4">
        <Stat label="Boîtier" value={dev ? (dev.online ? "En ligne" : "Hors ligne") : "Non installé"} tone={dev?.online ? "sage" : "alert"} hint={dev?.last_seen_at ? `vu ${fmt.ago(dev.last_seen_at)}` : "Le digicode actuel continue de marcher seul."} />
        <Stat label="Entrées aujourd'hui" value={data.counts.entries} />
        <Stat label="Codes refusés" value={data.counts.refused} tone={data.counts.refused >= 5 ? "alert" : undefined} />
        <Stat label="Codes envoyés aujourd'hui" value={patientCodes.filter((c) => c.sent_at).length} hint="30 min avant chaque rendez-vous" />
      </div>
      <div className="grid-2">
        <Card title="Codes patients du jour">
          {!patientCodes.length ? <Empty icon="code" title="Pas encore de code aujourd'hui">Ils partent automatiquement 30 minutes avant chaque rendez-vous au cabinet.</Empty> : (
            <div className="list">{<Paged items={patientCodes}>{(pg) => pg.map((c) => (
              <div key={c.id} className="list-item" style={{ cursor: "default" }}>
                <span className="mono" style={{ width: 54 }}>{c.start_at ? fmt.hm(c.start_at) : ""}</span>
                <span className="grow col"><strong>{fmt.name(c)}</strong><span className="small muted">{c.sent_at ? `envoyé par ${c.sent_channel || "message"} à ${fmt.hm(c.sent_at)}` : "pas envoyé"}{c.used_at ? ` · utilisé à ${fmt.hm(c.used_at)}` : ""}</span></span>
                <Badge tone={label[c.status][1]}>{label[c.status][0]}</Badge>
                {canManage && c.status === "actif" ? <Button small onClick={async () => { await run(() => api.del(`/door/codes/${c.id}`), "Code révoqué"); void reload(); }}>Révoquer</Button> : null}
              </div>
            ))}</Paged>}</div>
          )}
        </Card>
        <Card title="Journal des entrées">
          <div className="list" style={{ maxHeight: 420, overflowY: "auto" }}>
            {<Paged items={data.events}>{(pg) => pg.map((e) => (
              <div key={e.id} className="list-item" style={{ cursor: "default" }}>
                <Icon name={e.result.startsWith("ouvert") ? "porte" : "alerte"} accent={e.result.startsWith("ouvert") ? "#2E5A4C" : "#B3261E"} />
                <span className="grow">{e.result === "ouvert" ? `${fmt.name(e) || e.user_first_name || "Code"} est entré(e)` : e.result === "ouvert_distance" ? `Ouverture à distance${e.user_first_name ? " par " + e.user_first_name : ""}` : e.result === "verrouille" ? "Clavier bloqué (trop d'erreurs)" : `Code refusé${e.detail ? " · " + e.detail : ""}`}</span>
                <span className="mono small">{fmt.hm(e.at)}</span>
              </div>
            ))}</Paged>}
            {!data.events.length && <Empty icon="porte" title="Aucune entrée aujourd'hui" />}
          </div>
        </Card>
      </div>
      <Card title="Codes de l'équipe et codes temporaires" actions={canManage ? <Button small icon="plus" onClick={() => setNewCode(true)}>Nouveau code</Button> : null}>
        <p className="small muted">Code permanent pour l'équipe (avec jours et heures), ou temporaire pour un livreur, un artisan, un remplaçant.</p>
        <div className="list">{<Paged items={otherCodes}>{(pg) => pg.map((c) => (
          <div key={c.id} className="list-item" style={{ cursor: "default" }}>
            <Icon name="code" /><span className="grow"><strong>{c.label}</strong> <span className="small muted">{c.kind === "staff" ? "équipe" : "temporaire"} · jusqu'au {fmt.short(c.valid_to)}</span></span>
            <Badge tone={label[c.status][1]}>{label[c.status][0]}</Badge>
            {canManage && c.status === "actif" ? <Button small onClick={async () => { await run(() => api.del(`/door/codes/${c.id}`), "Code révoqué"); void reload(); }}>Révoquer</Button> : null}
          </div>
        ))}</Paged>}{!otherCodes.length && <span className="muted">Aucun.</span>}</div>
      </Card>
      {confirmOpen && <Confirm text="Ouvrir la porte d'entrée maintenant ? L'action est enregistrée à votre nom." yes="Ouvrir" onClose={() => setConfirmOpen(false)} onYes={async () => { await run(() => api.post("/door/open"), "Ouverture demandée (quelques secondes)"); void reload(); }} />}
      {newCode && <NewCode onClose={() => setNewCode(false)} onCreated={(c) => { setShown(c); void reload(); }} />}
      {shown && <Modal title="Code créé" onClose={() => setShown(null)} footer={<Button variant="primary" onClick={() => setShown(null)}>J'ai noté le code</Button>}><p>Code pour « {shown.label} » :</p><div className="code-big">{shown.code}</div><p className="small muted">Il ne sera plus affiché. Transmettez-le de vive voix ou par message.</p></Modal>}
    </>
  );
}

function NewCode({ onClose, onCreated }: { onClose: () => void; onCreated: (c: { code: string; label: string }) => void }) {
  const ref = useRefData();
  const [f, setF] = useState({ kind: "temp" as "temp" | "staff", label: "", user_id: "", from: `${todayISO()}T08:00`, to: `${todayISO()}T19:00`, single: true, weekdays: "0,1,2,3,4,5", daily_from: "07:00", daily_to: "21:00" });
  const { busy, run } = useAction();
  return (
    <Modal title="Nouveau code d'accès" onClose={onClose} footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" busy={busy} onClick={async () => {
      const body = f.kind === "staff"
        ? { kind: "staff", label: f.label, user_id: f.user_id || null, valid_from: f.from, valid_to: f.to, single_use: false, weekdays: f.weekdays, daily_from: f.daily_from, daily_to: f.daily_to }
        : { kind: "temp", label: f.label, valid_from: f.from, valid_to: f.to, single_use: f.single };
      const r = await run(() => api.post<{ code: string }>("/door/codes", body));
      if (r) { onCreated({ code: r.code, label: f.label }); onClose(); }
    }}>Créer</Button></>}>
      <Field label="Type"><Select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value as "temp" | "staff", to: e.target.value === "staff" ? `${Number(todayISO().slice(0, 4)) + 1}${todayISO().slice(4)}T23:59` : f.to })}><option value="temp">Temporaire (livreur, artisan…)</option><option value="staff">Membre de l'équipe</option></Select></Field>
      <Field label="Pour qui"><input value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} placeholder="Ex. : Plombier, Julie (remplaçante)" /></Field>
      {f.kind === "staff" && <Field label="Compte lié"><Select value={f.user_id} onChange={(e) => setF({ ...f, user_id: e.target.value })}><option value="">—</option>{ref.users.map((u) => <option key={u.id} value={u.id}>{fmt.name(u)}</option>)}</Select></Field>}
      <div className="form-grid">
        <Field label="Valable à partir de"><DateTimeInput value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} /></Field>
        <Field label="Jusqu'à"><DateTimeInput value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} /></Field>
      </div>
      {f.kind === "staff" ? (
        <div className="form-grid">
          <Field label="Jours (0 = lundi)" hint="Ex. : 0,1,2,3,4"><input value={f.weekdays} onChange={(e) => setF({ ...f, weekdays: e.target.value.replace(/[^0-6,]/g, "") })} /></Field>
          <Field label="Dès"><TimeInput value={f.daily_from} onChange={(e) => setF({ ...f, daily_from: e.target.value })} /></Field>
          <Field label="Jusqu'à"><TimeInput value={f.daily_to} onChange={(e) => setF({ ...f, daily_to: e.target.value })} /></Field>
        </div>
      ) : <label className="check"><input type="checkbox" checked={f.single} onChange={(e) => setF({ ...f, single: e.target.checked })} />Une seule utilisation</label>}
    </Modal>
  );
}
