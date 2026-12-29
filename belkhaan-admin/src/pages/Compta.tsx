import { useRef, useState } from "react";
import { api } from "../lib/api";
import { fmt, todayISO, useAsync } from "../lib/util";
import { Badge, Bars, Button, Card, Empty, Field, Loading, Modal, PageHead, Stat, Tabs, useAction, Paged } from "../ui/kit";
import { useMe } from "../App";
import { DateInput, MonthInput, Select, ask, tell } from "../ui/controls";

type Cat = { key: string; line: string; account: string; label: string };
type Tx = { id: string; account_id: string; account_label: string; booked_on: string; label: string; amount_cents: number; category: string; category_source: string; status: string; receipt_doc_id: string | null; matched_invoice_ids: string[] };
type Summary = { year: number; by_category: Record<string, number>; lines_2035: Record<string, number>; recettes_cents: number; depenses_cents: number; benefice_cents: number; livre_recettes_cents: number; scm_share_cents: number; amortissements_cents: number; to_review: number; missing_receipts: number };

export default function Compta() {
  const [tab, setTab] = useState<"synthese" | "operations" | "recettes" | "immobilisations" | "communs">("synthese");
  const [year, setYear] = useState(new Date().getFullYear());
  const cats = useAsync(() => api.get<{ items: Cat[] }>("/accounting/categories"));
  return (
    <>
      <PageHead kicker="Comptabilité libérale (BNC) · chacun ne voit que la sienne" title="Comptabilité" actions={
        <>
          <Select className="input" style={{ width: "auto" }} value={year} onChange={(e) => setYear(Number(e.target.value))} aria-label="Année">{[0, 1, 2].map((d) => <option key={d}>{new Date().getFullYear() - d}</option>)}</Select>
          <Button icon="document" onClick={() => window.open(api.url(`/accounting/fec?year=${year}`), "_blank", "noopener")}>Export FEC</Button>
        </>
      } />
      <Tabs value={tab} onChange={setTab} items={[{ id: "synthese", label: "Synthèse 2035" }, { id: "operations", label: "Banque" }, { id: "recettes", label: "Livre des recettes" }, { id: "immobilisations", label: "Immobilisations" }, { id: "communs", label: "Frais communs" }]} />
      {tab === "synthese" && <Synthese year={year} cats={cats.data?.items ?? []} />}
      {tab === "operations" && <Operations year={year} cats={cats.data?.items ?? []} />}
      {tab === "recettes" && <Recettes year={year} />}
      {tab === "immobilisations" && <Assets year={year} />}
      {tab === "communs" && <Shared year={year} />}
    </>
  );
}

function Synthese({ year, cats }: { year: number; cats: Cat[] }) {
  const { data } = useAsync(() => api.get<Summary>("/accounting/summary", { year }), [year]);
  if (!data) return <Loading />;
  const label = Object.fromEntries(cats.map((c) => [c.key, c.label]));
  const expenses = Object.entries(data.by_category).filter(([, v]) => v < 0).map(([k, v]) => ({ label: label[k] ?? k, value: -v })).sort((a, b) => b.value - a.value);
  const LINES: Record<string, string> = { AA: "Recettes encaissées", AE: "Produits financiers", BA: "Achats", BD: "Rétrocessions versées", BG: "Loyers et charges locatives", BH: "Entretien, petit matériel, assurances", BJ: "Frais de véhicule et déplacements", BM: "Autres frais de gestion", BN: "Frais financiers", BS: "Taxes", BT: "Cotisations sociales", BV: "CSG déductible", CH: "Dotation aux amortissements" };
  return (
    <>
      <div className="grid-4">
        <Stat label="Recettes" value={fmt.euros(data.recettes_cents)} tone="sage" hint={`Livre des recettes : ${fmt.euros(data.livre_recettes_cents)}`} />
        <Stat label="Dépenses" value={fmt.euros(data.depenses_cents)} />
        <Stat label="Bénéfice estimé" value={fmt.euros(data.benefice_cents)} tone="clay" />
        <Stat label="À vérifier" value={data.to_review} hint={`${data.missing_receipts} justificatif(s) manquant(s)`} tone={data.to_review ? "alert" : undefined} />
      </div>
      <div className="grid-2">
        <Card title="Dépenses par poste">{expenses.length ? <Bars items={expenses} format={(v) => fmt.euros(v)} /> : <Empty icon="compta" title="Importez un relevé bancaire" />}</Card>
        <Card title={`Lignes de la déclaration 2035 (${year})`}>
          <table className="table"><tbody>{Object.entries(data.lines_2035).sort().map(([k, v]) => <tr key={k}><td className="mono">{k}</td><td>{LINES[k] ?? k}</td><td className="num">{fmt.euros(v)}</td></tr>)}</tbody></table>
          <p className="small muted">Aide à la préparation : à valider avec votre comptable ou votre AGA avant de déclarer.</p>
        </Card>
      </div>
    </>
  );
}

function Operations({ year, cats }: { year: number; cats: Cat[] }) {
  const me = useMe();
  const accounts = useAsync(() => api.get<{ items: { id: string; label: string; iban_last4: string; balance_cents: number; to_review: number; is_shared: number }[] }>("/accounting/accounts"));
  const [acc, setAcc] = useState("");
  const [status, setStatus] = useState("");
  const tx = useAsync(() => api.get<{ items: Tx[] }>("/accounting/transactions", { account_id: acc, status, year }), [acc, status, year]);
  const [newAcc, setNewAcc] = useState(false);
  const [match, setMatch] = useState<Tx | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const receiptRef = useRef<HTMLInputElement>(null);
  const [receiptFor, setReceiptFor] = useState<string | null>(null);
  const { busy, run } = useAction();
  const label = Object.fromEntries(cats.map((c) => [c.key, c.label]));
  async function importFile(f: File) {
    if (!acc) return void tell("Choisissez d'abord le compte.");
    const fd = new FormData();
    fd.append("file", f);
    const r = await run(() => api.upload<{ imported: number; skipped: number }>(`/accounting/accounts/${acc}/import`, fd));
    if (r) { void tell(`${r.imported} opération(s) importée(s), ${r.skipped} déjà présente(s).`); void tx.reload(); void accounts.reload(); }
  }
  async function attach(f: File) {
    const fd = new FormData();
    fd.append("file", f);
    fd.append("kind", "facture_fournisseur");
    const d = await run(() => api.upload<{ id: string }>("/documents", fd));
    if (d && receiptFor) { await run(() => api.patch(`/accounting/transactions/${receiptFor}`, { receipt_doc_id: d.id }), "Justificatif joint"); void tx.reload(); }
  }
  return (
    <>
      <div className="row gap-s wrap">
        {(accounts.data?.items ?? []).map((a) => <button key={a.id} className="btn" aria-pressed={acc === a.id} onClick={() => setAcc(acc === a.id ? "" : a.id)} style={acc === a.id ? { background: "var(--encre)", color: "var(--lin)" } : undefined}>{a.label}{a.iban_last4 ? ` ••${a.iban_last4}` : ""} · <span className="mono">{fmt.euros(a.balance_cents)}</span>{a.to_review ? <Badge tone="clay">{a.to_review}</Badge> : null}</button>)}
        <Button icon="plus" onClick={() => setNewAcc(true)}>Compte</Button>
        <span className="grow" />
        <Select className="input" style={{ width: "auto" }} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Statut"><option value="">Toutes</option><option value="a_verifier">À vérifier</option><option value="valide">Validées</option></Select>
        <Button icon="document" busy={busy} onClick={() => fileRef.current?.click()} disabled={!acc}>Importer un relevé (CSV, OFX)</Button>
        {acc && <Button busy={busy} onClick={async () => { await run(() => api.post(`/accounting/transactions/validate-all?account_id=${acc}`), "Opérations catégorisées validées"); void tx.reload(); }}>Tout valider</Button>}
        <input ref={fileRef} type="file" accept=".csv,.ofx,.qfx,.txt" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) void importFile(f); e.target.value = ""; }} />
        <input ref={receiptRef} type="file" accept=".pdf,.png,.jpg,.jpeg,.webp" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) void attach(f); e.target.value = ""; }} />
      </div>
      <Card pad={false}>
        {!tx.data ? <div style={{ padding: 20 }}><Loading /></div> : !tx.data.items.length ? <Empty icon="compta" title="Aucune opération">Exportez le relevé depuis votre banque (CSV ou OFX) et importez-le ici.</Empty> : (
          <div className="table-wrap"><table className="table"><thead><tr><th>Date</th><th>Libellé</th><th className="num">Montant</th><th>Catégorie</th><th>Justificatif</th><th /></tr></thead>
            <tbody>{<Paged items={tx.data.items} table>{(pg) => pg.map((t) => (
              <tr key={t.id}>
                <td className="mono">{fmt.short(t.booked_on)}</td>
                <td style={{ maxWidth: 320 }}>{t.label}</td>
                <td className="num" style={{ color: t.amount_cents > 0 ? "var(--sauge)" : undefined }}>{fmt.euros(t.amount_cents)}</td>
                <td>
                  <Select className="input" style={{ minHeight: 34, width: 220 }} value={t.category} aria-label="Catégorie" onChange={async (e) => { const remember = await ask("Appliquer automatiquement cette catégorie aux prochaines opérations au libellé semblable ?"); await run(() => api.patch(`/accounting/transactions/${t.id}`, { category: e.target.value, status: "valide", remember })); void tx.reload(); }}>
                    <option value="">À classer</option>{cats.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
                  </Select>
                  {t.category_source === "ia" && t.status === "a_verifier" ? <span className="small muted"> · proposé par l'IA</span> : null}
                </td>
                <td>{t.receipt_doc_id ? <a href={api.url(`/documents/${t.receipt_doc_id}/file`)} target="_blank" rel="noopener noreferrer">Voir</a> : t.amount_cents < 0 ? <Button small onClick={() => { setReceiptFor(t.id); receiptRef.current?.click(); }}>Joindre</Button> : null}</td>
                <td>{t.amount_cents > 0 && !t.matched_invoice_ids.length ? <Button small onClick={() => setMatch(t)}>Rapprocher</Button> : t.status === "valide" ? <Badge tone="sage">OK</Badge> : <Badge tone="ochre">{label[t.category] ? "À valider" : "À classer"}</Badge>}</td>
              </tr>
            ))}</Paged>}</tbody></table></div>
        )}
      </Card>
      {newAcc && <NewAccount canShare={me.user.role === "titulaire"} onClose={() => setNewAcc(false)} onDone={accounts.reload} />}
      {match && <MatchModal tx={match} onClose={() => setMatch(null)} onDone={tx.reload} />}
    </>
  );
}

function NewAccount({ canShare, onClose, onDone }: { canShare: boolean; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ label: "", iban_last4: "", is_shared: false });
  const { busy, run } = useAction();
  return (
    <Modal title="Nouveau compte bancaire" onClose={onClose} footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" busy={busy} onClick={async () => { const r = await run(() => api.post("/accounting/accounts", f), "Compte ajouté"); if (r) { onDone(); onClose(); } }}>Ajouter</Button></>}>
      <Field label="Nom"><input value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} placeholder="Ex. : Compte pro Crédit Agricole" /></Field>
      <Field label="4 derniers chiffres de l'IBAN" hint="Jamais l'IBAN complet."><input className="mono" maxLength={4} value={f.iban_last4} onChange={(e) => setF({ ...f, iban_last4: e.target.value.replace(/\D/g, "") })} /></Field>
      {canShare && <label className="check"><input type="checkbox" checked={f.is_shared} onChange={(e) => setF({ ...f, is_shared: e.target.checked })} />Compte commun du cabinet (SCM)</label>}
    </Modal>
  );
}

function MatchModal({ tx, onClose, onDone }: { tx: Tx; onClose: () => void; onDone: () => void }) {
  const { data } = useAsync(() => api.get<{ items: { id: string; number: string; issued_on: string; total_cents: number; amo_cents: number; amc_cents: number; paid_cents: number; first_name: string | null; last_name: string | null }[] }>(`/accounting/transactions/${tx.id}/matches`));
  const [sel, setSel] = useState<string[]>([]);
  const { busy, run } = useAction();
  return (
    <Modal title={`Rapprocher ${fmt.euros(tx.amount_cents)}`} onClose={onClose} wide footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" busy={busy} disabled={!sel.length} onClick={async () => { const r = await run(() => api.post<{ payments: number; unallocated_cents: number }>(`/accounting/transactions/${tx.id}/match`, { invoice_ids: sel }), "Paiements enregistrés"); if (r) { onDone(); onClose(); } }}>Rapprocher</Button></>}>
      <p className="small muted">{tx.label} · {fmt.short(tx.booked_on)}. Cochez les factures payées par ce virement (CPAM, mutuelle ou patient).</p>
      {!data ? <Loading /> : !data.items.length ? <Empty icon="facture" title="Aucune facture en attente" /> : (
        <div className="list">{<Paged items={data.items}>{(pg) => pg.map((i) => (
          <label key={i.id} className="list-item check"><input type="checkbox" checked={sel.includes(i.id)} onChange={(e) => setSel(e.target.checked ? [...sel, i.id] : sel.filter((x) => x !== i.id))} /><span className="mono">{i.number}</span><span className="grow">{fmt.name(i)} · {fmt.short(i.issued_on)}</span><span className="mono">reste {fmt.euros(i.total_cents - i.paid_cents)}</span></label>
        ))}</Paged>}</div>
      )}
    </Modal>
  );
}

function Recettes({ year }: { year: number }) {
  const { data } = useAsync(() => api.get<{ items: { paid_on: string; amount_cents: number; method: string; payer: string; number: string; last_name: string | null; first_name: string | null }[]; total_cents: number }>("/accounting/receipts-book", { year }), [year]);
  if (!data) return <Loading />;
  return (
    <Card title={`Livre des recettes ${year} · ${fmt.euros(data.total_cents)}`} actions={<Button small onClick={() => window.print()}>Imprimer</Button>}>
      {!data.items.length ? <Empty icon="euro" title="Aucune recette encaissée" /> : (
        <div className="table-wrap"><table className="table"><thead><tr><th>Date</th><th>Pièce</th><th>Patient</th><th>Payeur</th><th>Mode</th><th className="num">Montant</th></tr></thead>
          <tbody>{<Paged items={data.items} table>{(pg) => pg.map((r, i) => <tr key={i}><td className="mono">{fmt.short(r.paid_on)}</td><td className="mono">{r.number}</td><td>{r.last_name} {r.first_name?.[0]}.</td><td>{r.payer === "amo" ? "Assurance maladie" : r.payer === "amc" ? "Mutuelle" : "Patient"}</td><td>{r.method}</td><td className="num">{fmt.euros(r.amount_cents)}</td></tr>)}</Paged>}</tbody></table></div>
      )}
    </Card>
  );
}

function Assets({ year }: { year: number }) {
  const me = useMe();
  const { data, reload } = useAsync(() => api.get<{ items: { id: string; label: string; acquired_on: string; amount_cents: number; years: number; is_shared: number; amortization_year_cents: number }[] }>("/accounting/assets", { year }), [year]);
  const [f, setF] = useState<{ label: string; acquired_on: string; euros: string; years: number; is_shared: boolean } | null>(null);
  const { busy, run } = useAction();
  return (
    <Card title="Immobilisations et amortissements" actions={<Button small icon="plus" onClick={() => setF({ label: "", acquired_on: todayISO(), euros: "", years: 5, is_shared: false })}>Ajouter</Button>}>
      <p className="small muted">Au-delà de 500 € HT, le matériel s'amortit sur sa durée d'usage (table, appareil d'électrothérapie, ordinateur…).</p>
      {!data ? <Loading /> : !data.items.length ? <Empty icon="compta" title="Aucune immobilisation" /> : (
        <table className="table"><thead><tr><th>Bien</th><th>Achat</th><th className="num">Montant</th><th>Durée</th><th className="num">Dotation {year}</th></tr></thead>
          <tbody>{<Paged items={data.items} table>{(pg) => pg.map((a) => <tr key={a.id}><td>{a.label}{a.is_shared ? <Badge>commun</Badge> : null}</td><td>{fmt.short(a.acquired_on)}</td><td className="num">{fmt.euros(a.amount_cents)}</td><td>{a.years} ans</td><td className="num">{fmt.euros(a.amortization_year_cents)}</td></tr>)}</Paged>}</tbody></table>
      )}
      {f && (
        <Modal title="Nouvelle immobilisation" onClose={() => setF(null)} footer={<><Button onClick={() => setF(null)}>Annuler</Button><Button variant="primary" busy={busy} onClick={async () => { const r = await run(() => api.post("/accounting/assets", { label: f.label, acquired_on: f.acquired_on, amount_cents: Math.round(Number(f.euros.replace(",", ".")) * 100), years: f.years, is_shared: f.is_shared }), "Ajoutée"); if (r) { setF(null); void reload(); } }}>Ajouter</Button></>}>
          <Field label="Bien"><input value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} /></Field>
          <div className="form-grid"><Field label="Date d'achat"><DateInput value={f.acquired_on} onChange={(e) => setF({ ...f, acquired_on: e.target.value })} /></Field><Field label="Montant (€)"><input inputMode="decimal" value={f.euros} onChange={(e) => setF({ ...f, euros: e.target.value })} /></Field><Field label="Durée (ans)"><input type="number" min={1} max={30} value={f.years} onChange={(e) => setF({ ...f, years: Number(e.target.value) })} /></Field></div>
          {me.user.role === "titulaire" && <label className="check"><input type="checkbox" checked={f.is_shared} onChange={(e) => setF({ ...f, is_shared: e.target.checked })} />Bien commun du cabinet</label>}
        </Modal>
      )}
    </Card>
  );
}

function Shared({ year }: { year: number }) {
  const me = useMe();
  const { data, reload } = useAsync(() => api.get<{ items: { id: string; month: string; label: string; amount_cents: number }[]; total_cents: number; split: { id: string; first_name: string; last_name: string; percent: number; cents: number }[] }>("/accounting/shared-costs", { year }), [year]);
  const [f, setF] = useState({ month: todayISO().slice(0, 7), label: "", euros: "" });
  const [shares, setShares] = useState<Record<string, number> | null>(null);
  const { busy, run } = useAction();
  if (!data) return <Loading />;
  return (
    <div className="grid-2">
      <Card title={`Frais communs ${year} · ${fmt.euros(data.total_cents)}`}>
        <p className="small muted">Loyer, ménage, électricité, logiciel… répartis entre les kinés du cabinet.</p>
        <div className="list">{<Paged items={data.items}>{(pg) => pg.map((x) => <div key={x.id} className="list-item" style={{ cursor: "default" }}><span className="mono">{x.month}</span><span className="grow">{x.label}</span><span className="mono">{fmt.euros(x.amount_cents)}</span></div>)}</Paged>}</div>
        {me.user.role === "titulaire" && (
          <div className="row gap-s wrap"><MonthInput className="input" style={{ width: "auto" }} value={f.month} onChange={(e) => setF({ ...f, month: e.target.value })} aria-label="Mois" /><input className="input" style={{ width: 200 }} placeholder="Libellé" value={f.label} onChange={(e) => setF({ ...f, label: e.target.value })} /><input className="input" style={{ width: 110 }} placeholder="€" inputMode="decimal" value={f.euros} onChange={(e) => setF({ ...f, euros: e.target.value })} /><Button busy={busy} onClick={async () => { const r = await run(() => api.post("/accounting/shared-costs", { month: f.month, label: f.label, amount_cents: Math.round(Number(f.euros.replace(",", ".")) * 100) }), "Ajouté"); if (r) { setF({ ...f, label: "", euros: "" }); void reload(); } }}>Ajouter</Button></div>
        )}
      </Card>
      <Card title="Répartition" actions={me.user.role === "titulaire" ? <Button small onClick={() => setShares(Object.fromEntries(data.split.map((s) => [s.id, s.percent])))}>Modifier les parts</Button> : null}>
        {data.split.map((s) => <div key={s.id} className="row between"><span>{fmt.name(s)} · {s.percent} %</span><strong className="mono">{fmt.euros(s.cents)}</strong></div>)}
        {shares && (
          <div className="col gap-s">
            {data.split.map((s) => <Field key={s.id} label={fmt.name(s)}><input type="number" min={0} max={100} step={0.5} value={shares[s.id]} onChange={(e) => setShares({ ...shares, [s.id]: Number(e.target.value) })} /></Field>)}
            <Button variant="primary" busy={busy} onClick={async () => { const r = await run(() => api.put("/accounting/shared-costs/shares", shares), "Parts enregistrées"); if (r) { setShares(null); void reload(); } }}>Enregistrer (total {Object.values(shares).reduce((a, b) => a + b, 0)} %)</Button>
          </div>
        )}
      </Card>
    </div>
  );
}
