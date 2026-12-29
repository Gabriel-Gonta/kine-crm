import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { fmt, todayISO, useAsync, useLocation } from "../lib/util";
import { Badge, Button, Card, Empty, Field, Loading, Modal, PageHead, Stat, Tabs, useAction, Paged } from "../ui/kit";
import { useMe } from "../App";
import { useRefData } from "./shared";
import { DateInput, MonthInput, Select } from "../ui/controls";

type ToBill = { id: string; start_at: string; kine_id: string; patient_id: string; first_name: string; last_name: string; motif_name: string | null; at_home: number | null };
type Inv = { id: string; number: string; kind: string; issued_on: string; total_cents: number; amo_cents: number; amc_cents: number; patient_cents: number; status: string; fse_status: string; reject_reason: string; first_name: string | null; last_name: string | null; kine_first_name: string; paid_cents: number; patient_id: string };
type InvFull = Inv & { lines: { date: string; code: string; label: string; coef: number; amount_cents: number }[]; payments: { id: string; amount_cents: number; method: string; payer: string; paid_on: string }[]; credits: { id: string; number: string; total_cents: number }[]; simulation: boolean; vitale_mode: string };

const STATUS: Record<string, [string, "sage" | "clay" | "neutral" | "ochre"]> = { emise: ["À encaisser", "clay"], partielle: ["Partiellement payée", "ochre"], payee: ["Payée", "sage"], annulee: ["Annulée", "neutral"] };
const FSE: Record<string, [string, "sage" | "alert" | "ochre" | "neutral"]> = { simulee: ["Simulation", "ochre"], transmise: ["Transmise", "sage"], acceptee: ["Acceptée", "sage"], rejetee: ["Rejetée", "alert"], erreur: ["Erreur", "alert"], a_transmettre: ["À transmettre", "ochre"] };

export default function Facturation() {
  const { query } = useLocation();
  const [tab, setTab] = useState<"a_facturer" | "factures" | "impayes" | "rejets" | "contrats">("a_facturer");
  const [open, setOpen] = useState<string | null>(query.get("facture"));
  const [manual, setManual] = useState(query.get("patient"));
  const [engine, setEngine] = useState("");
  useEffect(() => { api.get<{ engine: string }>("/tariffs").then((r) => setEngine(r.engine)).catch(() => undefined); }, []);
  return (
    <>
      <PageHead kicker={engine === "sandbox" ? "Télétransmission en mode simulation : moteur SESAM-Vitale agréé à raccorder" : "Feuilles de soins, factures et encaissements"} title="Facturation"
        actions={<Button variant="primary" icon="plus" onClick={() => setManual("")}>Facture libre</Button>} />
      <Tabs value={tab} onChange={setTab} items={[{ id: "a_facturer", label: "À facturer" }, { id: "factures", label: "Factures" }, { id: "impayes", label: "Impayés" }, { id: "rejets", label: "Rejets" }, { id: "contrats", label: "Rétrocessions" }]} />
      {tab === "a_facturer" && <ToBillTab onOpen={setOpen} />}
      {tab === "factures" && <InvoicesTab onOpen={setOpen} />}
      {tab === "impayes" && <Unpaid onOpen={setOpen} />}
      {tab === "rejets" && <Rejects onOpen={setOpen} />}
      {tab === "contrats" && <Contracts />}
      {open && <InvoiceModal id={open} onClose={() => setOpen(null)} />}
      {manual !== null && <ManualInvoice patientId={manual} onClose={() => setManual(null)} onCreated={(id) => { setManual(null); setOpen(id); }} />}
    </>
  );
}

function ToBillTab({ onOpen }: { onOpen: (id: string) => void }) {
  const { data, reload } = useAsync(() => api.get<{ items: ToBill[] }>("/billing/to-bill"));
  const [sel, setSel] = useState<string[]>([]);
  const [code, setCode] = useState("AMK");
  const [coef, setCoef] = useState(7.5);
  const [kind, setKind] = useState<"fse" | "facture">("fse");
  const [vitale, setVitale] = useState("carte");
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  const groups = Object.values(data.items.reduce<Record<string, ToBill[]>>((acc, x) => { (acc[`${x.patient_id}|${x.kine_id}`] ||= []).push(x); return acc; }, {}));
  return (
    <>
      <Card title="Cotation">
        <div className="form-grid">
          <Field label="Type"><Select value={kind} onChange={(e) => setKind(e.target.value as "fse" | "facture")}><option value="fse">Feuille de soins (remboursée)</option><option value="facture">Facture hors nomenclature</option></Select></Field>
          <Field label="Lettre clé"><input value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} /></Field>
          <Field label="Coefficient"><input type="number" step={0.1} value={coef} onChange={(e) => setCoef(Number(e.target.value))} /></Field>
          {kind === "fse" && <Field label="Carte Vitale"><Select value={vitale} onChange={(e) => setVitale(e.target.value)}><option value="carte">Lue</option><option value="degrade">Mode dégradé</option><option value="sans_carte">Sans carte</option></Select></Field>}
        </div>
        <p className="small muted">Les montants viennent du tableau des tarifs (Réglages → Tarifs). Une facture = un patient et un kiné ; le déplacement est ajouté pour les soins à domicile.</p>
      </Card>
      {!groups.length ? <Card><Empty icon="valider" title="Tout est facturé" /></Card> : groups.map((g) => {
        const ids = g.map((x) => x.id);
        const on = ids.filter((i) => sel.includes(i));
        return (
          <Card key={ids[0]} title={`${fmt.name(g[0])} · ${g.length} séance${g.length > 1 ? "s" : ""}`} actions={
            <Button small variant="primary" busy={busy} onClick={async () => { const r = await run(() => api.post<{ id?: string; invoice?: null; package_used?: number }>("/invoices/from-appointments", { appointment_ids: on.length ? on : ids, kind, code, coef, vitale_mode: kind === "fse" ? vitale : "" }), "Facture émise"); if (r) { setSel([]); void reload(); if (r.id) onOpen(r.id); } }}>
              Facturer {on.length ? `${on.length} séance(s)` : "tout"}
            </Button>}>
            <div className="list">{<Paged items={g}>{(pg) => pg.map((x) => (
              <label key={x.id} className="list-item check">
                <input type="checkbox" checked={sel.includes(x.id)} onChange={(e) => setSel(e.target.checked ? [...sel, x.id] : sel.filter((s) => s !== x.id))} />
                <span className="grow">{fmt.dateTime(x.start_at)} · {x.motif_name ?? "Séance"}</span>{x.at_home ? <Badge>Domicile</Badge> : null}
              </label>
            ))}</Paged>}</div>
          </Card>
        );
      })}
    </>
  );
}

function InvoicesTab({ onOpen }: { onOpen: (id: string) => void }) {
  const [month, setMonth] = useState(todayISO().slice(0, 7));
  const { data } = useAsync(() => api.get<{ items: Inv[] }>("/invoices", { month }), [month]);
  const total = (data?.items ?? []).reduce((s, i) => s + (i.kind === "avoir" ? -i.total_cents : i.status === "annulee" ? 0 : i.total_cents), 0);
  return (
    <>
      <div className="row gap-m wrap"><Field label="Mois"><MonthInput value={month} onChange={(e) => setMonth(e.target.value)} /></Field><Stat label="Total facturé" value={fmt.euros(total)} /></div>
      <InvoiceTable items={data?.items} onOpen={onOpen} />
    </>
  );
}

function InvoiceTable({ items, onOpen }: { items?: Inv[]; onOpen: (id: string) => void }) {
  if (!items) return <Loading />;
  if (!items.length) return <Card><Empty icon="facture" title="Aucune facture" /></Card>;
  return (
    <Card pad={false}><div className="table-wrap"><table className="table"><thead><tr><th>N°</th><th>Date</th><th>Patient</th><th>Kiné</th><th className="num">Total</th><th className="num">Payé</th><th>Statut</th><th>Télétransmission</th></tr></thead>
      <tbody>{<Paged items={items} table>{(pg) => pg.map((i) => (
        <tr key={i.id} onClick={() => onOpen(i.id)} style={{ cursor: "pointer" }}>
          <td className="mono">{i.number}</td><td>{fmt.short(i.issued_on)}</td><td>{fmt.name(i)}</td><td>{i.kine_first_name}</td>
          <td className="num">{i.kind === "avoir" ? "−" : ""}{fmt.euros(i.total_cents)}</td><td className="num">{fmt.euros(i.paid_cents)}</td>
          <td>{i.kind === "avoir" ? <Badge>Avoir</Badge> : <Badge tone={STATUS[i.status]?.[1]}>{STATUS[i.status]?.[0]}</Badge>}</td>
          <td>{i.kind === "fse" && FSE[i.fse_status] ? <Badge tone={FSE[i.fse_status][1]}>{FSE[i.fse_status][0]}</Badge> : <span className="muted">—</span>}</td>
        </tr>
      ))}</Paged>}</tbody></table></div></Card>
  );
}

function Unpaid({ onOpen }: { onOpen: (id: string) => void }) {
  const { data } = useAsync(() => api.get<{ items: (Inv & { age_days: number; due_cents: number })[]; total_due_cents: number }>("/billing/unpaid"));
  if (!data) return <Loading />;
  const buckets = [["Moins de 30 jours", (d: number) => d < 30], ["30 à 60 jours", (d: number) => d >= 30 && d < 60], ["Plus de 60 jours", (d: number) => d >= 60]] as const;
  return (
    <>
      <div className="grid-4"><Stat label="Reste à encaisser" value={fmt.euros(data.total_due_cents)} tone="clay" />{buckets.map(([l, f]) => <Stat key={l} label={l} value={fmt.euros(data.items.filter((x) => f(x.age_days)).reduce((s, x) => s + x.due_cents, 0))} />)}</div>
      <InvoiceTable items={data.items} onOpen={onOpen} />
    </>
  );
}

function Rejects({ onOpen }: { onOpen: (id: string) => void }) {
  const { data } = useAsync(() => api.get<{ items: Inv[] }>("/billing/rejects"));
  if (!data) return <Loading />;
  if (!data.items.length) return <Card><Empty icon="valider" title="Aucun rejet" /></Card>;
  return <Card title="Feuilles rejetées ou en erreur"><div className="list">{<Paged items={data.items}>{(pg) => pg.map((i) => <button key={i.id} className="list-item" onClick={() => onOpen(i.id)}><span className="mono">{i.number}</span><span className="grow">{fmt.name(i)} · {i.reject_reason}</span><Badge tone="alert">{FSE[i.fse_status]?.[0]}</Badge></button>)}</Paged>}</div></Card>;
}

function InvoiceModal({ id, onClose }: { id: string; onClose: () => void }) {
  const { data: inv, reload } = useAsync(() => api.get<InvFull>(`/invoices/${id}`), [id]);
  const [pay, setPay] = useState({ amount: "", method: "carte", payer: "patient", paid_on: todayISO() });
  const [credit, setCredit] = useState<string | null>(null);
  const { busy, run } = useAction();
  if (!inv) return null;
  const credited = inv.credits.reduce((s, c) => s + c.total_cents, 0);
  const due = inv.total_cents - inv.payments.reduce((s, p) => s + p.amount_cents, 0) - credited;
  return (
    <Modal title={`${inv.kind === "fse" ? "Feuille de soins" : inv.kind === "avoir" ? "Avoir" : "Facture"} ${inv.number}`} onClose={onClose} wide footer={
      <>
        <Button icon="document" onClick={() => window.open(api.url(`/invoices/${id}/print`), "_blank", "noopener")}>Imprimer / PDF</Button>
        <Button icon="messages" busy={busy} onClick={() => run(() => api.post(`/invoices/${id}/send`), "Facture envoyée au patient")}>Envoyer au patient</Button>
        {inv.kind === "fse" && ["rejetee", "erreur", "a_transmettre"].includes(inv.fse_status) && <Button variant="primary" busy={busy} onClick={async () => { await run(() => api.post(`/invoices/${id}/retransmit`), "Renvoyée"); void reload(); }}>Renvoyer</Button>}
        {inv.kind !== "avoir" && inv.status !== "annulee" && <Button variant="danger" onClick={() => setCredit("")}>Faire un avoir</Button>}
      </>
    }>
      {inv.simulation && <div className="error-box">Simulation : aucune feuille n'est réellement transmise à l'Assurance maladie tant que le moteur agréé n'est pas raccordé.</div>}
      <div className="row gap-m wrap between">
        <span><strong>{fmt.name(inv)}</strong> · émise le {fmt.short(inv.issued_on)}</span>
        <span className="row gap-s">{inv.kind !== "avoir" && <Badge tone={STATUS[inv.status]?.[1]}>{STATUS[inv.status]?.[0]}</Badge>}{inv.kind === "fse" && FSE[inv.fse_status] && <Badge tone={FSE[inv.fse_status][1]}>{FSE[inv.fse_status][0]}</Badge>}</span>
      </div>
      {inv.reject_reason ? <div className="error-box">{inv.reject_reason}</div> : null}
      <table className="table"><thead><tr><th>Date</th><th>Acte</th><th className="num">Coef.</th><th className="num">Montant</th></tr></thead>
        <tbody>{inv.lines.map((l, i) => <tr key={i}><td>{l.date ? fmt.short(l.date) : ""}</td><td>{l.code} · {l.label}</td><td className="num">{l.coef}</td><td className="num">{fmt.euros(l.amount_cents)}</td></tr>)}</tbody></table>
      <div className="grid-4">
        <Stat label="Total" value={fmt.euros(inv.total_cents)} />
        {inv.kind === "fse" && <Stat label="Assurance maladie" value={fmt.euros(inv.amo_cents)} />}
        {inv.kind === "fse" && <Stat label="Mutuelle" value={fmt.euros(inv.amc_cents)} />}
        <Stat label="Reste dû" value={fmt.euros(Math.max(due, 0))} tone={due > 0 ? "clay" : "sage"} />
      </div>
      {inv.payments.length > 0 && <div className="list">{inv.payments.map((p) => <div key={p.id} className="list-item" style={{ cursor: "default" }}><span className="grow">{fmt.short(p.paid_on)} · {p.method} ({p.payer === "amo" ? "Assurance maladie" : p.payer === "amc" ? "mutuelle" : "patient"})</span><span className="mono">{fmt.euros(p.amount_cents)}</span></div>)}</div>}
      {inv.credits.map((c) => <span key={c.id} className="small">Avoir {c.number} : −{fmt.euros(c.total_cents)}</span>)}
      {inv.kind !== "avoir" && due > 0 && (
        <div className="card" style={{ background: "var(--lin)", border: 0, padding: 14 }}>
          <strong>Encaisser</strong>
          <div className="form-grid">
            <Field label="Montant (€)"><input inputMode="decimal" value={pay.amount} placeholder={(due / 100).toFixed(2)} onChange={(e) => setPay({ ...pay, amount: e.target.value })} /></Field>
            <Field label="Moyen"><Select value={pay.method} onChange={(e) => setPay({ ...pay, method: e.target.value })}><option value="carte">Carte</option><option value="especes">Espèces</option><option value="cheque">Chèque</option><option value="virement">Virement</option><option value="amo">Assurance maladie</option><option value="amc">Mutuelle</option></Select></Field>
            <Field label="Payé par"><Select value={pay.payer} onChange={(e) => setPay({ ...pay, payer: e.target.value })}><option value="patient">Patient</option><option value="amo">Assurance maladie</option><option value="amc">Mutuelle</option></Select></Field>
            <Field label="Date"><DateInput value={pay.paid_on} onChange={(e) => setPay({ ...pay, paid_on: e.target.value })} /></Field>
          </div>
          <Button variant="dark" busy={busy} onClick={async () => { const cents = Math.round(Number((pay.amount || (due / 100).toFixed(2)).replace(",", ".")) * 100); const r = await run(() => api.post(`/invoices/${id}/payments`, { amount_cents: cents, method: pay.method, payer: pay.payer, paid_on: pay.paid_on }), "Paiement enregistré"); if (r) { setPay({ ...pay, amount: "" }); void reload(); } }}>Enregistrer le paiement</Button>
        </div>
      )}
      {credit !== null && (
        <Modal title="Avoir (annulation)" onClose={() => setCredit(null)} footer={<><Button onClick={() => setCredit(null)}>Retour</Button><Button variant="danger" busy={busy} disabled={credit.length < 3} onClick={async () => { const r = await run(() => api.post(`/invoices/${id}/credit`, { reason: credit }), "Avoir émis"); if (r) { setCredit(null); void reload(); } }}>Émettre l'avoir</Button></>}>
          <p>Une facture ne se supprime jamais : on émet un avoir qui l'annule, avec son propre numéro.</p>
          <Field label="Motif"><input value={credit} onChange={(e) => setCredit(e.target.value)} placeholder="Ex. : erreur de cotation" /></Field>
        </Modal>
      )}
    </Modal>
  );
}

function ManualInvoice({ patientId, onClose, onCreated }: { patientId: string; onClose: () => void; onCreated: (id: string) => void }) {
  const me = useMe();
  const ref = useRefData();
  const [pid, setPid] = useState(patientId);
  const [label, setLabel] = useState("");
  const [q, setQ] = useState("");
  const [list, setList] = useState<{ id: string; first_name: string; last_name: string }[]>([]);
  const [lines, setLines] = useState([{ code: "HN", label: "Séance hors nomenclature", qty: 1, euros: "" }]);
  const [kine, setKine] = useState(me.user.role === "secretariat" ? "" : me.user.id);
  const [pkg, setPkg] = useState(false);
  const [sessions, setSessions] = useState(10);
  const { busy, run } = useAction();
  useEffect(() => { if (patientId) api.get<{ first_name: string; last_name: string }>(`/patients/${patientId}`).then((p) => setLabel(fmt.name(p))).catch(() => undefined); }, [patientId]);
  async function create() {
    if (pkg) {
      const r = await run(() => api.post<{ invoice: { id: string } }>("/packages", { patient_id: pid, label: lines[0].label, total_sessions: sessions, price_cents: Math.round(Number(lines[0].euros.replace(",", ".")) * 100), kine_id: kine || null }), "Forfait créé");
      if (r) onCreated(r.invoice.id);
      return;
    }
    const r = await run(() => api.post<{ id: string }>("/invoices", { kind: "facture", patient_id: pid, kine_id: kine || null, lines: lines.map((l) => ({ code: l.code, label: l.label, qty: l.qty, unit_cents: Math.round(Number(l.euros.replace(",", ".")) * 100) })) }), "Facture émise");
    if (r) onCreated(r.id);
  }
  return (
    <Modal title="Facture libre" onClose={onClose} wide footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" busy={busy} disabled={!pid || !kine} onClick={create}>Émettre</Button></>}>
      <Field label="Patient">{pid ? <div className="row gap-s"><Badge tone="sage">{label || "Patient choisi"}</Badge><Button small onClick={() => setPid("")}>Changer</Button></div> : <><input value={q} onChange={async (e) => { setQ(e.target.value); if (e.target.value.length >= 2) setList((await api.get<{ items: typeof list }>("/patients", { q: e.target.value, limit: 6 })).items); }} />{list.map((p) => <button key={p.id} className="list-item" onClick={() => { setPid(p.id); setLabel(fmt.name(p)); }}>{fmt.name(p)}</button>)}</>}</Field>
      <Field label="Kiné"><Select value={kine} onChange={(e) => setKine(e.target.value)}><option value="">—</option>{ref.users.filter((u) => u.role !== "secretariat").map((u) => <option key={u.id} value={u.id}>{fmt.name(u)}</option>)}</Select></Field>
      <label className="check"><input type="checkbox" checked={pkg} onChange={(e) => setPkg(e.target.checked)} />Forfait de plusieurs séances (payé d'avance, décompté ensuite)</label>
      {lines.map((l, i) => (
        <div key={i} className="form-grid">
          <Field label="Libellé"><input value={l.label} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, label: e.target.value } : x)))} /></Field>
          {!pkg && <Field label="Quantité"><input type="number" min={1} value={l.qty} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, qty: Number(e.target.value) } : x)))} /></Field>}
          <Field label={pkg ? "Prix du forfait (€)" : "Prix unitaire (€)"}><input inputMode="decimal" value={l.euros} onChange={(e) => setLines(lines.map((x, j) => (j === i ? { ...x, euros: e.target.value } : x)))} /></Field>
        </div>
      ))}
      {pkg ? <Field label="Nombre de séances"><input type="number" min={1} max={100} value={sessions} onChange={(e) => setSessions(Number(e.target.value))} /></Field> : <Button small icon="plus" onClick={() => setLines([...lines, { code: "HN", label: "", qty: 1, euros: "" }])}>Ajouter une ligne</Button>}
    </Modal>
  );
}

function Contracts() {
  const me = useMe();
  const ref = useRefData();
  const { data, reload } = useAsync(() => api.get<{ items: { id: string; kind: string; titulaire_first_name: string; other_first_name: string; other_last_name: string; start_on: string; end_on: string; retro_percent: number; retrocessions: { id: string; period_start: string; period_end: string; collected_cents: number; due_cents: number; status: string }[] }[] }>("/contracts"));
  const [form, setForm] = useState<{ kind: string; other_id: string; start_on: string; end_on: string; retro_percent: number } | null>(null);
  const [period, setPeriod] = useState({ start: todayISO().slice(0, 8) + "01", end: todayISO() });
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <>
      <Card title="Contrats et rétrocessions" actions={me.user.role === "titulaire" ? <Button small icon="plus" onClick={() => setForm({ kind: "remplacement", other_id: "", start_on: todayISO(), end_on: todayISO(), retro_percent: 25 })}>Nouveau contrat</Button> : null}>
        <p className="small muted">Le remplaçant ou collaborateur reverse un pourcentage de ce qu'il a encaissé sur la période. Un contrat de remplacement ouvre automatiquement son accès aux dates prévues.</p>
        {!data.items.length ? <Empty icon="equipe" title="Aucun contrat" /> : <Paged items={data.items}>{(pg) => pg.map((c) => (
          <div key={c.id} className="card" style={{ background: "var(--lin)", border: 0 }}>
            <div className="row between wrap"><strong>{c.kind} · {c.other_first_name} {c.other_last_name}</strong><span className="small">{fmt.short(c.start_on)} → {fmt.short(c.end_on)} · {c.retro_percent} %</span></div>
            {c.retrocessions.map((r) => <div key={r.id} className="row between small"><span>{fmt.short(r.period_start)} → {fmt.short(r.period_end)} · encaissé {fmt.euros(r.collected_cents)}</span><span className="row gap-s"><strong>{fmt.euros(r.due_cents)}</strong>{r.status === "paye" ? <Badge tone="sage">Payée</Badge> : me.user.role === "titulaire" ? <Button small onClick={async () => { await run(() => api.post(`/retrocessions/${r.id}/paid`), "Marquée payée"); void reload(); }}>Marquer payée</Button> : <Badge tone="ochre">À payer</Badge>}</span></div>)}
            {me.user.role === "titulaire" && (
              <div className="row gap-s wrap"><DateInput className="input" style={{ width: "auto" }} value={period.start} onChange={(e) => setPeriod({ ...period, start: e.target.value })} aria-label="Début" /><DateInput className="input" style={{ width: "auto" }} value={period.end} onChange={(e) => setPeriod({ ...period, end: e.target.value })} aria-label="Fin" /><Button small busy={busy} onClick={async () => { await run(() => api.post(`/contracts/${c.id}/retrocession`, { period_start: period.start, period_end: period.end }), "Rétrocession calculée"); void reload(); }}>Calculer la rétrocession</Button></div>
            )}
          </div>
        ))}</Paged>}
      </Card>
      {form && (
        <Modal title="Nouveau contrat" onClose={() => setForm(null)} footer={<><Button onClick={() => setForm(null)}>Annuler</Button><Button variant="primary" busy={busy} onClick={async () => { const r = await run(() => api.post("/contracts", { ...form, titulaire_id: me.user.id }), "Contrat créé"); if (r) { setForm(null); void reload(); } }}>Créer</Button></>}>
          <Field label="Type"><Select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}><option value="remplacement">Remplacement</option><option value="collaboration">Collaboration</option><option value="assistanat">Assistanat</option></Select></Field>
          <Field label="Kiné"><Select value={form.other_id} onChange={(e) => setForm({ ...form, other_id: e.target.value })}><option value="">—</option>{ref.users.filter((u) => u.id !== me.user.id && u.role !== "secretariat").map((u) => <option key={u.id} value={u.id}>{fmt.name(u)}</option>)}</Select></Field>
          <div className="form-grid"><Field label="Début"><DateInput value={form.start_on} onChange={(e) => setForm({ ...form, start_on: e.target.value })} /></Field><Field label="Fin"><DateInput value={form.end_on} onChange={(e) => setForm({ ...form, end_on: e.target.value })} /></Field><Field label="Rétrocession (%)"><input type="number" min={0} max={100} value={form.retro_percent} onChange={(e) => setForm({ ...form, retro_percent: Number(e.target.value) })} /></Field></div>
        </Modal>
      )}
    </>
  );
}
