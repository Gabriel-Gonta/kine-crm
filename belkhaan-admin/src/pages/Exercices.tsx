import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { fmt, useAsync, useLocation } from "../lib/util";
import { Badge, Button, Card, Empty, Field, Icon, Loading, Modal, PageHead, Tabs, useAction, Paged } from "../ui/kit";
import { Select, TimeInput } from "../ui/controls";

type Ex = { id: string; title: string; region: string; goal: string; level: number; duration_s: number; equipment: string; instructions: string; tags: string[]; contraindications: string[]; video_doc_id: string | null; validated_by: string | null; validated_by_name: string | null };
const REGIONS = ["Rachis lombaire", "Rachis cervical", "Épaule", "Coude et poignet", "Hanche", "Genou", "Cheville et pied", "Équilibre", "Respiratoire", "Périnée", "Général"];

export default function Exercices() {
  const { query } = useLocation();
  const [q, setQ] = useState("");
  const [region, setRegion] = useState("");
  const [tab, setTab] = useState<"bibliotheque" | "programme">(query.get("patient") ? "programme" : "bibliotheque");
  const { data, reload } = useAsync(() => api.get<{ items: Ex[] }>("/exercises", { q, region }), [q, region]);
  const [edit, setEdit] = useState<Ex | "new" | null>(null);
  const { run } = useAction();
  return (
    <>
      <PageHead kicker="Vidéos en silhouette, validées par un kiné avant d'être prescrites" title="Exercices" actions={<Tabs value={tab} onChange={setTab} items={[{ id: "bibliotheque", label: "Bibliothèque" }, { id: "programme", label: "Créer un programme" }]} />} />
      {tab === "bibliotheque" ? (
        <>
          <div className="row gap-s wrap">
            <input className="input" style={{ maxWidth: 320 }} placeholder="Rechercher un exercice…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Rechercher" />
            <Select className="input" style={{ width: "auto" }} value={region} onChange={(e) => setRegion(e.target.value)} aria-label="Région"><option value="">Toutes les régions</option>{REGIONS.map((r) => <option key={r}>{r}</option>)}</Select>
            <span className="grow" />
            <Button variant="primary" icon="plus" onClick={() => setEdit("new")}>Nouvel exercice</Button>
          </div>
          {!data ? <Loading /> : !data.items.length ? <Card><Empty icon="mouvement" title="Bibliothèque vide">Ajoutez les exercices et leurs vidéos (générées à la demande du kiné).</Empty></Card> : (
            <div className="grid-3">
              {<Paged items={data.items}>{(pg) => pg.map((x) => (
                <Card key={x.id}>
                  <div style={{ aspectRatio: "16/10", borderRadius: 16, background: "var(--encre)", display: "grid", placeItems: "center", overflow: "hidden" }}>
                    {x.video_doc_id ? <video src={api.url(`/documents/${x.video_doc_id}/file`)} muted loop playsInline controls preload="metadata" style={{ width: "100%", height: "100%", objectFit: "cover" }} /> : <Icon name="mouvement" size={56} color="#E9E1D5" />}
                  </div>
                  <div className="row between gap-s"><h3>{x.title}</h3>{x.validated_by ? <Badge tone="sage">Validé</Badge> : <Badge tone="ochre">À valider</Badge>}</div>
                  <span className="small muted">{x.region} · niveau {x.level} · {x.duration_s} s{x.equipment ? ` · ${x.equipment}` : ""}</span>
                  <p className="small" style={{ display: "-webkit-box", WebkitLineClamp: 3, WebkitBoxOrient: "vertical", overflow: "hidden" }}>{x.instructions}</p>
                  <div className="row gap-s">
                    <Button small onClick={() => setEdit(x)}>Modifier</Button>
                    {!x.validated_by && <Button small variant="dark" onClick={async () => { await run(() => api.post(`/exercises/${x.id}/validate`), "Exercice validé"); void reload(); }}>Valider</Button>}
                  </div>
                </Card>
              ))}</Paged>}
            </div>
          )}
        </>
      ) : <ProgramBuilder exercises={data?.items ?? []} patientId={query.get("patient") ?? ""} />}
      {edit && <ExerciseForm ex={edit === "new" ? null : edit} onClose={() => setEdit(null)} onSaved={reload} />}
    </>
  );
}

function ExerciseForm({ ex, onClose, onSaved }: { ex: Ex | null; onClose: () => void; onSaved: () => void }) {
  const [f, setF] = useState({ title: ex?.title ?? "", region: ex?.region ?? REGIONS[0], goal: ex?.goal ?? "", level: ex?.level ?? 1, duration_s: ex?.duration_s ?? 30, equipment: ex?.equipment ?? "", instructions: ex?.instructions ?? "", tags: ex?.tags ?? [], contraindications: ex?.contraindications ?? [], video_doc_id: ex?.video_doc_id ?? null as string | null });
  const fileRef = useRef<HTMLInputElement>(null);
  const { busy, run } = useAction();
  async function uploadVideo(file: File) {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("kind", "video");
    const r = await run(() => api.upload<{ id: string }>("/documents", fd), "Vidéo ajoutée");
    if (r) setF({ ...f, video_doc_id: r.id });
  }
  return (
    <Modal title={ex ? "Modifier l'exercice" : "Nouvel exercice"} onClose={onClose} wide footer={<><Button onClick={onClose}>Annuler</Button><Button variant="primary" busy={busy} onClick={async () => { const r = await run(() => (ex ? api.put(`/exercises/${ex.id}`, f) : api.post("/exercises", f)), "Exercice enregistré (à valider)"); if (r) { onSaved(); onClose(); } }}>Enregistrer</Button></>}>
      <div className="form-grid">
        <Field label="Nom"><input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></Field>
        <Field label="Région"><Select value={f.region} onChange={(e) => setF({ ...f, region: e.target.value })}>{REGIONS.map((r) => <option key={r}>{r}</option>)}</Select></Field>
        <Field label="Objectif"><input value={f.goal} onChange={(e) => setF({ ...f, goal: e.target.value })} placeholder="Renforcement, mobilité…" /></Field>
        <Field label="Niveau (1 à 5)"><input type="number" min={1} max={5} value={f.level} onChange={(e) => setF({ ...f, level: Number(e.target.value) })} /></Field>
        <Field label="Durée (secondes)"><input type="number" min={5} max={1800} value={f.duration_s} onChange={(e) => setF({ ...f, duration_s: Number(e.target.value) })} /></Field>
        <Field label="Matériel"><input value={f.equipment} onChange={(e) => setF({ ...f, equipment: e.target.value })} placeholder="Élastique, tapis…" /></Field>
      </div>
      <Field label="Consignes pour le patient"><textarea value={f.instructions} onChange={(e) => setF({ ...f, instructions: e.target.value })} /></Field>
      <Field label="Contre-indications" hint="Séparées par des virgules."><input value={f.contraindications.join(", ")} onChange={(e) => setF({ ...f, contraindications: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) })} /></Field>
      <Field label="Vidéo en silhouette (MP4 ou WebM)" hint="Générée à partir de la demande du kiné, puis déposée ici.">
        <div className="row gap-s">{f.video_doc_id ? <Badge tone="sage">Vidéo jointe</Badge> : <Badge>Pas de vidéo</Badge>}<Button small icon="video" onClick={() => fileRef.current?.click()}>Déposer une vidéo</Button></div>
        <input ref={fileRef} type="file" accept="video/mp4,video/webm" hidden onChange={(e) => { const x = e.target.files?.[0]; if (x) void uploadVideo(x); }} />
      </Field>
      <p className="small muted">Toute modification remet l'exercice « à valider » : un kiné doit le relire avant qu'il soit prescrit.</p>
    </Modal>
  );
}

function ProgramBuilder({ exercises, patientId }: { exercises: Ex[]; patientId: string }) {
  const [pid, setPid] = useState(patientId);
  const [patientQ, setPatientQ] = useState("");
  const [patients, setPatients] = useState<{ id: string; first_name: string; last_name: string }[]>([]);
  const [patientName, setPatientName] = useState("");
  const [items, setItems] = useState<{ exercise_id: string; sets: number; reps: string; note: string }[]>([]);
  const [meta, setMeta] = useState({ name: "Programme à la maison", reminder_time: "19:00", pain_alert_threshold: 7, mode: "maison" as "maison" | "salle" });
  const [created, setCreated] = useState<string | null>(null);
  const { busy, run } = useAction();
  useEffect(() => { if (patientId) api.get<{ first_name: string; last_name: string }>(`/patients/${patientId}`).then((p) => setPatientName(fmt.name(p))).catch(() => undefined); }, [patientId]);
  useEffect(() => { if (patientQ.length < 2) return; const t = setTimeout(() => api.get<{ items: typeof patients }>("/patients", { q: patientQ, limit: 6 }).then((r) => setPatients(r.items)), 200); return () => clearTimeout(t); }, [patientQ]);
  const validated = exercises.filter((x) => x.validated_by);
  const byId = Object.fromEntries(exercises.map((x) => [x.id, x]));
  return (
    <div className="grid-2" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1fr)" }}>
      <Card title="1. Choisir les exercices">
        {!validated.length ? <Empty icon="mouvement" title="Aucun exercice validé" /> : (
          <div className="list" style={{ maxHeight: 520, overflowY: "auto" }}>
            {<Paged items={validated}>{(pg) => pg.map((x) => (
              <button key={x.id} className="list-item" onClick={() => setItems([...items, { exercise_id: x.id, sets: 3, reps: "10", note: "" }])}>
                <Icon name="mouvement" /><span className="grow col"><strong>{x.title}</strong><span className="small muted">{x.region} · niveau {x.level}</span></span><Icon name="plus" />
              </button>
            ))}</Paged>}
          </div>
        )}
      </Card>
      <Card title="2. Programme du patient">
        {pid ? <div className="row gap-s"><Badge tone="sage">{patientName || "Patient choisi"}</Badge><Button small onClick={() => setPid("")}>Changer</Button></div> : (
          <Field label="Patient"><input value={patientQ} onChange={(e) => setPatientQ(e.target.value)} placeholder="Nom…" />{patients.map((p) => <button key={p.id} className="list-item" onClick={() => { setPid(p.id); setPatientName(fmt.name(p)); }}>{fmt.name(p)}</button>)}</Field>
        )}
        <div className="form-grid">
          <Field label="Nom du programme"><input value={meta.name} onChange={(e) => setMeta({ ...meta, name: e.target.value })} /></Field>
          <Field label="Rappel quotidien"><TimeInput value={meta.reminder_time} onChange={(e) => setMeta({ ...meta, reminder_time: e.target.value })} /></Field>
          <Field label="Alerte si douleur ≥" hint="Vous êtes prévenu si le patient la signale."><input type="number" min={1} max={10} value={meta.pain_alert_threshold} onChange={(e) => setMeta({ ...meta, pain_alert_threshold: Number(e.target.value) })} /></Field>
          <Field label="Lieu"><Select value={meta.mode} onChange={(e) => setMeta({ ...meta, mode: e.target.value as "maison" | "salle" })}><option value="maison">À la maison</option><option value="salle">En salle (écran du cabinet)</option></Select></Field>
        </div>
        <div className="list">
          {items.map((it, i) => (
            <div key={i} className="list-item" style={{ cursor: "default", flexWrap: "wrap" }}>
              <span className="mono">{i + 1}</span><strong className="grow">{byId[it.exercise_id]?.title}</strong>
              <input className="input" style={{ width: 70, minHeight: 34 }} type="number" min={1} max={20} value={it.sets} aria-label="Séries" onChange={(e) => setItems(items.map((x, j) => (j === i ? { ...x, sets: Number(e.target.value) } : x)))} />
              <span className="small">×</span>
              <input className="input" style={{ width: 90, minHeight: 34 }} value={it.reps} aria-label="Répétitions" onChange={(e) => setItems(items.map((x, j) => (j === i ? { ...x, reps: e.target.value } : x)))} />
              <button className="icon-btn" aria-label="Retirer" onClick={() => setItems(items.filter((_, j) => j !== i))}>✕</button>
            </div>
          ))}
          {!items.length && <span className="muted">Touchez un exercice à gauche pour l'ajouter.</span>}
        </div>
        <div className="row gap-s wrap">
          <Button variant="dark" busy={busy} disabled={!pid || !items.length} onClick={async () => { const r = await run(() => api.post<{ id: string }>("/programs", { patient_id: pid, ...meta, items }), "Programme créé"); if (r) setCreated(r.id); }}>Créer le programme</Button>
          {created && <Button variant="primary" icon="messages" busy={busy} onClick={() => run(() => api.post(`/programs/${created}/send`), "Lien envoyé au patient")}>Envoyer au patient</Button>}
        </div>
      </Card>
    </div>
  );
}
