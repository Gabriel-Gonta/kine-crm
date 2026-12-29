import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { fmt, navigate, useAsync, useLocation } from "../lib/util";
import { Avatar, Badge, Button, Card, Empty, ErrorBox, Field, Loading, Modal, PageHead, Tabs, useToast, PAGE_SIZE, Pager } from "../ui/kit";
import { useRefData } from "./shared";
import { DateInput, Select } from "../ui/controls";

type P = { id: string; first_name: string; last_name: string; phone: string; birth_date: string; tags: string[]; last_visit: string | null; next_visit: string | null; episode_title: string | null; archived: number };

export default function Patients() {
  const { query } = useLocation();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<"actifs" | "inactifs" | "archives" | "tous">("actifs");
  const [creating, setCreating] = useState(query.get("nouveau") === "1");
  const [page, setPage] = useState(0);
  const [debounced, setDebounced] = useState("");
  useEffect(() => { const t = setTimeout(() => { setDebounced(q); setPage(0); }, 220); return () => clearTimeout(t); }, [q]);
  const { data, error, loading, reload } = useAsync(() => api.get<{ total: number; items: P[] }>("/patients", { q: debounced, status, limit: PAGE_SIZE, offset: page * PAGE_SIZE }), [debounced, status, page]);
  return (
    <>
      <PageHead kicker={data ? `${data.total} patient${data.total > 1 ? "s" : ""}` : " "} title="Patients" actions={<Button variant="primary" icon="plus" onClick={() => setCreating(true)}>Nouveau patient</Button>} />
      <div className="row gap-m wrap">
        <input className="input" style={{ maxWidth: 420 }} placeholder="Nom, téléphone, e-mail…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Rechercher un patient" />
        <Tabs value={status} onChange={(v) => { setStatus(v); setPage(0); }} items={[{ id: "actifs", label: "Actifs" }, { id: "inactifs", label: "Sans rdv depuis 3 mois" }, { id: "archives", label: "Archivés" }, { id: "tous", label: "Tous" }]} />
      </div>
      <ErrorBox error={error} onRetry={reload} />
      <Card pad={false}>
        {loading && !data ? <div style={{ padding: 20 }}><Loading /></div> : !data?.items.length ? <Empty icon="patients" title="Aucun patient trouvé" /> : (
          <div className="table-wrap">
            <table className="table">
              <thead><tr><th>Patient</th><th>Téléphone</th><th>Prise en charge</th><th>Dernière séance</th><th>Prochain rdv</th></tr></thead>
              <tbody>
                {data.items.map((p) => (
                  <tr key={p.id} onClick={() => navigate(`/patients/${p.id}`)} style={{ cursor: "pointer" }}>
                    <td><span className="row gap-s"><Avatar person={p} /><span className="col"><a href={`/patients/${p.id}`} onClick={(e) => e.preventDefault()} style={{ color: "inherit", fontWeight: 600, textDecoration: "none" }}>{fmt.name(p)}</a><span className="small muted">{p.birth_date ? fmt.age(p.birth_date) : ""} {p.tags.map((t) => <Badge key={t}>{t}</Badge>)}</span></span></span></td>
                    <td className="mono">{fmt.phone(p.phone)}</td>
                    <td>{p.episode_title ?? <span className="muted">—</span>}</td>
                    <td>{p.last_visit ? fmt.short(p.last_visit) : <span className="muted">—</span>}</td>
                    <td>{p.next_visit ? fmt.dateTime(p.next_visit) : <span className="muted">—</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {data ? <Pager page={page} total={data.total} onPage={setPage} /> : null}
      {creating && <PatientForm onClose={() => setCreating(false)} onSaved={(id) => navigate(`/patients/${id}`)} />}
    </>
  );
}

export type PatientInput = {
  first_name: string; last_name: string; birth_date: string; sex: string; phone: string; email: string; address: string; nir: string;
  mutuelle: string; mutuelle_number: string; tiers_payant: boolean; medecin_traitant: string; referent_id: string | null; emergency_contact: string;
  tags: string[]; origin: string; contraindications: string; admin_notes: string; language: string; whatsapp_opt_in: boolean;
  marketing_opt_in: boolean; photo_consent: boolean; data_consent: boolean; portal_enabled: boolean;
};

export function PatientForm({ onClose, onSaved, initial, id }: { onClose: () => void; onSaved: (id: string) => void; initial?: Partial<PatientInput>; id?: string }) {
  const ref = useRefData();
  const toast = useToast();
  const [f, setF] = useState<PatientInput>({
    first_name: "", last_name: "", birth_date: "", sex: "", phone: "", email: "", address: "", nir: "", mutuelle: "", mutuelle_number: "", tiers_payant: true,
    medecin_traitant: "", referent_id: null, emergency_contact: "", tags: [], origin: "", contraindications: "", admin_notes: "", language: "fr",
    whatsapp_opt_in: true, marketing_opt_in: false, photo_consent: false, data_consent: false, portal_enabled: true, ...initial,
  });
  const [dups, setDups] = useState<{ id: string; first_name: string; last_name: string; birth_date: string; phone: string }[] | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof PatientInput, v: unknown) => setF((x) => ({ ...x, [k]: v }));
  async function save(force = false) {
    setBusy(true);
    try {
      const KEYS = ["first_name", "last_name", "birth_date", "sex", "phone", "email", "address", "nir", "mutuelle", "mutuelle_number", "tiers_payant",
        "medecin_traitant", "referent_id", "emergency_contact", "tags", "origin", "contraindications", "admin_notes", "language", "whatsapp_opt_in",
        "marketing_opt_in", "photo_consent", "data_consent", "portal_enabled"] as const;
      const body: Record<string, unknown> = Object.fromEntries(KEYS.map((k) => [k, f[k]]));
      body.referent_id = f.referent_id || null;
      for (const k of ["tiers_payant", "whatsapp_opt_in", "marketing_opt_in", "photo_consent", "portal_enabled"] as const) body[k] = !!f[k];
      if (body.contraindications === "oui") delete body.contraindications;
      if (id) {
        if (!body.nir) delete body.nir; // champ masqué : ne rien effacer
        if (!body.mutuelle_number) delete body.mutuelle_number;
        delete body.data_consent;
        await api.patch(`/patients/${id}`, body);
        toast("Fiche enregistrée");
        onSaved(id);
      } else {
        const r = await api.post<{ id: string }>("/patients", { ...body, force });
        toast("Patient créé");
        onSaved(r.id);
      }
      onClose();
    } catch (e) {
      const d = (e as { data?: { duplicates?: typeof dups } }).data;
      if (d && typeof d === "object" && "duplicates" in d && d.duplicates) setDups(d.duplicates);
      else toast((e as Error).message, "error");
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title={id ? "Modifier la fiche" : "Nouveau patient"} onClose={onClose} wide footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" busy={busy} onClick={() => save(false)}>Enregistrer</Button></>}>
      <div className="form-grid">
        <Field label="Prénom"><input required value={f.first_name} onChange={(e) => set("first_name", e.target.value)} /></Field>
        <Field label="Nom"><input required value={f.last_name} onChange={(e) => set("last_name", e.target.value)} /></Field>
        <Field label="Date de naissance"><DateInput value={f.birth_date} onChange={(e) => set("birth_date", e.target.value)} /></Field>
        <Field label="Sexe"><Select value={f.sex} onChange={(e) => set("sex", e.target.value)}><option value="">—</option><option value="F">Femme</option><option value="M">Homme</option><option value="X">Autre</option></Select></Field>
        <Field label="Téléphone mobile" hint="Sert pour WhatsApp, les codes de porte et l'espace patient."><input type="tel" value={f.phone} onChange={(e) => set("phone", e.target.value)} /></Field>
        <Field label="E-mail"><input type="email" value={f.email} onChange={(e) => set("email", e.target.value)} /></Field>
      </div>
      <Field label="Adresse"><input value={f.address} onChange={(e) => set("address", e.target.value)} /></Field>
      <div className="form-grid">
        <Field label="N° de sécurité sociale" hint={id ? "Laisser vide pour ne pas modifier. Stocké chiffré." : "Stocké chiffré."}><input className="mono" value={f.nir} onChange={(e) => set("nir", e.target.value)} autoComplete="off" /></Field>
        <Field label="Mutuelle"><input value={f.mutuelle} onChange={(e) => set("mutuelle", e.target.value)} /></Field>
        <Field label="N° d'adhérent mutuelle"><input value={f.mutuelle_number} onChange={(e) => set("mutuelle_number", e.target.value)} autoComplete="off" /></Field>
        <Field label="Médecin traitant"><input value={f.medecin_traitant} onChange={(e) => set("medecin_traitant", e.target.value)} /></Field>
        <Field label="Kiné référent"><Select value={f.referent_id ?? ""} onChange={(e) => set("referent_id", e.target.value)}><option value="">—</option>{ref.users.filter((u) => u.role !== "secretariat").map((u) => <option key={u.id} value={u.id}>{fmt.name(u)}</option>)}</Select></Field>
        <Field label="Comment nous a-t-il connus ?"><Select value={f.origin} onChange={(e) => set("origin", e.target.value)}><option value="">—</option><option value="doctolib">Doctolib</option><option value="medecin">Son médecin</option><option value="bouche_a_oreille">Bouche-à-oreille</option><option value="google">Google</option><option value="site">Site du cabinet</option><option value="reseaux">Réseaux sociaux</option><option value="autre">Autre</option></Select></Field>
        <Field label="Langue des messages"><Select value={f.language} onChange={(e) => set("language", e.target.value)}><option value="fr">Français</option><option value="en">Anglais</option><option value="ar">Arabe</option><option value="es">Espagnol</option><option value="pt">Portugais</option><option value="tr">Turc</option></Select></Field>
        <Field label="Contact d'urgence"><input value={f.emergency_contact} onChange={(e) => set("emergency_contact", e.target.value)} /></Field>
      </div>
      <Field label="Étiquettes" hint="Séparées par des virgules (ex. : sportif, post-op, scolaire)."><input value={f.tags.join(", ")} onChange={(e) => set("tags", e.target.value.split(",").map((t) => t.trim()).filter(Boolean))} /></Field>
      <Field label="Contre-indications et vigilance" hint="Visible seulement par les kinés."><textarea value={f.contraindications} onChange={(e) => set("contraindications", e.target.value)} /></Field>
      <Field label="Notes administratives"><textarea value={f.admin_notes} onChange={(e) => set("admin_notes", e.target.value)} /></Field>
      <div className="grid-2">
        <label className="check"><input type="checkbox" checked={f.tiers_payant} onChange={(e) => set("tiers_payant", e.target.checked)} />Tiers payant</label>
        <label className="check"><input type="checkbox" checked={f.whatsapp_opt_in} onChange={(e) => set("whatsapp_opt_in", e.target.checked)} />Accepte les messages WhatsApp</label>
        <label className="check"><input type="checkbox" checked={f.marketing_opt_in} onChange={(e) => set("marketing_opt_in", e.target.checked)} />Accepte les informations du cabinet (ateliers, nouveautés)</label>
        <label className="check"><input type="checkbox" checked={f.portal_enabled} onChange={(e) => set("portal_enabled", e.target.checked)} />Accès à l'espace patient</label>
        <label className="check"><input type="checkbox" checked={f.photo_consent} onChange={(e) => set("photo_consent", e.target.checked)} />Accepte photos et vidéos de suivi</label>
        {!id && <label className="check"><input type="checkbox" checked={f.data_consent} onChange={(e) => set("data_consent", e.target.checked)} />Information RGPD remise et acceptée</label>}
      </div>
      {dups && (
        <div className="error-box" style={{ flexDirection: "column", alignItems: "flex-start" }}>
          <strong>Ce patient existe peut-être déjà :</strong>
          {dups.map((d) => <a key={d.id} href={`/patients/${d.id}`} onClick={(e) => { e.preventDefault(); onClose(); navigate(`/patients/${d.id}`); }}>{fmt.name(d)} {d.birth_date ? `· né(e) le ${fmt.short(d.birth_date)}` : ""} {fmt.phone(d.phone)}</a>)}
          <Button small variant="danger" onClick={() => save(true)}>C'est une autre personne : créer quand même</Button>
        </div>
      )}
    </Modal>
  );
}
