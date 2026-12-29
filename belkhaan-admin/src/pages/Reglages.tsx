import { lazy, Suspense, useEffect, useState } from "react";
import { api } from "../lib/api";
import { fmt, useAsync } from "../lib/util";
import { Badge, Button, Card, Empty, Field, Loading, Modal, PageHead, Tabs, useAction, Paged } from "../ui/kit";
import { ask, ColorInput, DateInput, Select } from "../ui/controls";

const LegacyBot = lazy(() => import("../LegacyBot"));
type Tab = "cabinet" | "doctolib" | "bot" | "salles" | "tarifs" | "reponses" | "porte" | "materiel" | "protocoles";

export default function Reglages() {
  const [tab, setTab] = useState<Tab>("cabinet");
  return (
    <>
      <PageHead title="Réglages" kicker="Réservé au titulaire" />
      <Tabs value={tab} onChange={setTab} items={[
        { id: "cabinet", label: "Cabinet" }, { id: "doctolib", label: "Doctolib" }, { id: "bot", label: "Bot WhatsApp" }, { id: "salles", label: "Salles et motifs" },
        { id: "tarifs", label: "Tarifs" }, { id: "reponses", label: "Réponses types" }, { id: "porte", label: "Porte et écran" }, { id: "materiel", label: "Stock et matériel" }, { id: "protocoles", label: "Protocoles" },
      ]} />
      {tab === "cabinet" && <Cabinet />}
      {tab === "doctolib" && <Doctolib />}
      {tab === "bot" && (
        <Card title="Bot WhatsApp : messages automatiques, cas d'usage, escalades">
          <p className="small muted">Écrans du serveur WhatsApp existant, repris tels quels (connexion avec le mot de passe admin du serveur). Rappel : aucun message de confirmation d'annulation ne part automatiquement.</p>
          <Suspense fallback={<Loading />}><div className="legacy-bot" style={{ border: "1px solid var(--trait)", borderRadius: 16, overflow: "hidden" }}><LegacyBot /></div></Suspense>
        </Card>
      )}
      {tab === "salles" && <RoomsMotifs />}
      {tab === "tarifs" && <Tariffs />}
      {tab === "reponses" && <QuickReplies />}
      {tab === "porte" && <DoorSettings />}
      {tab === "materiel" && <StockEquipment />}
      {tab === "protocoles" && <Protocols />}
    </>
  );
}

type Cab = { name: string; address: string; phone: string; email_from: string; sms_sender: string; siret: string; opening_hours: string; late_cancel_hours: number; no_show_block_after: number; access_instructions: string; wifi_info: string; google_review_url: string; require_mfa: boolean; code_lead_minutes: number; reminder_hours: number; retention_years: number };
function Cabinet() {
  const { data } = useAsync(() => api.get<Cab>("/settings/cabinet"));
  const [f, setF] = useState<Cab | null>(null);
  const { busy, run } = useAction();
  useEffect(() => { if (data) setF(data); }, [data]);
  if (!f) return <Loading />;
  const s = (k: keyof Cab, v: unknown) => setF({ ...f, [k]: v });
  return (
    <Card title="Informations du cabinet" actions={<Button variant="primary" busy={busy} onClick={() => run(() => api.put("/settings/cabinet", f), "Réglages enregistrés")}>Enregistrer</Button>}>
      <div className="form-grid">
        <Field label="Nom affiché"><input value={f.name} onChange={(e) => s("name", e.target.value)} /></Field>
        <Field label="Téléphone"><input value={f.phone} onChange={(e) => s("phone", e.target.value)} /></Field>
        <Field label="SIRET"><input className="mono" value={f.siret} onChange={(e) => s("siret", e.target.value)} /></Field>
        <Field label="E-mail d'envoi (Brevo)"><input value={f.email_from} onChange={(e) => s("email_from", e.target.value)} /></Field>
        <Field label="Expéditeur SMS (11 caractères)"><input maxLength={11} value={f.sms_sender} onChange={(e) => s("sms_sender", e.target.value)} /></Field>
        <Field label="Lien d'avis Google"><input value={f.google_review_url} onChange={(e) => s("google_review_url", e.target.value)} /></Field>
      </div>
      <Field label="Adresse"><input value={f.address} onChange={(e) => s("address", e.target.value)} /></Field>
      <Field label="Horaires d'ouverture (affichés aux patients)"><input value={f.opening_hours} onChange={(e) => s("opening_hours", e.target.value)} /></Field>
      <Field label="Consignes d'accès (envoyées avec le code)"><textarea value={f.access_instructions} onChange={(e) => s("access_instructions", e.target.value)} placeholder="Ex. : Tapez le code puis # sur le clavier à droite de la porte. Salle d'attente au fond du couloir." /></Field>
      <Field label="Wi-Fi patients (écran de la salle)"><input value={f.wifi_info} onChange={(e) => s("wifi_info", e.target.value)} /></Field>
      <div className="form-grid">
        <Field label="Annulation gratuite jusqu'à (heures avant)"><input type="number" value={f.late_cancel_hours} onChange={(e) => s("late_cancel_hours", Number(e.target.value))} /></Field>
        <Field label="Bloquer la réservation en ligne après (absences)"><input type="number" value={f.no_show_block_after} onChange={(e) => s("no_show_block_after", Number(e.target.value))} /></Field>
        <Field label="Envoi du code (minutes avant)"><input type="number" value={f.code_lead_minutes} onChange={(e) => s("code_lead_minutes", Number(e.target.value))} /></Field>
        <Field label="Rappel des rendez-vous (heures avant)" hint="Pour les rdv pris dans le CRM ; ceux de Doctolib gardent les rappels actuels."><input type="number" value={f.reminder_hours} onChange={(e) => s("reminder_hours", Number(e.target.value))} /></Field>
      </div>
      <label className="check"><input type="checkbox" checked={f.require_mfa} onChange={(e) => s("require_mfa", e.target.checked)} />Double authentification obligatoire pour toute l'équipe (recommandé)</label>
    </Card>
  );
}

type DocStatus = { email: string; configured: boolean; session: Record<string, unknown>; cache_updated_at: string | null; cache_events: number; cache_error: string; last_sync_at: string | null; appointments: number };
function Doctolib() {
  const { data, reload } = useAsync(() => api.get<DocStatus>("/doctolib/status"));
  const [f, setF] = useState({ email: "", password: "" });
  const { busy, run } = useAction();
  useEffect(() => { if (data) setF((x) => ({ ...x, email: data.email })); }, [data]);
  if (!data) return <Loading />;
  const s = data.session as { connected?: boolean; logged_in?: boolean; message?: string; checked_at?: string };
  return (
    <div className="grid-2">
      <Card title="Connexion Doctolib Pro" actions={<Badge tone={data.configured ? "sage" : "ochre"}>{data.configured ? "Identifiants enregistrés" : "À configurer"}</Badge>}>
        <p className="small muted">Même mécanisme que le serveur actuel : les identifiants restent sur le serveur, la session Doctolib est gardée ouverte et l'agenda est relu régulièrement. Les mails Doctolib (nouveau rdv, annulation) continuent d'être traités.</p>
        <Field label="E-mail Doctolib Pro"><input value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} autoComplete="off" /></Field>
        <Field label="Mot de passe" hint="Laisser vide pour garder l'actuel."><input type="password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} autoComplete="new-password" /></Field>
        <Button variant="primary" busy={busy} onClick={async () => { const r = await run(() => api.put("/doctolib/credentials", f), "Identifiants enregistrés"); if (r) { setF({ ...f, password: "" }); void reload(); } }}>Enregistrer</Button>
      </Card>
      <Card title="Synchronisation">
        <span>Session : {s?.connected || s?.logged_in ? <Badge tone="sage">ouverte</Badge> : <Badge tone="ochre">à vérifier</Badge>} {s?.message ? <span className="small muted">{String(s.message)}</span> : null}</span>
        <span>Dernière lecture de l'agenda Doctolib : {data.cache_updated_at ? fmt.dateTime(data.cache_updated_at) : "jamais"} ({data.cache_events} rendez-vous)</span>
        <span>Dernière copie dans l'agenda du CRM : {data.last_sync_at ? fmt.ago(data.last_sync_at) : "jamais"} · {data.appointments} rdv Doctolib à venir</span>
        {data.cache_error ? <div className="error-box">{data.cache_error}</div> : null}
        <div className="row gap-s wrap">
          <Button busy={busy} onClick={async () => { await run(() => api.post("/doctolib/sync"), "Agenda du CRM mis à jour"); void reload(); }}>Recopier maintenant</Button>
          <Button variant="dark" busy={busy} onClick={async () => { await run(() => api.post("/doctolib/refresh"), "Agenda Doctolib relu"); void reload(); }}>Relire Doctolib (30 à 90 s)</Button>
        </div>
        <p className="small muted">Une annulation détectée sur Doctolib passe le rendez-vous en « Annulé » et prévient le kiné. Le message de confirmation d'annulation au patient ne part que si vous cliquez dessus.</p>
      </Card>
    </div>
  );
}

function RoomsMotifs() {
  const rooms = useAsync(() => api.get<{ items: { id: string; name: string; kind: string; equipment: string; active: number }[] }>("/rooms"));
  const motifs = useAsync(() => api.get<{ items: { id: string; name: string; kind: string; duration_min: number; color: string; capacity: number; online_bookable: number; new_patients_only: number; room_kind: string; active: number }[] }>("/motifs"));
  const [room, setRoom] = useState<{ id?: string; name: string; kind: string; equipment: string; active: boolean } | null>(null);
  const [motif, setMotif] = useState<{ id?: string; name: string; kind: string; duration_min: number; color: string; capacity: number; online_bookable: boolean; new_patients_only: boolean; room_kind: string; active: boolean } | null>(null);
  const { busy, run } = useAction();
  return (
    <div className="grid-2">
      <Card title="Salles" actions={<Button small icon="plus" onClick={() => setRoom({ name: "", kind: "box", equipment: "", active: true })}>Ajouter</Button>}>
        {!rooms.data ? <Loading /> : !rooms.data.items.length ? <Empty icon="salle" title="Aucune salle" /> : <div className="list">{<Paged items={rooms.data.items}>{(pg) => pg.map((r) => <button key={r.id} className="list-item" onClick={() => setRoom({ ...r, active: !!r.active })}><span className="grow">{r.name} <span className="small muted">{r.kind}</span></span>{!r.active && <Badge>inactive</Badge>}</button>)}</Paged>}</div>}
      </Card>
      <Card title="Motifs de rendez-vous" actions={<Button small icon="plus" onClick={() => setMotif({ name: "", kind: "seance", duration_min: 30, color: "#FFFDF9", capacity: 1, online_bookable: true, new_patients_only: false, room_kind: "", active: true })}>Ajouter</Button>}>
        {!motifs.data ? <Loading /> : <div className="list">{<Paged items={motifs.data.items}>{(pg) => pg.map((m) => <button key={m.id} className="list-item" onClick={() => setMotif({ ...m, online_bookable: !!m.online_bookable, new_patients_only: !!m.new_patients_only, active: !!m.active })}><span style={{ width: 14, height: 14, borderRadius: 4, background: m.color, border: "1px solid var(--trait)" }} /><span className="grow">{m.name} <span className="small muted">{m.duration_min} min{m.capacity > 1 ? ` · ${m.capacity} places` : ""}</span></span>{m.online_bookable ? <Badge tone="sage">en ligne</Badge> : null}</button>)}</Paged>}</div>}
      </Card>
      {room && <Modal title="Salle" onClose={() => setRoom(null)} footer={<Button variant="primary" busy={busy} onClick={async () => { const { id } = room; const b = { name: room.name, kind: room.kind, equipment: room.equipment, active: room.active }; const r = await run(() => (id ? api.put(`/rooms/${id}`, b) : api.post("/rooms", b)), "Salle enregistrée"); if (r) { setRoom(null); void rooms.reload(); } }}>Enregistrer</Button>}>
        <Field label="Nom"><input value={room.name} onChange={(e) => setRoom({ ...room, name: e.target.value })} /></Field>
        <Field label="Type"><Select value={room.kind} onChange={(e) => setRoom({ ...room, kind: e.target.value })}><option value="box">Box</option><option value="plateau">Plateau technique</option><option value="balneo">Balnéothérapie</option><option value="groupe">Salle de groupe</option></Select></Field>
        <Field label="Équipement"><input value={room.equipment} onChange={(e) => setRoom({ ...room, equipment: e.target.value })} /></Field>
        <label className="check"><input type="checkbox" checked={room.active} onChange={(e) => setRoom({ ...room, active: e.target.checked })} />Active</label>
      </Modal>}
      {motif && <Modal title="Motif" onClose={() => setMotif(null)} footer={<Button variant="primary" busy={busy} onClick={async () => { const { id } = motif; const b = { name: motif.name, kind: motif.kind, duration_min: motif.duration_min, color: motif.color, capacity: motif.capacity, online_bookable: motif.online_bookable, new_patients_only: motif.new_patients_only, room_kind: motif.room_kind, active: motif.active }; const r = await run(() => (id ? api.put(`/motifs/${id}`, b) : api.post("/motifs", b)), "Motif enregistré"); if (r) { setMotif(null); void motifs.reload(); } }}>Enregistrer</Button>}>
        <Field label="Nom"><input value={motif.name} onChange={(e) => setMotif({ ...motif, name: e.target.value })} /></Field>
        <div className="form-grid">
          <Field label="Type"><Select value={motif.kind} onChange={(e) => setMotif({ ...motif, kind: e.target.value })}><option value="seance">Séance</option><option value="bilan">Bilan</option><option value="postop">Post-opératoire</option><option value="atelier">Atelier (groupe)</option><option value="domicile">Domicile</option><option value="telesoin">Télésoin</option></Select></Field>
          <Field label="Durée (min)"><input type="number" value={motif.duration_min} onChange={(e) => setMotif({ ...motif, duration_min: Number(e.target.value) })} /></Field>
          <Field label="Places"><input type="number" min={1} value={motif.capacity} onChange={(e) => setMotif({ ...motif, capacity: Number(e.target.value) })} /></Field>
          <Field label="Couleur"><ColorInput value={motif.color} onChange={(e) => setMotif({ ...motif, color: e.target.value.toUpperCase() })} /></Field>
        </div>
        <label className="check"><input type="checkbox" checked={motif.online_bookable} onChange={(e) => setMotif({ ...motif, online_bookable: e.target.checked })} />Réservable dans l'espace patient</label>
        <label className="check"><input type="checkbox" checked={motif.new_patients_only} onChange={(e) => setMotif({ ...motif, new_patients_only: e.target.checked })} />Seulement pour les nouveaux patients</label>
        <label className="check"><input type="checkbox" checked={motif.active} onChange={(e) => setMotif({ ...motif, active: e.target.checked })} />Actif</label>
      </Modal>}
    </div>
  );
}

function Tariffs() {
  const { data, reload } = useAsync(() => api.get<{ items: { id: string; code: string; label: string; amount_cents: number; nomenclature: number; valid_from: string; source: string }[]; engine: string }>("/tariffs"));
  const [f, setF] = useState<{ code: string; label: string; euros: string; nomenclature: boolean; valid_from: string; source: string } | null>(null);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <Card title="Tarifs" actions={<Button small icon="plus" onClick={() => setF({ code: "AMK", label: "", euros: "", nomenclature: true, valid_from: new Date().toISOString().slice(0, 10), source: "Convention en vigueur" })}>Nouveau tarif</Button>}>
      <p className="small muted">Saisissez la valeur de chaque lettre clé selon la convention en vigueur (les revalorisations s'ajoutent avec une nouvelle date, l'historique est conservé). Moteur de télétransmission : <strong>{data.engine === "sandbox" ? "simulation" : "agréé raccordé"}</strong>.</p>
      <table className="table"><thead><tr><th>Code</th><th>Libellé</th><th className="num">Valeur</th><th>Depuis</th><th>Source</th></tr></thead>
        <tbody>{<Paged items={data.items} table>{(pg) => pg.map((t) => <tr key={t.id}><td className="mono">{t.code}</td><td>{t.label}</td><td className="num">{t.amount_cents ? fmt.euros(t.amount_cents) : <Badge tone="alert">à renseigner</Badge>}</td><td>{fmt.short(t.valid_from)}</td><td className="small muted">{t.source}</td></tr>)}</Paged>}</tbody></table>
      {f && <Modal title="Tarif" onClose={() => setF(null)} footer={<Button variant="primary" busy={busy} onClick={async () => { const r = await run(() => api.post("/tariffs", { code: f.code, label: f.label || f.code, amount_cents: Math.round(Number(f.euros.replace(",", ".")) * 100), nomenclature: f.nomenclature, valid_from: f.valid_from, source: f.source }), "Tarif ajouté"); if (r) { setF(null); void reload(); } }}>Enregistrer</Button>}>
        <div className="form-grid"><Field label="Code"><input className="mono" value={f.code} onChange={(e) => setF({ ...f, code: e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, "") })} /></Field><Field label="Valeur (€)"><input inputMode="decimal" value={f.euros} onChange={(e) => setF({ ...f, euros: e.target.value })} /></Field><Field label="À partir du"><DateInput value={f.valid_from} onChange={(e) => setF({ ...f, valid_from: e.target.value })} /></Field></div>
        <Field label="Libellé"><input value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} /></Field>
        <Field label="Source"><input value={f.source} onChange={(e) => setF({ ...f, source: e.target.value })} /></Field>
        <label className="check"><input type="checkbox" checked={f.nomenclature} onChange={(e) => setF({ ...f, nomenclature: e.target.checked })} />Acte remboursé (nomenclature)</label>
      </Modal>}
    </Card>
  );
}

function QuickReplies() {
  const { data, reload } = useAsync(() => api.get<{ items: { id: string; label: string; body: string; position: number }[] }>("/quick-replies"));
  const [f, setF] = useState<{ id?: string; label: string; body: string; position: number } | null>(null);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <Card title="Réponses types de la messagerie" actions={<Button small icon="plus" onClick={() => setF({ label: "", body: "", position: data.items.length })}>Ajouter</Button>}>
      <div className="list">{<Paged items={data.items}>{(pg) => pg.map((q) => <button key={q.id} className="list-item" onClick={() => setF(q)}><strong style={{ width: 140 }}>{q.label}</strong><span className="grow small muted">{q.body}</span></button>)}</Paged>}</div>
      {f && <Modal title="Réponse type" onClose={() => setF(null)} footer={<>{f.id && <Button variant="danger" onClick={async () => { await run(() => api.del(`/quick-replies/${f.id}`)); setF(null); void reload(); }}>Supprimer</Button>}<Button variant="primary" busy={busy} onClick={async () => { const { id } = f; const b = { label: f.label, body: f.body, position: f.position }; const r = await run(() => (id ? api.put(`/quick-replies/${id}`, b) : api.post("/quick-replies", b)), "Enregistré"); if (r) { setF(null); void reload(); } }}>Enregistrer</Button></>}>
        <Field label="Nom du bouton"><input value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} /></Field>
        <Field label="Texte" hint="[PRENOM] est remplacé par le prénom du patient."><textarea value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} /></Field>
      </Modal>}
    </Card>
  );
}

function DoorSettings() {
  const status = useAsync(() => api.get<{ devices: { id: string; name: string; online: boolean; last_seen_at: string }[] }>("/door/status"));
  const token = useAsync(() => api.get<{ token: string }>("/display-token"));
  const [key, setKey] = useState<string | null>(null);
  const [name, setName] = useState("Porte d'entrée");
  const { busy, run } = useAction();
  const screen = token.data?.token ? `${location.origin}/salle/${token.data.token}` : "";
  return (
    <div className="grid-2">
      <Card title="Boîtier de la porte">
        <p className="small muted">Le digicode Sewosy reste en place et continue de fonctionner seul. Le boîtier (Raspberry Pi + clavier + relais branché en parallèle de la gâche) vérifie les codes auprès du serveur, et garde les codes du jour s'il perd Internet. Script : <span className="mono">scripts/belkhaan_gate.py</span>.</p>
        {status.data?.devices.map((d) => <div key={d.id} className="row gap-s"><span className="grow">{d.name}</span>{d.online ? <Badge tone="sage">en ligne</Badge> : <Badge tone="alert">hors ligne</Badge>}<Button small variant="danger" onClick={async () => { if (!(await ask("Retirer ce boîtier ? Il ne pourra plus ouvrir la porte."))) return; await run(() => api.del(`/door/devices/${d.id}`)); void status.reload(); }}>Retirer</Button></div>)}
        <div className="row gap-s"><input className="input" value={name} onChange={(e) => setName(e.target.value)} aria-label="Nom du boîtier" /><Button busy={busy} onClick={async () => { const r = await run(() => api.post<{ key: string }>("/door/devices", { name })); if (r) { setKey(r.key); void status.reload(); } }}>Enregistrer un boîtier</Button></div>
      </Card>
      <Card title="Écran de la salle d'attente">
        <p className="small muted">À ouvrir sur la télé de la salle d'attente : appel des patients (prénom et initiale seulement), retard éventuel, Wi-Fi. Aucune donnée de santé.</p>
        {screen ? <a href={screen} target="_blank" rel="noopener noreferrer" className="mono small" style={{ wordBreak: "break-all" }}>{screen}</a> : <span className="muted">Pas encore de lien.</span>}
        <Button busy={busy} onClick={async () => { if (screen && !(await ask("L'ancien lien cessera de fonctionner. Continuer ?"))) return; await run(() => api.post("/display-token"), "Nouveau lien créé"); void token.reload(); }}>{screen ? "Changer le lien" : "Créer le lien"}</Button>
      </Card>
      {key && <Modal title="Clé du boîtier" onClose={() => setKey(null)} footer={<Button variant="primary" onClick={() => setKey(null)}>J'ai copié la clé</Button>}><p>À mettre dans la variable <span className="mono">BK_GATE_KEY</span> du boîtier. Elle ne sera plus affichée.</p><p className="mono" style={{ wordBreak: "break-all", background: "var(--lin)", padding: 12, borderRadius: 12 }}>{key}</p></Modal>}
    </div>
  );
}

function StockEquipment() {
  const stock = useAsync(() => api.get<{ items: { id: string; name: string; quantity: number; threshold: number; unit: string; low: number }[] }>("/stock"));
  const eq = useAsync(() => api.get<{ items: { id: string; name: string; room_name: string | null; next_check_on: string; check_due: number; notes: string; bookable: number; room_id: string | null }[] }>("/equipment"));
  const [s, setS] = useState<{ id?: string; name: string; quantity: number; threshold: number; unit: string } | null>(null);
  const [e, setE] = useState<{ id?: string; name: string; room_id: string | null; bookable: boolean; next_check_on: string; notes: string } | null>(null);
  const { busy, run } = useAction();
  return (
    <div className="grid-2">
      <Card title="Stock (consommables)" actions={<Button small icon="plus" onClick={() => setS({ name: "", quantity: 0, threshold: 5, unit: "" })}>Ajouter</Button>}>
        <div className="list">{<Paged items={stock.data?.items ?? []}>{(pg) => pg.map((x) => <button key={x.id} className="list-item" onClick={() => setS(x)}><span className="grow">{x.name}</span><span className="mono">{x.quantity} {x.unit}</span>{x.low ? <Badge tone="alert">à commander</Badge> : null}</button>)}</Paged>}</div>
      </Card>
      <Card title="Matériel et contrôles" actions={<Button small icon="plus" onClick={() => setE({ name: "", room_id: null, bookable: false, next_check_on: "", notes: "" })}>Ajouter</Button>}>
        <div className="list">{<Paged items={eq.data?.items ?? []}>{(pg) => pg.map((x) => <button key={x.id} className="list-item" onClick={() => setE({ ...x, bookable: !!x.bookable })}><span className="grow">{x.name} <span className="small muted">{x.room_name ?? ""}</span></span>{x.next_check_on ? <Badge tone={x.check_due ? "alert" : "neutral"}>contrôle {fmt.short(x.next_check_on)}</Badge> : null}</button>)}</Paged>}</div>
      </Card>
      {s && <Modal title="Article" onClose={() => setS(null)} footer={<Button variant="primary" busy={busy} onClick={async () => { const { id } = s; const b = { name: s.name, quantity: s.quantity, threshold: s.threshold, unit: s.unit }; const r = await run(() => (id ? api.put(`/stock/${id}`, b) : api.post("/stock", b)), "Enregistré"); if (r) { setS(null); void stock.reload(); } }}>Enregistrer</Button>}>
        <Field label="Nom"><input value={s.name} onChange={(ev) => setS({ ...s, name: ev.target.value })} /></Field>
        <div className="form-grid"><Field label="Quantité"><input type="number" value={s.quantity} onChange={(ev) => setS({ ...s, quantity: Number(ev.target.value) })} /></Field><Field label="Alerte sous"><input type="number" value={s.threshold} onChange={(ev) => setS({ ...s, threshold: Number(ev.target.value) })} /></Field><Field label="Unité"><input value={s.unit} onChange={(ev) => setS({ ...s, unit: ev.target.value })} /></Field></div>
      </Modal>}
      {e && <Modal title="Matériel" onClose={() => setE(null)} footer={<Button variant="primary" busy={busy} onClick={async () => { const { id } = e; const b = { name: e.name, room_id: e.room_id, bookable: e.bookable, next_check_on: e.next_check_on, notes: e.notes }; const r = await run(() => (id ? api.put(`/equipment/${id}`, b) : api.post("/equipment", b)), "Enregistré"); if (r) { setE(null); void eq.reload(); } }}>Enregistrer</Button>}>
        <Field label="Nom"><input value={e.name} onChange={(ev) => setE({ ...e, name: ev.target.value })} /></Field>
        <Field label="Prochain contrôle"><DateInput value={e.next_check_on} onChange={(ev) => setE({ ...e, next_check_on: ev.target.value })} /></Field>
        <Field label="Notes"><textarea value={e.notes} onChange={(ev) => setE({ ...e, notes: ev.target.value })} /></Field>
      </Modal>}
    </div>
  );
}

function Protocols() {
  const { data, reload } = useAsync(() => api.get<{ items: { id: string; name: string; region: string; weeks: number; milestones: { week: number; label: string }[] }[] }>("/protocols"));
  const [f, setF] = useState<{ id?: string; name: string; region: string; weeks: number; milestones: { week: number; label: string }[] } | null>(null);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <Card title="Protocoles (post-opératoires…)" actions={<Button small icon="plus" onClick={() => setF({ name: "", region: "", weeks: 12, milestones: [{ week: 1, label: "" }] })}>Nouveau</Button>}>
      <p className="small muted">Étapes semaine par semaine, affichées dans la prise en charge du patient. À rédiger par les kinés du cabinet.</p>
      {!data.items.length ? <Empty icon="document" title="Aucun protocole" /> : <div className="list">{<Paged items={data.items}>{(pg) => pg.map((p) => <button key={p.id} className="list-item" onClick={() => setF(p)}><span className="grow">{p.name} <span className="small muted">{p.region} · {p.weeks} semaines · {p.milestones.length} étapes</span></span></button>)}</Paged>}</div>}
      {f && <Modal title="Protocole" wide onClose={() => setF(null)} footer={<Button variant="primary" busy={busy} onClick={async () => { const { id } = f; const b = { name: f.name, region: f.region, weeks: f.weeks, milestones: f.milestones }; const r = await run(() => (id ? api.put(`/protocols/${id}`, b) : api.post("/protocols", b)), "Protocole enregistré"); if (r) { setF(null); void reload(); } }}>Enregistrer</Button>}>
        <div className="form-grid"><Field label="Nom"><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field><Field label="Région"><input value={f.region} onChange={(e) => setF({ ...f, region: e.target.value })} /></Field><Field label="Durée (semaines)"><input type="number" value={f.weeks} onChange={(e) => setF({ ...f, weeks: Number(e.target.value) })} /></Field></div>
        {f.milestones.map((m, i) => <div key={i} className="row gap-s"><input className="input" type="number" style={{ width: 90 }} value={m.week} aria-label="Semaine" onChange={(e) => setF({ ...f, milestones: f.milestones.map((x, j) => (j === i ? { ...x, week: Number(e.target.value) } : x)) })} /><input className="input" value={m.label} aria-label="Étape" placeholder="Objectif ou consigne" onChange={(e) => setF({ ...f, milestones: f.milestones.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)) })} /><button className="icon-btn" aria-label="Retirer" onClick={() => setF({ ...f, milestones: f.milestones.filter((_, j) => j !== i) })}>✕</button></div>)}
        <Button small onClick={() => setF({ ...f, milestones: [...f.milestones, { week: (f.milestones.at(-1)?.week ?? 0) + 1, label: "" }] })}>+ étape</Button>
      </Modal>}
    </Card>
  );
}
