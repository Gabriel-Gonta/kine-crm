import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { fmt, navigate, todayISO, useAsync } from "../lib/util";
import { Badge, Button, Card, Empty, Field, Icon, Link, Loading, PageHead, PainScale, useAction, Paged } from "../ui/kit";
import { Flags, StatusBadge, type Appt } from "./shared";

const TECHNIQUES = ["Massage", "Mobilisation passive", "Mobilisation active", "Renforcement", "Étirements", "Proprioception", "Travail d'équilibre", "Thérapie manuelle", "Drainage", "Électrothérapie", "Ultrasons", "Cryothérapie", "Balnéothérapie", "Rééducation respiratoire", "Rééducation à la marche", "Éducation thérapeutique", "Exercices à domicile revus"];
const MEASURES = ["Flexion (°)", "Extension (°)", "Rotation externe (°)", "Abduction (°)", "Périmètre (cm)", "Force (/5)", "Distance doigts-sol (cm)", "Score fonctionnel"];

type SpeechRec = { lang: string; continuous: boolean; interimResults: boolean; start: () => void; stop: () => void; onresult: (e: { results: ArrayLike<{ 0: { transcript: string }; isFinal: boolean }>; resultIndex: number }) => void; onend: () => void };

export default function Seance({ appointmentId }: { appointmentId?: string }) {
  if (!appointmentId) return <SeanceHome />;
  return <SeanceEditor id={appointmentId} />;
}

function SeanceHome() {
  const drafts = useAsync(() => api.get<{ items: { id: string; performed_on: string; patient_id: string; first_name: string; last_name: string }[] }>("/treatments/drafts"));
  const today = useAsync(() => api.get<{ appointments: Appt[] }>("/today", { day: todayISO() }));
  const live = today.data?.appointments.filter((a) => ["in_session", "arrived", "booked", "confirmed"].includes(a.status)) ?? [];
  return (
    <>
      <PageHead kicker="Séance en cours" title="Choisir une séance" />
      <div className="grid-2">
        <Card title="Patients du jour">
          {!today.data ? <Loading /> : live.length ? (
            <div className="list">{<Paged items={live}>{(pg) => pg.map((a) => (
              <button key={a.id} className="list-item" onClick={() => navigate(`/seance/${a.id}`)}>
                <span className="mono" style={{ width: 54 }}>{fmt.hm(a.start_at)}</span><strong className="grow">{fmt.name({ first_name: a.patient_first_name, last_name: a.patient_last_name })}</strong><StatusBadge status={a.status} />
              </button>
            ))}</Paged>}</div>
          ) : <Empty icon="seance" title="Plus de patient à voir aujourd'hui" />}
        </Card>
        <Card title="Notes à valider">
          {!drafts.data ? <Loading /> : drafts.data.items.length ? (
            <div className="list">{<Paged items={drafts.data.items}>{(pg) => pg.map((d) => <Link key={d.id} to={`/patients/${d.patient_id}`} className="list-item"><Icon name="document" /><span className="grow">{fmt.name(d)}</span><span className="small muted">{fmt.short(d.performed_on)}</span></Link>)}</Paged>}</div>
          ) : <Empty icon="valider" title="Toutes vos notes sont validées" />}
        </Card>
      </div>
    </>
  );
}

function SeanceEditor({ id }: { id: string }) {
  const { data: a, reload } = useAsync(() => api.get<Appt>(`/appointments/${id}`), [id]);
  const [brief, setBrief] = useState<{ text: string; ai: boolean; data: { session_index: number; sessions_prescribed: number | null } } | null>(null);
  const [painBefore, setPainBefore] = useState<number | null>(null);
  const [painAfter, setPainAfter] = useState<number | null>(null);
  const [techniques, setTechniques] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [measures, setMeasures] = useState<Record<string, string>>({});
  const [listening, setListening] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [startedAt] = useState(Date.now());
  const [, tick] = useState(0);
  const rec = useRef<SpeechRec | null>(null);
  const { busy, run } = useAction();
  useEffect(() => { const t = setInterval(() => tick((x) => x + 1), 30000); return () => clearInterval(t); }, []);
  useEffect(() => { api.get<typeof brief>(`/appointments/${id}/brief`).then(setBrief).catch(() => undefined); }, [id]);
  useEffect(() => { const key = `brouillon-seance-${id}`; const raw = sessionStorage.getItem(key); if (raw) { try { const d = JSON.parse(raw); setNote(d.note ?? ""); setTechniques(d.techniques ?? []); setPainBefore(d.painBefore ?? null); setPainAfter(d.painAfter ?? null); } catch { /* ignore */ } } }, [id]);
  useEffect(() => { try { sessionStorage.setItem(`brouillon-seance-${id}`, JSON.stringify({ note, techniques, painBefore, painAfter })); } catch { /* ignore */ } }, [note, techniques, painBefore, painAfter, id]);
  if (!a) return <Loading />;

  const SR = (window as unknown as { SpeechRecognition?: new () => SpeechRec; webkitSpeechRecognition?: new () => SpeechRec }).SpeechRecognition ?? (window as unknown as { webkitSpeechRecognition?: new () => SpeechRec }).webkitSpeechRecognition;
  function toggleDictation() {
    if (!SR) return;
    if (listening) { rec.current?.stop(); return; }
    const r = new SR();
    r.lang = "fr-FR";
    r.continuous = true;
    r.interimResults = false;
    r.onresult = (e) => { let t = ""; for (let i = e.resultIndex; i < e.results.length; i++) if (e.results[i].isFinal) t += e.results[i][0].transcript; if (t) setNote((n) => (n ? n + " " : "") + t.trim()); };
    r.onend = () => setListening(false);
    rec.current = r;
    r.start();
    setListening(true);
  }
  async function structure() {
    const r = await run(() => api.post<{ techniques: string[]; note: string; pain_before: number | null; pain_after: number | null; ai: boolean }>("/ai/structure-note", { text: note }), "Note mise en forme : relisez-la");
    if (!r) return;
    setNote(r.note);
    if (r.techniques.length) setTechniques((t) => Array.from(new Set([...t, ...r.techniques])));
    if (r.pain_before !== null && painBefore === null) setPainBefore(r.pain_before);
    if (r.pain_after !== null && painAfter === null) setPainAfter(r.pain_after);
  }
  async function save(validate: boolean, finish: boolean) {
    const m = Object.fromEntries(Object.entries(measures).filter(([, v]) => v !== "" && !isNaN(Number(v))).map(([k, v]) => [k, Number(v)]));
    let tid = saved;
    if (!tid) {
      const r = await run(() => api.post<{ id: string }>("/treatments", { appointment_id: id, patient_id: a!.patient_id, pain_before: painBefore, pain_after: painAfter, techniques, note, measures: m, validate_now: validate }));
      if (!r) return;
      tid = r.id;
      setSaved(tid);
    } else {
      const ok = await run(() => api.patch(`/treatments/${tid}`, { pain_before: painBefore, pain_after: painAfter, techniques, note, measures: m }));
      if (!ok) return;
      if (validate) await run(() => api.post(`/treatments/${tid}/validate`));
    }
    if (finish && a!.status !== "done") {
      if (a!.status !== "in_session") await run(() => api.post(`/appointments/${id}/status`, { status: "in_session" }));
      await run(() => api.post(`/appointments/${id}/status`, { status: "done" }));
    }
    sessionStorage.removeItem(`brouillon-seance-${id}`);
    await reload();
    if (finish) navigate("/journee");
  }
  const minutes = Math.round((Date.now() - startedAt) / 60000);
  return (
    <>
      <PageHead
        kicker={<Link to="/journee">← Ma journée</Link>}
        title={fmt.name({ first_name: a.patient_first_name, last_name: a.patient_last_name })}
        actions={<><StatusBadge status={a.status} /><Badge tone="ink">{fmt.time(a.start_at)} · {minutes} min</Badge>{a.patient_id ? <Button onClick={() => navigate(`/patients/${a.patient_id}`)}>Dossier</Button> : null}</>}
      />
      <Flags flags={a.flags} />
      <div className="grid-2" style={{ gridTemplateColumns: "minmax(0,2fr) minmax(280px,1fr)" }}>
        <div className="col gap-m">
          <Card>
            <PainScale label="Douleur en début de séance (0 = aucune, 10 = maximale)" value={painBefore} onChange={setPainBefore} />
          </Card>
          <Card title="Ce qui a été fait">
            <div className="row gap-xs wrap">
              {TECHNIQUES.map((t) => { const on = techniques.includes(t); return <button key={t} type="button" className="btn btn-sm" aria-pressed={on} style={on ? { background: "var(--sauge)", color: "var(--craie)", borderColor: "var(--sauge)" } : undefined} onClick={() => setTechniques(on ? techniques.filter((x) => x !== t) : [...techniques, t])}>{t}</button>; })}
            </div>
            <Field label="Note de séance" hint="Dictez ou tapez ; l'IA peut remettre la note en forme, vous validez toujours.">
              <textarea value={note} onChange={(e) => setNote(e.target.value)} style={{ minHeight: 160 }} placeholder="Évolution, réactions du patient, consignes données…" />
            </Field>
            <div className="row gap-s wrap">
              {SR ? <Button small icon="micro" onClick={toggleDictation} variant={listening ? "danger" : "ghost"}>{listening ? "Arrêter la dictée" : "Dicter"}</Button> : <span className="small muted">Dictée non disponible sur ce navigateur.</span>}
              <Button small icon="ecoute" busy={busy} disabled={!note.trim()} onClick={structure}>Mettre en forme (IA)</Button>
            </div>
          </Card>
          <Card title="Mesures (facultatif)">
            <div className="form-grid">{MEASURES.map((m) => <Field key={m} label={m}><input inputMode="decimal" value={measures[m] ?? ""} onChange={(e) => setMeasures({ ...measures, [m]: e.target.value.replace(",", ".") })} /></Field>)}</div>
          </Card>
          <Card>
            <PainScale label="Douleur en fin de séance" value={painAfter} onChange={setPainAfter} />
          </Card>
          <div className="row gap-s wrap">
            <Button busy={busy} onClick={() => save(false, false)}>Enregistrer le brouillon</Button>
            <Button busy={busy} variant="dark" onClick={() => save(true, false)}>Valider la note</Button>
            <Button busy={busy} variant="primary" icon="valider" onClick={() => save(true, true)}>Valider et terminer la séance</Button>
          </div>
        </div>
        <div className="col gap-m">
          <Card dark title="Brief">
            {brief ? (
              <>
                <span className="mono" style={{ fontSize: 28, fontWeight: 700 }}>Séance {brief.data.session_index}{brief.data.sessions_prescribed ? ` / ${brief.data.sessions_prescribed}` : ""}</span>
                <p>{brief.text}</p>
                {brief.ai ? <span className="small muted">Préparé par l'IA à partir du dossier, à vérifier.</span> : null}
              </>
            ) : <Loading />}
          </Card>
          <Card title="Après la séance">
            <Button small icon="mouvement" onClick={() => navigate(`/exercices?patient=${a.patient_id}`)}>Programme d'exercices</Button>
            <Button small icon="agenda" onClick={() => navigate(`/agenda?rdv=${a.id}`)}>Prochain rendez-vous</Button>
            <Button small icon="facture" onClick={() => navigate(`/facturation?patient=${a.patient_id}`)}>Facturer</Button>
          </Card>
        </div>
      </div>
    </>
  );
}
