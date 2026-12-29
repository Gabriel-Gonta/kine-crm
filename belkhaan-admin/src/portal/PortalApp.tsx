import { useEffect, useRef, useState, type FormEvent } from "react";
import { portalApi } from "../lib/api";
import { fmt, todayISO, useAsync, useInterval } from "../lib/util";
import { Badge, Button, Card, Empty, ErrorBox, Field, Icon, Loading, Modal, PainScale, Tabs, useAction, Paged } from "../ui/kit";
import { ask, DateInput, Select } from "../ui/controls";

type Me = {
  patient: { id: string; first_name: string; last_name: string }; profiles: { id: string; first_name: string; last_name: string }[];
  cabinet: { name: string; address: string; phone: string; access_instructions: string; late_cancel_hours: number; opening_hours: string };
  next_appointment: PAppt | null; program_id: string | null; pending_review: boolean; booking_blocked: boolean;
};
type PAppt = { id: string; start_at: string; status: string; motif_name: string | null; kine: string; room_name: string | null; home_address: string; label: string };

export default function PortalApp() {
  const [me, setMe] = useState<Me | null>(null);
  const [checked, setChecked] = useState(false);
  const load = () => portalApi.get<Me>("/me").then(setMe).catch(() => setMe(null)).finally(() => setChecked(true));
  useEffect(() => { document.title = "Mon espace patient"; void load(); }, []);
  if (!checked) return <div className="portal"><Loading /></div>;
  if (!me) return <PortalLogin onDone={load} />;
  return <PortalHome me={me} reload={load} onLogout={() => setMe(null)} />;
}

function PortalLogin({ onDone }: { onDone: () => void }) {
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function go(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      if (!sent) { await portalApi.post("/otp", { phone }); setSent(true); }
      else { await portalApi.post("/login", { phone, code }); onDone(); }
    } catch (err) { setError((err as Error).message); } finally { setBusy(false); }
  }
  return (
    <div className="portal" style={{ minHeight: "100dvh", justifyContent: "center" }}>
      <h1 style={{ fontSize: 34 }}>Mon espace patient</h1>
      <p className="muted">Vos rendez-vous, votre code d'entrée, vos exercices et vos factures.</p>
      <Card>
        <ErrorBox error={error} />
        <form className="col gap-m" onSubmit={go}>
          <Field label="Votre numéro de téléphone"><input type="tel" inputMode="tel" autoComplete="tel" required value={phone} disabled={sent} onChange={(e) => setPhone(e.target.value)} placeholder="06 12 34 56 78" /></Field>
          {sent && <Field label="Code reçu par WhatsApp ou SMS" hint="Valable 10 minutes."><input inputMode="numeric" autoComplete="one-time-code" pattern="\d{6}" maxLength={6} required autoFocus className="mono" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} /></Field>}
          <Button variant="primary" type="submit" busy={busy}>{sent ? "Me connecter" : "Recevoir un code"}</Button>
          {sent && <button type="button" className="btn btn-sm" onClick={() => { setSent(false); setCode(""); }}>Changer de numéro</button>}
        </form>
      </Card>
      <p className="small muted">Si votre numéro n'est pas connu du cabinet, aucun code ne vous sera envoyé : appelez-nous.</p>
    </div>
  );
}

function PortalHome({ me, reload, onLogout }: { me: Me; reload: () => void; onLogout: () => void }) {
  const [tab, setTab] = useState<"accueil" | "rdv" | "exercices" | "documents">("accueil");
  const [book, setBook] = useState(false);
  const [codeOpen, setCodeOpen] = useState(false);
  const [msg, setMsg] = useState(false);
  const { run } = useAction();
  const n = me.next_appointment;
  const minutesBefore = n ? (new Date(n.start_at).getTime() - Date.now()) / 60000 : null;
  return (
    <div className="portal">
      <header className="row between">
        <div className="col"><span className="muted small">{me.cabinet.name}</span><h1 style={{ fontSize: 30 }}>Bonjour {me.patient.first_name}</h1></div>
        <Button small onClick={async () => { await run(() => portalApi.post("/logout")); onLogout(); }}>Quitter</Button>
      </header>
      {me.profiles.length > 1 && (
        <div className="row gap-s wrap">{me.profiles.map((p) => <button key={p.id} className="btn btn-sm" aria-pressed={p.id === me.patient.id} onClick={async () => { await run(() => portalApi.post("/switch", { patient_id: p.id })); reload(); }} style={p.id === me.patient.id ? { background: "var(--encre)", color: "var(--lin)" } : undefined}>{p.first_name}</button>)}</div>
      )}
      <Tabs value={tab} onChange={setTab} items={[{ id: "accueil", label: "Accueil" }, { id: "rdv", label: "Rendez-vous" }, { id: "exercices", label: "Exercices" }, { id: "documents", label: "Documents" }]} />
      {tab === "accueil" && (
        <>
          <Card dark>
            <span className="muted small">Prochain rendez-vous</span>
            {n ? (
              <>
                <h2 style={{ fontSize: 26 }}>{n.label}</h2>
                <span>{n.motif_name ?? "Séance"} avec {n.kine}{n.room_name ? ` · ${n.room_name}` : ""}</span>
                {n.home_address ? <span className="row gap-s"><Icon name="domicile" color="#F5EFE6" />À domicile : {n.home_address}</span> : null}
                {!n.home_address && <Button variant="primary" icon="code" onClick={() => setCodeOpen(true)}>{minutesBefore !== null && minutesBefore <= 30 ? "Afficher mon code d'entrée" : "Mon code d'entrée"}</Button>}
              </>
            ) : <p>Aucun rendez-vous prévu.</p>}
          </Card>
          <div className="grid-2" style={{ gridTemplateColumns: "1fr 1fr" }}>
            <button className="card" style={{ cursor: "pointer", textAlign: "left" }} onClick={() => setBook(true)} disabled={me.booking_blocked}><Icon name="agenda" size={28} /><strong>Prendre rendez-vous</strong>{me.booking_blocked && <span className="small muted">Appelez le cabinet</span>}</button>
            <button className="card" style={{ cursor: "pointer", textAlign: "left" }} onClick={() => setTab("exercices")}><Icon name="mouvement" size={28} /><strong>Mes exercices</strong></button>
            <button className="card" style={{ cursor: "pointer", textAlign: "left" }} onClick={() => setMsg(true)}><Icon name="messages" size={28} /><strong>Écrire au cabinet</strong></button>
            <button className="card" style={{ cursor: "pointer", textAlign: "left" }} onClick={() => setTab("documents")}><Icon name="facture" size={28} /><strong>Factures et documents</strong></button>
          </div>
          {me.pending_review && <Review onDone={reload} />}
          <Card title="Venir au cabinet">
            <span>{me.cabinet.address}</span>
            {me.cabinet.opening_hours ? <span className="small muted">{me.cabinet.opening_hours}</span> : null}
            {me.cabinet.access_instructions ? <span className="small">{me.cabinet.access_instructions}</span> : null}
            {me.cabinet.phone ? <a href={`tel:${me.cabinet.phone.replace(/\s/g, "")}`}>{me.cabinet.phone}</a> : null}
            <span className="small muted">En cas d'urgence médicale, appelez le 15.</span>
          </Card>
        </>
      )}
      {tab === "rdv" && <Appointments lateHours={me.cabinet.late_cancel_hours} onBook={() => setBook(true)} blocked={me.booking_blocked} />}
      {tab === "exercices" && (me.program_id ? <Program id={me.program_id} /> : <Card><Empty icon="mouvement" title="Pas encore de programme">Votre kiné vous l'enverra après une séance.</Empty></Card>)}
      {tab === "documents" && <Docs />}
      {book && <Booking onClose={() => setBook(false)} onDone={() => { setBook(false); reload(); }} />}
      {codeOpen && <CodeModal onClose={() => setCodeOpen(false)} />}
      {msg && <MessageModal onClose={() => setMsg(false)} />}
    </div>
  );
}

function CodeModal({ onClose }: { onClose: () => void }) {
  const { data, reload } = useAsync(() => portalApi.get<{ code: string | null; valid_to?: string; next_start_at?: string | null; lead_minutes?: number }>("/code"));
  useInterval(reload, 30000);
  return (
    <Modal title="Code d'entrée" onClose={onClose} footer={<Button variant="primary" onClick={onClose}>Fermer</Button>}>
      {!data ? <Loading /> : data.code ? (
        <>
          <div className="code-big" aria-label={`Code ${data.code.split("").join(" ")}`}>{data.code}</div>
          <p>Tapez ce code sur le clavier à côté de la porte. Il marche une seule fois, jusqu'à {fmt.time(data.valid_to!)}.</p>
        </>
      ) : (
        <p>Votre code s'affichera ici {data.lead_minutes ?? 30} minutes avant votre rendez-vous{data.next_start_at ? ` (${fmt.dateTime(data.next_start_at)})` : ""}. Vous le recevrez aussi par message.</p>
      )}
    </Modal>
  );
}

function Appointments({ lateHours, onBook, blocked }: { lateHours: number; onBook: () => void; blocked: boolean }) {
  const { data, reload } = useAsync(() => portalApi.get<{ upcoming: PAppt[]; past: PAppt[] }>("/appointments"));
  const [cancel, setCancel] = useState<PAppt | null>(null);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <>
      {!blocked && <Button variant="primary" icon="plus" onClick={onBook}>Prendre rendez-vous</Button>}
      <Card title="À venir">
        {!data.upcoming.length ? <span className="muted">Aucun rendez-vous prévu.</span> : <Paged items={data.upcoming}>{(pg) => pg.map((a) => (
          <div key={a.id} className="list-item" style={{ cursor: "default", flexWrap: "wrap" }}>
            <span className="grow col"><strong>{a.label}</strong><span className="small muted">{a.motif_name ?? "Séance"} · {a.kine}</span></span>
            {a.status === "booked" && <Button small onClick={async () => { await run(() => portalApi.post(`/appointments/${a.id}/confirm`), "Merci, c'est confirmé"); void reload(); }}>Je confirme</Button>}
            {a.status === "confirmed" && <Badge tone="sage">Confirmé</Badge>}
            <Button small onClick={() => setCancel(a)}>Annuler</Button>
          </div>
        ))}</Paged>}
      </Card>
      <Card title="Passés">{<Paged items={data.past}>{(pg) => pg.map((a) => <span key={a.id} className="small">{a.label} · {a.kine}</span>)}</Paged>}{!data.past.length && <span className="muted">—</span>}</Card>
      {cancel && (
        <Modal title="Annuler ce rendez-vous ?" onClose={() => setCancel(null)} footer={<><Button onClick={() => setCancel(null)}>Garder</Button><Button variant="danger" busy={busy} onClick={async () => { const r = await run(() => portalApi.post<{ late: boolean }>(`/appointments/${cancel.id}/cancel`), "Rendez-vous annulé"); if (r) { setCancel(null); void reload(); } }}>Annuler le rendez-vous</Button></>}>
          <p>{cancel.label} avec {cancel.kine}.</p>
          {new Date(cancel.start_at).getTime() - Date.now() < lateHours * 3600000 ? <p className="error-box">Moins de {lateHours} h avant : l'annulation sera notée comme tardive.</p> : null}
          <p className="small muted">Le créneau sera proposé à un autre patient en attente.</p>
        </Modal>
      )}
    </>
  );
}

function Booking({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const motifs = useAsync(() => portalApi.get<{ items: { id: string; name: string; duration_min: number }[]; kines: { id: string; first_name: string; last_name: string; specialties: string }[] }>("/motifs"));
  const [motif, setMotif] = useState("");
  const [kine, setKine] = useState("");
  const [day, setDay] = useState(todayISO());
  const [slots, setSlots] = useState<{ start_at: string; kine_id: string; kine: string }[] | null>(null);
  const { busy, run } = useAction();
  useEffect(() => { if (!motif) return; setSlots(null); portalApi.get<{ items: typeof slots }>("/slots", { motif_id: motif, kine_id: kine, day }).then((r) => setSlots(r.items)).catch(() => setSlots([])); }, [motif, kine, day]);
  const byDay = (slots ?? []).reduce<Record<string, NonNullable<typeof slots>>>((acc, s) => { (acc[s.start_at.slice(0, 10)] ||= []).push(s); return acc; }, {});
  return (
    <Modal title="Prendre rendez-vous" onClose={onClose}>
      {!motifs.data ? <Loading /> : (
        <>
          <Field label="Pour quoi ?"><Select value={motif} onChange={(e) => setMotif(e.target.value)}><option value="">Choisir…</option>{motifs.data.items.map((m) => <option key={m.id} value={m.id}>{m.name} ({m.duration_min} min)</option>)}</Select></Field>
          <Field label="Avec"><Select value={kine} onChange={(e) => setKine(e.target.value)}><option value="">Le premier disponible</option>{motifs.data.kines.map((k) => <option key={k.id} value={k.id}>{k.first_name} {k.last_name}{k.specialties ? ` · ${k.specialties}` : ""}</option>)}</Select></Field>
          <Field label="À partir du"><DateInput min={todayISO()} value={day} onChange={(e) => setDay(e.target.value)} /></Field>
          {motif && (slots === null ? <Loading /> : !slots.length ? <p className="muted">Pas de créneau libre sur ces 2 semaines. Écrivez-nous pour être sur la liste d'attente.</p> : (
            <div className="col gap-m">{Object.entries(byDay).map(([d, list]) => (
              <div key={d} className="col gap-xs"><strong>{fmt.day(d)}</strong><div className="row gap-xs wrap">{list.map((s) => <Button key={s.start_at + s.kine_id} small busy={busy} onClick={async () => { const r = await run(() => portalApi.post<{ label: string }>("/book", { start_at: s.start_at, kine_id: s.kine_id, motif_id: motif }), "Rendez-vous réservé"); if (r) onDone(); }}>{fmt.hm(s.start_at)}{kine ? "" : ` · ${s.kine}`}</Button>)}</div></div>
            ))}</div>
          ))}
        </>
      )}
    </Modal>
  );
}

type Prog = { id: string; name: string; pain_alert_threshold: number; items: { id: string; title: string; instructions: string; sets: number; reps: string; note: string; video_doc_id: string | null; duration_s: number; equipment: string }[]; logs: { logged_on: string; completed: number; pain: number | null }[] };
function Program({ id }: { id: string }) {
  const { data, reload } = useAsync(() => portalApi.get<Prog>(`/programs/${id}`), [id]);
  const [pain, setPain] = useState<number | null>(null);
  const [comment, setComment] = useState("");
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  const doneToday = data.logs.some((l) => l.logged_on === todayISO() && l.completed);
  const last7 = Array.from({ length: 7 }, (_, i) => { const d = new Date(); d.setDate(d.getDate() - (6 - i)); return d.toLocaleDateString("sv-SE"); });
  return (
    <>
      <Card title={data.name}>
        <div className="row gap-xs">{last7.map((d) => { const ok = data.logs.some((l) => l.logged_on === d && l.completed); return <span key={d} title={fmt.short(d)} style={{ flex: 1, height: 10, borderRadius: 6, background: ok ? "var(--sauge)" : "var(--trait-2)" }} />; })}</div>
        <span className="small muted">Vos 7 derniers jours</span>
      </Card>
      {data.items.map((it, i) => (
        <Card key={it.id}>
          <div style={{ aspectRatio: "16/10", borderRadius: 16, background: "var(--encre)", overflow: "hidden", display: "grid", placeItems: "center" }}>
            {it.video_doc_id ? <video src={portalApi.url(`/exercise-video/${it.video_doc_id}`)} controls loop playsInline muted preload="metadata" style={{ width: "100%", height: "100%", objectFit: "contain" }} /> : <Icon name="mouvement" size={56} color="#E9E1D5" />}
          </div>
          <h3>{i + 1}. {it.title}</h3>
          <Badge tone="ink">{it.sets} × {it.reps}</Badge>
          <p>{it.instructions}</p>
          {it.note ? <p className="small"><strong>Conseil du kiné : </strong>{it.note}</p> : null}
          {it.equipment ? <span className="small muted">Matériel : {it.equipment}</span> : null}
        </Card>
      ))}
      <Card title={doneToday ? "Bravo, c'est fait pour aujourd'hui" : "J'ai fait mes exercices"}>
        <PainScale label="Douleur pendant les exercices" value={pain} onChange={setPain} />
        <Field label="Un commentaire pour votre kiné ? (facultatif)"><input value={comment} onChange={(e) => setComment(e.target.value)} /></Field>
        <Button variant="primary" icon="valider" busy={busy} onClick={async () => { const r = await run(() => portalApi.post(`/programs/${id}/log`, { completed: true, pain, comment }), "Enregistré, merci !"); if (r) void reload(); }}>{doneToday ? "Mettre à jour" : "C'est fait"}</Button>
        {pain !== null && pain >= data.pain_alert_threshold && <p className="error-box">Votre kiné sera prévenu. Si la douleur est forte ou inhabituelle, arrêtez l'exercice et contactez le cabinet.</p>}
      </Card>
    </>
  );
}

type PDoc = { id: string; kind: string; filename: string; mime: string; size: number; validated: number; created_at: string; mine: boolean; deletable: boolean };
type PPresc = { id: string; title: string; prescription_date: string; sessions_prescribed: number; sessions_done: number; status: string; prescriber: string | null };

const DOC_LABEL: Record<string, string> = {
  ordonnance: "Ordonnance", mutuelle: "Carte de mutuelle", attestation_droits: "Attestation de droits (Carte Vitale)",
  imagerie: "Imagerie (radio, IRM…)", compte_rendu: "Compte rendu médical", bilan: "Bilan", consentement: "Consentement signé", autre: "Autre document",
};
const DOC_HINT: Record<string, string> = {
  ordonnance: "Celle de votre médecin pour les séances de kiné.", mutuelle: "Recto de la carte, pour le tiers payant.",
  attestation_droits: "Téléchargeable sur ameli.fr ou en pharmacie.", imagerie: "Le compte rendu suffit, pas besoin des images.",
  compte_rendu: "Chirurgien, médecin du sport…", autre: "Tout ce qui peut aider votre kiné.",
};
const DOC_ICON: Record<string, string> = { ordonnance: "document", mutuelle: "carte", attestation_droits: "carte", imagerie: "document", compte_rendu: "document", autre: "document" };

function DocRow({ d, onDelete }: { d: PDoc; onDelete: () => void }) {
  return (
    <div className="pdoc">
      <span className="pdoc-ico"><Icon name={DOC_ICON[d.kind] ?? "document"} size={22} /></span>
      <a className="pdoc-main" href={portalApi.url(`/documents/${d.id}/file`)} target="_blank" rel="noopener noreferrer">
        <strong>{DOC_LABEL[d.kind] ?? "Document"}</strong>
        <span className="small muted">{d.filename} · {fmt.short(d.created_at)}</span>
      </a>
      {d.mine ? (d.validated ? <Badge tone="sage">Vérifié</Badge> : <Badge tone="ochre">En vérification</Badge>) : <Badge>Du cabinet</Badge>}
      {d.deletable ? <button className="icon-btn" aria-label="Retirer ce document" title="Retirer" onClick={onDelete}>✕</button> : null}
    </div>
  );
}

function Docs() {
  const docs = useAsync(() => portalApi.get<{ items: PDoc[]; prescriptions: PPresc[]; kinds: string[] }>("/documents"));
  const inv = useAsync(() => portalApi.get<{ items: { id: string; number: string; kind: string; issued_on: string; total_cents: number; status: string }[] }>("/invoices"));
  const [adding, setAdding] = useState<string | null>(null);
  const { run } = useAction();
  const items = docs.data?.items ?? [];
  const groups = [
    { title: "Mes ordonnances", kinds: ["ordonnance"], add: "ordonnance", empty: "Ajoutez l'ordonnance de votre médecin : vous n'aurez pas à l'apporter." },
    { title: "Mutuelle et Sécurité sociale", kinds: ["mutuelle", "attestation_droits"], add: "mutuelle", empty: "Ajoutez votre carte de mutuelle pour ne pas avancer la part mutuelle (tiers payant)." },
    { title: "Autres documents", kinds: null, add: "autre", empty: "Comptes rendus, imagerie… et les documents que le cabinet partage avec vous." },
  ];
  const del = async (d: PDoc) => {
    if (!(await ask(`Retirer « ${DOC_LABEL[d.kind] ?? d.filename} » ?`, "Retirer"))) return;
    await run(() => portalApi.del(`/documents/${d.id}`), "Document retiré");
    void docs.reload();
  };
  return (
    <>
      <p className="small muted" style={{ padding: "0 4px" }}>Envoyez vos documents en photo ou en PDF, depuis votre téléphone ou votre ordinateur. Seuls votre kiné et le secrétariat du cabinet y ont accès.</p>
      {!docs.data ? <Loading /> : groups.map((g) => {
        const list = items.filter((d) => (g.kinds ? g.kinds.includes(d.kind) : !["ordonnance", "mutuelle", "attestation_droits"].includes(d.kind)));
        const presc = g.add === "ordonnance" ? docs.data!.prescriptions : [];
        return (
          <Card key={g.title} title={g.title} actions={<Button small icon="plus" onClick={() => setAdding(g.add)}>Ajouter</Button>}>
            {presc.map((p) => (
              <div key={p.id} className="presc">
                <div className="col" style={{ gap: 2, minWidth: 0 }}>
                  <strong>{p.title}</strong>
                  <span className="small muted">{p.prescription_date ? `Prescrite le ${fmt.short(p.prescription_date)}` : "Date de prescription à compléter"}{p.prescriber ? ` · ${p.prescriber}` : ""}</span>
                </div>
                {p.sessions_prescribed ? (
                  <div className="presc-count">
                    <span className="mono"><strong>{p.sessions_done}</strong> / {p.sessions_prescribed} séances</span>
                    <span className="presc-bar"><i style={{ width: `${Math.min(100, (p.sessions_done / p.sessions_prescribed) * 100)}%` }} /></span>
                  </div>
                ) : null}
                {p.status !== "ouvert" ? <Badge>Terminée</Badge> : null}
              </div>
            ))}
            {<Paged items={list}>{(pg) => pg.map((d) => <DocRow key={d.id} d={d} onDelete={() => void del(d)} />)}</Paged>}
            {!list.length && !presc.length ? <p className="muted small">{g.empty}</p> : null}
          </Card>
        );
      })}
      <Card title="Factures">
        {!inv.data ? <Loading /> : !inv.data.items.length ? <span className="muted">Aucune facture.</span> : <Paged items={inv.data.items}>{(pg) => pg.map((i) => (
          <a key={i.id} className="list-item" href={portalApi.url(`/invoices/${i.id}/print`)} target="_blank" rel="noopener noreferrer">
            <Icon name="facture" /><span className="grow">{i.kind === "avoir" ? "Avoir" : "Facture"} {i.number} · {fmt.short(i.issued_on)}</span><span className="mono">{fmt.euros(i.total_cents)}</span>
          </a>
        ))}</Paged>}
      </Card>
      {adding !== null && docs.data ? <AddDoc kinds={docs.data.kinds} initial={adding} onClose={() => setAdding(null)} onDone={() => { setAdding(null); void docs.reload(); }} /> : null}
    </>
  );
}

function AddDoc({ kinds, initial, onClose, onDone }: { kinds: string[]; initial: string; onClose: () => void; onDone: () => void }) {
  const [kind, setKind] = useState(initial || "ordonnance");
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState("");
  const [over, setOver] = useState(false);
  const { run, busy } = useAction();
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!file || !file.type.startsWith("image/")) { setPreview(""); return; }
    const u = URL.createObjectURL(file);
    setPreview(u);
    return () => URL.revokeObjectURL(u);
  }, [file]);
  const pickFile = (f: File | undefined | null) => { if (f) setFile(f); };
  async function send() {
    if (!file) return;
    const form = new FormData();
    form.append("kind", kind);
    form.append("file", file);
    const r = await run(() => portalApi.upload("/documents", form), "Document envoyé au cabinet");
    if (r) onDone();
  }
  return (
    <Modal title="Ajouter un document" onClose={onClose} footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" busy={busy} disabled={!file} onClick={send}>Envoyer au cabinet</Button></>}>
      <span className="field-label">Quel document ?</span>
      <div className="kind-grid" role="radiogroup" aria-label="Type de document">
        {kinds.map((k) => (
          <button key={k} type="button" role="radio" aria-checked={kind === k} className={`kind-tile ${kind === k ? "is-on" : ""}`} onClick={() => setKind(k)}>
            <Icon name={DOC_ICON[k] ?? "document"} size={22} />
            <strong>{DOC_LABEL[k] ?? k}</strong>
            <span className="small muted">{DOC_HINT[k]}</span>
          </button>
        ))}
      </div>
      <input ref={input} type="file" hidden accept="image/jpeg,image/png,image/webp,application/pdf" onChange={(e) => { pickFile(e.target.files?.[0]); e.target.value = ""; }} />
      <button type="button" className={`dropzone ${over ? "is-over" : ""} ${file ? "has-file" : ""}`} onClick={() => input.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); pickFile(e.dataTransfer.files?.[0]); }}>
        {file ? (
          <>
            {preview ? <img src={preview} alt="" className="dz-preview" /> : <Icon name="document" size={34} />}
            <span className="col" style={{ gap: 2, alignItems: "flex-start", minWidth: 0 }}>
              <strong className="dz-name">{file.name}</strong>
              <span className="small muted">{file.size < 1024 * 1024 ? `${Math.max(1, Math.round(file.size / 1024))} Ko` : `${(file.size / 1024 / 1024).toFixed(1)} Mo`} · toucher pour changer</span>
            </span>
          </>
        ) : (
          <>
            <Icon name="plus" size={28} />
            <span className="col" style={{ gap: 2, alignItems: "flex-start" }}>
              <strong>Prendre une photo ou choisir un fichier</strong>
              <span className="small muted">PDF, JPEG, PNG ou WebP · bien à plat, sans reflet</span>
            </span>
          </>
        )}
      </button>
    </Modal>
  );
}

function Review({ onDone }: { onDone: () => void }) {
  const [score, setScore] = useState(0);
  const [comment, setComment] = useState("");
  const [google, setGoogle] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const { busy, run } = useAction();
  if (done) return <Card><strong>Merci pour votre retour !</strong>{google ? <a href={google} target="_blank" rel="noopener noreferrer">Vous pouvez aussi laisser un avis public sur Google</a> : null}<Button small onClick={onDone}>Fermer</Button></Card>;
  return (
    <Card title="Votre prise en charge est terminée : qu'en avez-vous pensé ?">
      <div className="row gap-s" role="radiogroup" aria-label="Note de 1 à 5">{[1, 2, 3, 4, 5].map((n) => <button key={n} role="radio" aria-checked={score === n} className="pain-dot" style={{ flex: 1, background: n <= score ? "var(--ocre)" : undefined }} onClick={() => setScore(n)}>{n}</button>)}</div>
      <Field label="Un commentaire ?"><textarea value={comment} onChange={(e) => setComment(e.target.value)} /></Field>
      <Button variant="primary" busy={busy} disabled={!score} onClick={async () => { const r = await run(() => portalApi.post<{ google_review_url: string | null }>("/review", { score, comment })); if (r) { setGoogle(r.google_review_url); setDone(true); } }}>Envoyer</Button>
    </Card>
  );
}

function MessageModal({ onClose }: { onClose: () => void }) {
  const [text, setText] = useState("");
  const { busy, run } = useAction();
  return (
    <Modal title="Écrire au cabinet" onClose={onClose} footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" busy={busy} disabled={!text.trim()} onClick={async () => { const r = await run(() => portalApi.post("/message", { body: text }), "Message envoyé"); if (r) onClose(); }}>Envoyer</Button></>}>
      <p className="small muted">Pour une question administrative ou d'organisation. Pas pour une urgence : appelez le 15.</p>
      <textarea className="input" value={text} onChange={(e) => setText(e.target.value)} />
    </Modal>
  );
}
