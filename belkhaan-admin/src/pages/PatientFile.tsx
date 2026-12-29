import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { fmt, navigate, ROLE_LABEL, useAsync } from "../lib/util";
import { Avatar, Badge, Button, Card, Empty, ErrorBox, Field, Icon, Link, Loading, Modal, PageHead, Spark, Stat, Tabs, useAction, Paged } from "../ui/kit";
import { isClinical, useMe } from "../App";
import { PatientForm, type PatientInput } from "./Patients";
import { AppointmentModal, NewAppointmentModal, StatusBadge, useRefData, type Appt } from "./shared";
import { DateInput, Select } from "../ui/controls";

type Episode = {
  id: string; title: string; region: string; kind: string; status: string; sessions_prescribed: number; sessions_done: number; prescriber_name: string | null;
  prescription_date: string; opened_at: string; protocol_name: string | null; at_home: number;
};
type Full = PatientInput & {
  id: string; has_nir: boolean; ins: string; booking_blocked: number; archived: number; data_consent_at: string; created_at: string; referent_id: string | null;
  episodes: Episode[]; upcoming: Appt[]; past: Appt[];
  stats: { sessions_done: number; no_shows: number; late_cancels: number; balance_cents: number; lifetime_cents: number; adherence_7d: number | null };
  programs: { id: string; name: string; active: number; sent_at: string; created_at: string }[];
  documents: { id: string; kind: string; filename: string; mime: string; size: number; created_at: string; validated: number; shared_with_patient: number; source: string }[];
  invoices: { id: string; number: string; kind: string; issued_on: string; total_cents: number; status: string }[];
  conversation: { phone: string; ai_paused: number } | null;
  shares: { id: string; first_name: string; last_name: string }[];
  signatures: { id: string; subject: string; signer_name: string; signed_at: string }[];
  packages: { id: string; label: string; total_sessions: number; used_sessions: number }[];
  measures?: { measured_on: string; kind: string; value: number; unit: string }[];
  pain_series?: { performed_on: string; pain_before: number | null; pain_after: number | null }[];
};

export default function PatientFile({ id }: { id: string }) {
  const me = useMe();
  const clinical = isClinical(me.user);
  const [reveal, setReveal] = useState(false);
  const { data: p, error, loading, reload } = useAsync(() => api.get<Full>(`/patients/${id}`, { reveal }), [id, reveal]);
  const [tab, setTab] = useState<"resume" | "soins" | "rdv" | "docs" | "factures" | "historique">("resume");
  const [edit, setEdit] = useState(false);
  const [newEp, setNewEp] = useState(false);
  const [newAppt, setNewAppt] = useState(false);
  const [openAppt, setOpenAppt] = useState<string | null>(null);
  const [signing, setSigning] = useState(false);
  const { busy, run } = useAction();
  if (loading && !p) return <Loading />;
  if (error || !p) return <ErrorBox error={error || "Patient introuvable."} />;
  const openEp = p.episodes.find((e) => e.status === "ouvert");
  const pains = (p.pain_series ?? []).map((x) => x.pain_after ?? x.pain_before);

  return (
    <>
      <PageHead
        kicker={<Link to="/patients">← Patients</Link>}
        title={<span className="row gap-m"><Avatar person={p} />{fmt.name(p)}</span>}
        actions={
          <>
            <Button icon="agenda" onClick={() => setNewAppt(true)}>Rendez-vous</Button>
            {p.phone ? <Button icon="messages" onClick={() => navigate(`/messagerie?phone=${encodeURIComponent(p.phone)}`)}>Écrire</Button> : null}
            <Button icon="reglages" onClick={() => setEdit(true)}>Modifier</Button>
          </>
        }
      />
      <div className="row gap-s wrap">
        {p.birth_date ? <Badge>{fmt.age(p.birth_date)}</Badge> : null}
        {p.phone ? <Badge><span className="mono">{fmt.phone(p.phone)}</span></Badge> : null}
        {p.tags.map((t) => <Badge key={t} tone="sage">{t}</Badge>)}
        {p.contraindications ? <Badge tone="alert">Vigilance{clinical ? ` : ${p.contraindications.slice(0, 60)}` : ""}</Badge> : null}
        {p.booking_blocked ? <Badge tone="alert">Réservation en ligne bloquée</Badge> : null}
        {!p.data_consent_at ? <Badge tone="ochre">Consentement RGPD à recueillir</Badge> : null}
        {p.archived ? <Badge tone="ink">Archivé</Badge> : null}
        {p.conversation?.ai_paused ? <Badge tone="ochre">Bot en pause</Badge> : null}
      </div>
      <Tabs value={tab} onChange={setTab} items={[
        { id: "resume", label: "Résumé" }, ...(clinical ? [{ id: "soins" as const, label: "Soins" }] : []), { id: "rdv", label: "Rendez-vous", count: p.upcoming.length },
        { id: "docs", label: "Documents" }, { id: "factures", label: "Factures" }, { id: "historique", label: "Historique" },
      ]} />

      {tab === "resume" && (
        <>
          <div className="grid-4">
            <Stat label="Séances faites" value={p.stats.sessions_done} />
            <Stat label="Prochain rendez-vous" value={p.upcoming[0] ? fmt.dayShort(p.upcoming[0].start_at) : "—"} hint={p.upcoming[0] ? fmt.time(p.upcoming[0].start_at) : undefined} />
            <Stat label="Exercices (7 jours)" value={p.stats.adherence_7d === null ? "—" : `${p.stats.adherence_7d} %`} tone={p.stats.adherence_7d !== null && p.stats.adherence_7d < 40 ? "alert" : "sage"} />
            <Stat label="Reste à payer" value={fmt.euros(p.stats.balance_cents)} tone={p.stats.balance_cents > 0 ? "clay" : undefined} hint={`${p.stats.no_shows} absence(s) · ${p.stats.late_cancels} annulation(s) tardive(s)`} />
          </div>
          <div className="grid-2">
            <Card title="Prise en charge en cours" actions={clinical ? <Button small icon="plus" onClick={() => setNewEp(true)}>Nouvelle</Button> : null}>
              {openEp ? (
                <div className="col gap-s">
                  <strong style={{ fontSize: 18 }}>{openEp.title}</strong>
                  <span className="muted">{openEp.kind === "acces_direct" ? "Accès direct (8 séances max sans diagnostic)" : openEp.kind === "hors_nomenclature" ? "Hors nomenclature" : `Ordonnance${openEp.prescriber_name ? " du " + openEp.prescriber_name : ""}${openEp.prescription_date ? " · " + fmt.short(openEp.prescription_date) : ""}`}{openEp.at_home ? " · à domicile" : ""}</span>
                  <div className="row gap-s"><span className="mono" style={{ fontSize: 22, fontWeight: 700 }}>{openEp.sessions_done}/{openEp.sessions_prescribed || "?"}</span><span className="muted">séances</span></div>
                  <div className="bar-track"><span className="bar-fill" style={{ width: `${Math.min(100, (100 * openEp.sessions_done) / Math.max(openEp.sessions_prescribed || 1, 1))}%`, background: "var(--ocre)" }} /></div>
                  {openEp.protocol_name ? <span className="small">Protocole : {openEp.protocol_name}</span> : null}
                  {clinical ? <Button small onClick={() => setTab("soins")}>Voir les séances</Button> : null}
                </div>
              ) : <Empty icon="document" title="Aucune prise en charge ouverte" />}
            </Card>
            {clinical ? (
              <Card title="Évolution de la douleur">
                <Spark values={pains} max={10} labels={(p.pain_series ?? []).map((x) => fmt.short(x.performed_on))} />
                <span className="small muted">Douleur en fin de séance, de 0 à 10.</span>
              </Card>
            ) : (
              <Card title="Coordonnées">
                <span>{p.address || <span className="muted">Pas d'adresse</span>}</span>
                <span>{p.email || <span className="muted">Pas d'e-mail</span>}</span>
                <span>Mutuelle : {p.mutuelle || "—"} {p.tiers_payant ? <Badge tone="sage">Tiers payant</Badge> : null}</span>
              </Card>
            )}
          </div>
          <div className="grid-2">
            <Card title="Administratif" actions={<Button small onClick={() => setReveal(!reveal)}>{reveal ? "Masquer" : "Afficher les numéros"}</Button>}>
              <dl className="col gap-xs" style={{ margin: 0 }}>
                <span><span className="muted">Sécurité sociale : </span><span className="mono">{p.nir || "non renseigné"}</span></span>
                <span><span className="muted">Mutuelle : </span>{p.mutuelle || "—"} <span className="mono">{p.mutuelle_number}</span></span>
                <span><span className="muted">Médecin traitant : </span>{p.medecin_traitant || "—"}</span>
                <span><span className="muted">Contact d'urgence : </span>{p.emergency_contact || "—"}</span>
                <span><span className="muted">Kiné référent : </span>{p.referent_id ? "désigné" : "—"} {p.shares.length ? `· partagé avec ${p.shares.map((s) => s.first_name).join(", ")}` : ""}</span>
                <span><span className="muted">Consentement RGPD : </span>{p.data_consent_at ? fmt.short(p.data_consent_at) : "non recueilli"}</span>
              </dl>
              <div className="row gap-s wrap">
                <Button small icon="document" onClick={() => setSigning(true)}>Faire signer un document</Button>
                {me.user.role === "titulaire" && <Button small onClick={async () => { const d = await run(() => api.get(`/patients/${id}/export`)); if (d) download(`patient-${p.last_name}.json`, JSON.stringify(d, null, 2)); }}>Export RGPD</Button>}
                {(me.user.role === "titulaire" || me.user.role === "secretariat") && <Button small variant={p.archived ? "soft" : "ghost"} onClick={async () => { await run(() => api.post(`/patients/${id}/archive?restore=${!!p.archived}`), p.archived ? "Patient restauré" : "Patient archivé"); void reload(); }}>{p.archived ? "Restaurer" : "Archiver"}</Button>}
              </div>
            </Card>
            <Card title="Programmes d'exercices" actions={clinical ? <Button small icon="mouvement" onClick={() => navigate(`/exercices?patient=${id}`)}>Créer</Button> : null}>
              {p.programs.length ? (
                <div className="list">{p.programs.map((g) => (
                  <div key={g.id} className="list-item"><Icon name="mouvement" /><span className="grow">{g.name}</span>{g.active ? <Badge tone="sage">Actif</Badge> : <Badge>Arrêté</Badge>}{g.sent_at ? <span className="small muted">envoyé {fmt.short(g.sent_at)}</span> : <Badge tone="ochre">Pas encore envoyé</Badge>}</div>
                ))}</div>
              ) : <span className="muted">Aucun programme.</span>}
              {p.packages.map((k) => <span key={k.id} className="small">Forfait « {k.label} » : {k.used_sessions}/{k.total_sessions} séances utilisées</span>)}
            </Card>
          </div>
        </>
      )}

      {tab === "soins" && clinical && <Soins patient={p} reload={reload} onNewEpisode={() => setNewEp(true)} />}

      {tab === "rdv" && (
        <Card title="Rendez-vous" actions={<Button small icon="plus" onClick={() => setNewAppt(true)}>Nouveau</Button>}>
          <div className="list">
            {<Paged items={[...p.upcoming, ...p.past]}>{(pg) => pg.map((a) => (
              <button key={a.id} className="list-item" onClick={() => setOpenAppt(a.id)}>
                <span className="mono" style={{ width: 150 }}>{fmt.dateTime(a.start_at)}</span>
                <span className="grow">{a.motif_name ?? "Séance"} · {a.kine_first_name}</span>
                {a.status === "cancelled" ? (a.cancel_confirmation_sent_at ? <Badge tone="sage">Confirmation d'annulation envoyée</Badge> : <Badge tone="ochre">Confirmation d'annulation non envoyée</Badge>) : a.confirmation_sent_at ? <Badge tone="sage">Confirmation WA envoyée</Badge> : null}
                <StatusBadge status={a.status} />
              </button>
            ))}</Paged>}
            {!p.upcoming.length && !p.past.length && <Empty icon="agenda" title="Aucun rendez-vous" />}
          </div>
        </Card>
      )}

      {tab === "docs" && <Docs patientId={id} docs={p.documents} signatures={p.signatures} reload={reload} />}

      {tab === "factures" && (
        <Card title="Factures" actions={<Button small icon="facture" onClick={() => navigate(`/facturation?patient=${id}`)}>Facturer</Button>}>
          {p.invoices.length ? (
            <table className="table"><thead><tr><th>N°</th><th>Date</th><th>Type</th><th className="num">Montant</th><th>Statut</th></tr></thead>
              <tbody>{<Paged items={p.invoices} table>{(pg) => pg.map((i) => <tr key={i.id} onClick={() => navigate(`/facturation?facture=${i.id}`)} style={{ cursor: "pointer" }}><td className="mono">{i.number}</td><td>{fmt.short(i.issued_on)}</td><td>{i.kind === "fse" ? "Feuille de soins" : i.kind === "avoir" ? "Avoir" : "Facture"}</td><td className="num">{fmt.euros(i.total_cents)}</td><td><Badge tone={i.status === "payee" ? "sage" : i.status === "annulee" ? "neutral" : "clay"}>{i.status === "payee" ? "Payée" : i.status === "partielle" ? "Partiellement payée" : i.status === "annulee" ? "Annulée" : "À encaisser"}</Badge></td></tr>)}</Paged>}</tbody></table>
          ) : <Empty icon="facture" title="Aucune facture" />}
        </Card>
      )}

      {tab === "historique" && <History id={id} />}

      {edit && <PatientForm id={id} initial={{ ...p, nir: "", mutuelle_number: "" }} onClose={() => setEdit(false)} onSaved={() => reload()} />}
      {newEp && <EpisodeForm patientId={id} onClose={() => setNewEp(false)} onSaved={reload} />}
      {newAppt && <NewAppointmentModal onClose={() => setNewAppt(false)} onDone={reload} defaults={{ patient_id: id }} />}
      {openAppt && <AppointmentModal id={openAppt} onClose={() => setOpenAppt(null)} onChanged={reload} />}
      {signing && <SignatureModal patientId={id} name={fmt.name(p)} onClose={() => setSigning(false)} onDone={reload} />}
      {busy ? null : null}
    </>
  );
}

function download(name: string, text: string) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

// ---------------------------------------------------------------------------- soins
type EpisodeFull = Episode & {
  treatments: { id: string; performed_on: string; pain_before: number | null; pain_after: number | null; techniques: string[]; note: string; note_status: string; kine_first_name: string }[];
  bilans: { id: string; kind: string; template: string; content: Record<string, string>; status: string; created_at: string }[];
  reports: { id: string; body: string; status: string; recipient: string; created_at: string }[];
  protocol: { name: string; weeks: number; milestones: { week: number; label: string }[] } | null; protocol_week?: number;
};

function Soins({ patient, reload, onNewEpisode }: { patient: Full; reload: () => void; onNewEpisode: () => void }) {
  const [epId, setEpId] = useState(patient.episodes[0]?.id ?? "");
  const { data: ep, reload: reloadEp } = useAsync(() => (epId ? api.get<EpisodeFull>(`/episodes/${epId}`) : Promise.resolve(null)), [epId]);
  const [bilan, setBilan] = useState<EpisodeFull["bilans"][number] | null>(null);
  const [report, setReport] = useState<EpisodeFull["reports"][number] | null>(null);
  const { busy, run } = useAction();
  if (!patient.episodes.length) return <Card><Empty icon="document" title="Aucune prise en charge">Créez-en une pour suivre les séances.</Empty><Button variant="primary" onClick={onNewEpisode}>Nouvelle prise en charge</Button></Card>;
  return (
    <>
      <div className="row gap-s wrap">
        {patient.episodes.map((e) => <button key={e.id} className="btn btn-sm" aria-pressed={e.id === epId} onClick={() => setEpId(e.id)} style={e.id === epId ? { background: "var(--encre)", color: "var(--lin)" } : undefined}>{e.title} {e.status !== "ouvert" ? `(${e.status})` : ""}</button>)}
        <Button small icon="plus" onClick={onNewEpisode}>Nouvelle</Button>
      </div>
      {!ep ? <Loading /> : (
        <div className="grid-2" style={{ gridTemplateColumns: "minmax(0,2fr) minmax(280px,1fr)" }}>
          <Card title={`Séances (${ep.treatments.length})`}>
            {ep.protocol ? (
              <div className="card" style={{ background: "var(--lin)", border: 0, padding: 14 }}>
                <strong>{ep.protocol.name} · semaine {ep.protocol_week ?? "?"} sur {ep.protocol.weeks}</strong>
                <span className="small muted">{ep.protocol.milestones.filter((m) => m.week >= (ep.protocol_week ?? 0)).slice(0, 2).map((m) => `S${m.week} : ${m.label}`).join(" · ")}</span>
              </div>
            ) : null}
            <div className="list">
              {<Paged items={ep.treatments}>{(pg) => pg.map((t) => (
                <div key={t.id} className="list-item" style={{ alignItems: "flex-start", cursor: "default" }}>
                  <span className="col" style={{ width: 110 }}><strong className="mono">{fmt.short(t.performed_on)}</strong><span className="small muted">{t.kine_first_name}</span></span>
                  <span className="grow col gap-xs">
                    <span className="small">Douleur {t.pain_before ?? "?"} → {t.pain_after ?? "?"} · {t.techniques.join(", ")}</span>
                    <span style={{ whiteSpace: "pre-wrap" }}>{t.note || <span className="muted">Pas de note</span>}</span>
                  </span>
                  {t.note_status === "brouillon" ? <Badge tone="ochre">Brouillon</Badge> : <Badge tone="sage">Validée</Badge>}
                </div>
              ))}</Paged>}
              {!ep.treatments.length && <span className="muted">Pas encore de séance notée.</span>}
            </div>
          </Card>
          <div className="col gap-m">
            <Card title="Bilans">
              {<Paged items={ep.bilans}>{(pg) => pg.map((b) => <button key={b.id} className="list-item" onClick={() => setBilan(b)}><Icon name="document" /><span className="grow">Bilan {b.kind} · {b.template}</span>{b.status === "valide" ? <Badge tone="sage">Validé</Badge> : <Badge tone="ochre">Brouillon</Badge>}</button>)}</Paged>}
              <div className="row gap-s wrap">
                {(["initial", "intermediaire", "final"] as const).map((k) => <Button key={k} small onClick={async () => { const r = await run(() => api.post<{ id: string }>("/bilans", { episode_id: ep.id, kind: k, template: guessTemplate(ep.region) })); if (r) void reloadEp(); }}>+ {k}</Button>)}
              </div>
            </Card>
            <Card title="Courrier au prescripteur">
              {<Paged items={ep.reports}>{(pg) => pg.map((r) => <button key={r.id} className="list-item" onClick={() => setReport(r)}><Icon name="document" /><span className="grow">{fmt.short(r.created_at)} · {r.recipient || "prescripteur"}</span><Badge tone={r.status === "envoye" ? "sage" : r.status === "valide" ? "ink" : "ochre"}>{r.status}</Badge></button>)}</Paged>}
              <Button small busy={busy} icon="ecoute" onClick={async () => { const r = await run(() => api.post<{ id: string }>(`/episodes/${ep.id}/report`), "Brouillon prêt, à relire"); if (r) void reloadEp(); }}>Préparer le courrier (IA)</Button>
            </Card>
            <Card title="Prise en charge">
              <span className="small">{ep.sessions_done}/{ep.sessions_prescribed || "?"} séances · ouverte le {fmt.short(ep.opened_at)}</span>
              {ep.status === "ouvert" ? (
                <div className="row gap-s wrap">
                  <Button small onClick={async () => { await run(() => api.patch(`/episodes/${ep.id}`, { status: "clos" }), "Prise en charge close · demande d'avis envoyée"); void reloadEp(); reload(); }}>Clore</Button>
                  <Button small onClick={async () => { await run(() => api.patch(`/episodes/${ep.id}`, { status: "abandonne" }), "Marquée abandonnée"); void reloadEp(); reload(); }}>Abandon</Button>
                </div>
              ) : <Badge>{ep.status}</Badge>}
            </Card>
          </div>
        </div>
      )}
      {bilan && <BilanModal bilan={bilan} onClose={() => setBilan(null)} onSaved={reloadEp} />}
      {report && <ReportModal report={report} onClose={() => setReport(null)} onSaved={reloadEp} />}
    </>
  );
}

function guessTemplate(region: string) {
  const r = region.toLowerCase();
  if (r.includes("lomb") || r.includes("dos")) return "lombalgie";
  if (r.includes("genou")) return "genou_lca";
  if (r.includes("épaule") || r.includes("epaule")) return "epaule";
  if (r.includes("cheville")) return "cheville";
  if (r.includes("cerv") || r.includes("cou")) return "cervicalgie";
  return "general";
}

function BilanModal({ bilan, onClose, onSaved }: { bilan: EpisodeFull["bilans"][number]; onClose: () => void; onSaved: () => void }) {
  const [content, setContent] = useState<Record<string, string>>(bilan.content);
  const { busy, run } = useAction();
  const locked = bilan.status === "valide";
  const save = async (validate: boolean) => { const r = await run(() => api.patch(`/bilans/${bilan.id}`, { content, validate_now: validate }), validate ? "Bilan validé" : "Bilan enregistré"); if (r) { onSaved(); onClose(); } };
  return (
    <Modal title={`Bilan ${bilan.kind}`} onClose={onClose} wide footer={locked ? <Button onClick={onClose}>Fermer</Button> : <><Button onClick={() => save(false)} busy={busy}>Enregistrer</Button><Button variant="primary" onClick={() => save(true)} busy={busy}>Valider</Button></>}>
      {Object.keys(content).map((k) => (
        <Field key={k} label={k.replace(/_/g, " ")}><textarea disabled={locked} value={String(content[k] ?? "")} onChange={(e) => setContent({ ...content, [k]: e.target.value })} style={{ minHeight: 60 }} /></Field>
      ))}
    </Modal>
  );
}

function ReportModal({ report, onClose, onSaved }: { report: EpisodeFull["reports"][number]; onClose: () => void; onSaved: () => void }) {
  const [body, setBody] = useState(report.body);
  const { busy, run } = useAction();
  return (
    <Modal title="Courrier au prescripteur" onClose={onClose} wide footer={
      report.status === "envoye" ? <Button onClick={onClose}>Fermer</Button> : (
        <>
          <Button onClick={() => window.print()}>Imprimer</Button>
          {report.status === "brouillon" && <Button busy={busy} onClick={async () => { const r = await run(() => api.patch(`/reports/${report.id}`, { body, status: "valide" }), "Courrier validé"); if (r) { onSaved(); onClose(); } }}>Valider</Button>}
          {report.status === "valide" && <Button variant="primary" busy={busy} onClick={async () => { const r = await run(() => api.post(`/reports/${report.id}/send`), "Courrier envoyé"); if (r) { onSaved(); onClose(); } }}>Envoyer par e-mail</Button>}
        </>
      )}>
      <p className="small muted">Préparé par l'IA à partir des séances : relisez et corrigez avant de valider.</p>
      <textarea className="input" style={{ minHeight: 320 }} disabled={report.status !== "brouillon"} value={body} onChange={(e) => setBody(e.target.value)} />
    </Modal>
  );
}

// ---------------------------------------------------------------------------- nouvelle prise en charge
export function EpisodeForm({ patientId, onClose, onSaved }: { patientId: string; onClose: () => void; onSaved: () => void }) {
  const ref = useRefData();
  const [f, setF] = useState({ title: "", region: "", kind: "prescription", prescriber_id: "", prescription_date: "", sessions_prescribed: 10, at_home: false, protocol_id: "", protocol_start: "", surgery_date: "", kine_id: "" });
  const [prescribers, setPrescribers] = useState<{ id: string; name: string; specialty: string }[]>([]);
  const [protocols, setProtocols] = useState<{ id: string; name: string }[]>([]);
  const [newPr, setNewPr] = useState({ name: "", rpps: "", specialty: "Médecin généraliste", email: "" });
  const [ocr, setOcr] = useState("");
  const { busy, run } = useAction();
  const set = (k: string, v: unknown) => setF((x) => ({ ...x, [k]: v }));
  useEffect(() => {
    api.get<{ items: typeof prescribers }>("/prescribers").then((r) => setPrescribers(r.items)).catch(() => undefined);
    api.get<{ items: typeof protocols }>("/protocols").then((r) => setProtocols(r.items)).catch(() => undefined);
  }, []);
  async function readPrescription() {
    const r = await run(() => api.post<{ prescriber: string; rpps: string; date: string; sessions: number | null; region: string; at_home: boolean; title: string }>("/ai/read-prescription", { text: ocr }), "Ordonnance lue : vérifiez les champs");
    if (!r) return;
    setF((x) => ({ ...x, prescription_date: r.date || x.prescription_date, sessions_prescribed: r.sessions ?? x.sessions_prescribed, region: r.region || x.region, at_home: r.at_home, title: r.title || x.title }));
    if (r.prescriber) setNewPr((x) => ({ ...x, name: r.prescriber, rpps: r.rpps }));
  }
  async function save() {
    let prescriber_id = f.prescriber_id;
    if (!prescriber_id && newPr.name && f.kind === "prescription") {
      const r = await run(() => api.post<{ id: string }>("/prescribers", newPr));
      if (!r) return;
      prescriber_id = r.id;
    }
    const body = { ...f, patient_id: patientId, prescriber_id: prescriber_id || null, protocol_id: f.protocol_id || null, kine_id: f.kine_id || null };
    const r = await run(() => api.post("/episodes", body), "Prise en charge créée");
    if (r) { onSaved(); onClose(); }
  }
  return (
    <Modal title="Nouvelle prise en charge" onClose={onClose} wide footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" busy={busy} onClick={save}>Créer</Button></>}>
      <details>
        <summary>Lire une ordonnance (coller le texte du PDF ou de la photo)</summary>
        <div className="col gap-s" style={{ marginTop: 10 }}><textarea className="input" value={ocr} onChange={(e) => setOcr(e.target.value)} placeholder="Texte de l'ordonnance…" /><Button small busy={busy} onClick={readPrescription} disabled={!ocr}>Remplir automatiquement</Button></div>
      </details>
      <div className="form-grid">
        <Field label="Motif"><input value={f.title} onChange={(e) => set("title", e.target.value)} placeholder="Ex. : Entorse cheville droite" /></Field>
        <Field label="Région"><input value={f.region} onChange={(e) => set("region", e.target.value)} placeholder="Cheville, genou, lombaires…" /></Field>
        <Field label="Cadre"><Select value={f.kind} onChange={(e) => set("kind", e.target.value)}><option value="prescription">Sur ordonnance</option><option value="acces_direct">Accès direct (8 séances max)</option><option value="hors_nomenclature">Hors nomenclature</option></Select></Field>
        <Field label="Séances prescrites"><input type="number" min={0} max={f.kind === "acces_direct" ? 8 : 200} value={f.sessions_prescribed} onChange={(e) => set("sessions_prescribed", Number(e.target.value))} /></Field>
        <Field label="Kiné"><Select value={f.kine_id} onChange={(e) => set("kine_id", e.target.value)}><option value="">Moi</option>{ref.users.filter((u) => u.role !== "secretariat").map((u) => <option key={u.id} value={u.id}>{fmt.name(u)}</option>)}</Select></Field>
        {f.kind === "prescription" && <Field label="Date de l'ordonnance"><DateInput value={f.prescription_date} onChange={(e) => set("prescription_date", e.target.value)} /></Field>}
      </div>
      {f.kind === "prescription" && (
        <Field label="Prescripteur">
          <Select value={f.prescriber_id} onChange={(e) => set("prescriber_id", e.target.value)}><option value="">Nouveau prescripteur…</option>{prescribers.map((p) => <option key={p.id} value={p.id}>{p.name} · {p.specialty}</option>)}</Select>
          {!f.prescriber_id && (
            <div className="form-grid" style={{ marginTop: 8 }}>
              <input className="input" placeholder="Nom du médecin" value={newPr.name} onChange={(e) => setNewPr({ ...newPr, name: e.target.value })} />
              <input className="input mono" placeholder="RPPS (11 chiffres)" value={newPr.rpps} onChange={(e) => setNewPr({ ...newPr, rpps: e.target.value.replace(/\D/g, "").slice(0, 11) })} />
              <input className="input" placeholder="Spécialité" value={newPr.specialty} onChange={(e) => setNewPr({ ...newPr, specialty: e.target.value })} />
              <input className="input" placeholder="E-mail (pour les courriers)" value={newPr.email} onChange={(e) => setNewPr({ ...newPr, email: e.target.value })} />
            </div>
          )}
        </Field>
      )}
      <div className="form-grid">
        <Field label="Protocole (post-opératoire…)"><Select value={f.protocol_id} onChange={(e) => set("protocol_id", e.target.value)}><option value="">Aucun</option>{protocols.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
        {f.protocol_id && <Field label="Début du protocole"><DateInput value={f.protocol_start} onChange={(e) => set("protocol_start", e.target.value)} /></Field>}
        <Field label="Date d'opération"><DateInput value={f.surgery_date} onChange={(e) => set("surgery_date", e.target.value)} /></Field>
      </div>
      <label className="check"><input type="checkbox" checked={f.at_home} onChange={(e) => set("at_home", e.target.checked)} />Soins à domicile</label>
    </Modal>
  );
}

// ---------------------------------------------------------------------------- documents
function Docs({ patientId, docs, signatures, reload }: { patientId: string; docs: Full["documents"]; signatures: Full["signatures"]; reload: () => void }) {
  const [kind, setKind] = useState("ordonnance");
  const fileRef = useRef<HTMLInputElement>(null);
  const { busy, run } = useAction();
  async function upload(f: File) {
    const fd = new FormData();
    fd.append("file", f);
    fd.append("patient_id", patientId);
    fd.append("kind", kind);
    const r = await run(() => api.upload("/documents", fd), "Document ajouté");
    if (r) reload();
  }
  const labels: Record<string, string> = { ordonnance: "Ordonnance", mutuelle: "Mutuelle", attestation_droits: "Attestation de droits", imagerie: "Imagerie", compte_rendu: "Compte rendu", bilan: "Bilan", consentement: "Consentement", contrat: "Contrat", autre: "Autre", video: "Vidéo" };
  return (
    <Card title="Documents" actions={
      <span className="row gap-s">
        <Select className="input" style={{ minHeight: 34, width: "auto" }} value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Type">{Object.entries(labels).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select>
        <Button small icon="plus" busy={busy} onClick={() => fileRef.current?.click()}>Ajouter</Button>
        <input ref={fileRef} type="file" hidden accept=".pdf,.png,.jpg,.jpeg,.webp,.mp4,.webm" onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); e.target.value = ""; }} />
      </span>
    }>
      <div className="list">
        {<Paged items={docs}>{(pg) => pg.map((d) => (
          <div key={d.id} className="list-item">
            <Icon name={d.mime.startsWith("video") ? "video" : "document"} />
            <a className="grow" href={api.url(`/documents/${d.id}/file`)} target="_blank" rel="noopener noreferrer">{d.filename}</a>
            <Badge>{labels[d.kind] ?? d.kind}</Badge>
            {d.source === "patient" ? (d.validated ? <Badge tone="sage">Déposé par le patient · vérifié</Badge> : <Badge tone="ochre">Déposé par le patient</Badge>) : null}
            <span className="small muted">{fmt.short(d.created_at)}</span>
            {d.source === "patient" && !d.validated ? <Button small variant="dark" onClick={async () => { await run(() => api.patch(`/documents/${d.id}`, { validated: true }), "Document vérifié"); reload(); }}>Marquer vérifié</Button> : null}
            {d.source !== "patient" ? <Button small onClick={async () => { await run(() => api.patch(`/documents/${d.id}`, { shared_with_patient: !d.shared_with_patient }), d.shared_with_patient ? "Retiré de l'espace patient" : "Visible dans l'espace patient"); reload(); }}>{d.shared_with_patient ? "Partagé" : "Partager au patient"}</Button> : null}
          </div>
        ))}</Paged>}
        {signatures.map((s) => <div key={s.id} className="list-item"><Icon name="valider" /><span className="grow">{s.subject} — signé par {s.signer_name}</span><span className="small muted">{fmt.short(s.signed_at)}</span></div>)}
        {!docs.length && !signatures.length && <Empty icon="document" title="Aucun document" />}
      </div>
    </Card>
  );
}

const SIGN_TEMPLATES: Record<string, string> = {
  "Consentement RGPD": "J'ai été informé(e) que le cabinet conserve mes données de santé de façon sécurisée pour assurer mes soins, pendant la durée légale. Je peux y accéder, les corriger ou demander leur export à tout moment auprès du cabinet. J'accepte de recevoir des messages liés à mes rendez-vous et à mes soins.",
  "Consentement aux soins": "J'ai reçu les informations sur les soins de kinésithérapie proposés, leurs objectifs, leur déroulé et leurs éventuels effets indésirables. J'accepte ces soins et je sais que je peux les arrêter à tout moment.",
  "Droit à l'image": "J'autorise le cabinet à réaliser des photos ou vidéos de mes exercices pour le suivi de mes soins. Elles ne seront jamais diffusées publiquement.",
};

function SignatureModal({ patientId, name, onClose, onDone }: { patientId: string; name: string; onClose: () => void; onDone: () => void }) {
  const [subject, setSubject] = useState("Consentement RGPD");
  const [body, setBody] = useState(SIGN_TEMPLATES["Consentement RGPD"]);
  const [signer, setSigner] = useState(name);
  const [paths, setPaths] = useState<string[]>([]);
  const drawing = useRef(false);
  const svgRef = useRef<SVGSVGElement>(null);
  const { busy, run } = useAction();
  const pt = (e: React.PointerEvent) => { const r = svgRef.current!.getBoundingClientRect(); return `${((e.clientX - r.left) / r.width * 600).toFixed(1)} ${((e.clientY - r.top) / r.height * 180).toFixed(1)}`; };
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 600 180">${paths.map((d) => `<path d="${d}" fill="none" stroke="#1E1B18" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>`).join("")}</svg>`;
  return (
    <Modal title="Signature" onClose={onClose} wide footer={<><Button onClick={() => setPaths([])}>Effacer</Button><Button variant="primary" busy={busy} disabled={!paths.length} onClick={async () => { const r = await run(() => api.post("/signatures", { patient_id: patientId, subject, body, signer_name: signer, signature_svg: svg }), "Document signé"); if (r) { onDone(); onClose(); } }}>Valider la signature</Button></>}>
      <Field label="Document"><Select value={subject} onChange={(e) => { setSubject(e.target.value); setBody(SIGN_TEMPLATES[e.target.value] ?? ""); }}>{Object.keys(SIGN_TEMPLATES).map((k) => <option key={k}>{k}</option>)}</Select></Field>
      <Field label="Texte"><textarea value={body} onChange={(e) => setBody(e.target.value)} /></Field>
      <Field label="Nom du signataire"><input value={signer} onChange={(e) => setSigner(e.target.value)} /></Field>
      <span className="field-label">Signez ci-dessous (doigt, stylet ou souris)</span>
      <svg ref={svgRef} className="sig-pad" viewBox="0 0 600 180" onPointerDown={(e) => { drawing.current = true; (e.target as Element).setPointerCapture?.(e.pointerId); setPaths((p) => [...p, `M${pt(e)}`]); }}
        onPointerMove={(e) => { if (!drawing.current) return; setPaths((p) => { const c = [...p]; c[c.length - 1] += ` L${pt(e)}`; return c; }); }}
        onPointerUp={() => { drawing.current = false; }}>
        {paths.map((d, i) => <path key={i} d={d} fill="none" stroke="#1E1B18" strokeWidth={3} strokeLinecap="round" strokeLinejoin="round" />)}
      </svg>
    </Modal>
  );
}

function History({ id }: { id: string }) {
  const { data } = useAsync(() => api.get<{ items: { at: string; kind: string; text: string; author?: string }[] }>(`/patients/${id}/timeline`), [id]);
  if (!data) return <Loading />;
  const icon: Record<string, string> = { rdv: "agenda", message_in: "messages", message_out: "messages", message_note: "document", document: "document", facture: "facture", seance: "seance", porte: "porte" };
  return (
    <Card title="Historique complet">
      <div className="list">
        {<Paged items={data.items}>{(pg) => pg.map((x, i) => (
          <div key={i} className="list-item" style={{ cursor: "default", alignItems: "flex-start" }}>
            <Icon name={icon[x.kind] ?? "horloge"} />
            <span className="grow">{x.kind === "rdv" ? `Rendez-vous · ${x.text}` : x.text}{x.author ? <span className="muted small"> · {x.author}</span> : null}</span>
            <span className="small muted mono">{fmt.short(x.at)}</span>
          </div>
        ))}</Paged>}
        {!data.items.length && <Empty icon="horloge" title="Rien pour l'instant" />}
      </div>
    </Card>
  );
}
export { ROLE_LABEL };
