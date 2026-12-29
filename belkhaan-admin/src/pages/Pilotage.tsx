import { useState } from "react";
import { api } from "../lib/api";
import { fmt, navigate, todayISO, useAsync } from "../lib/util";
import { Bars, Button, Card, Empty, Loading, PageHead, Spark, Stat, useAction, Paged } from "../ui/kit";
import { useMe } from "../App";
import { useRefData } from "./shared";
import { MonthInput, Select } from "../ui/controls";

type S = {
  sessions_done: number; no_show_rate: number; no_shows: number; cancellations: number; late_cancellations: number; ca_cents: number; cash_cents: number; avg_basket_cents: number;
  occupancy: number | null; new_patients: number; origins: { origin: string; n: number }[]; top_prescribers: { name: string; n: number }[]; avg_sessions_per_episode: number | null;
  by_kine: { id: string; first_name: string; last_name: string; color: string; sessions: number; ca_cents: number }[]; satisfaction: { avg: number | null; count: number };
  door_entries: number; messages: { inbound: number | null; bot: number | null; human: number | null } | null; escalations: { count: number; avg_hours: number | null }; online_share: number;
};
type Res = { month: string; current: S; previous: S; trend: { month: string; ca_cents: number; sessions: number }[]; at_risk: { id: string; first_name: string; last_name: string; title: string; score: number; reasons: string[] }[] };

const ORIGIN: Record<string, string> = { doctolib: "Doctolib", medecin: "Médecin", bouche_a_oreille: "Bouche-à-oreille", google: "Google", site: "Site", reseaux: "Réseaux sociaux", autre: "Autre", "": "Non renseigné" };

export default function Pilotage() {
  const me = useMe();
  const ref = useRefData();
  const [month, setMonth] = useState(todayISO().slice(0, 7));
  const [kine, setKine] = useState("");
  const { data } = useAsync(() => api.get<Res>("/stats", { month, kine_id: kine }), [month, kine]);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const { busy, run } = useAction();
  const delta = (a: number, b: number) => (b ? `${a >= b ? "+" : ""}${Math.round(((a - b) / b) * 100)} % vs mois précédent` : undefined);
  return (
    <>
      <PageHead kicker={me.user.role === "titulaire" ? "Vue du cabinet" : "Votre activité"} title="Pilotage" actions={
        <>
          {me.user.role === "titulaire" && <Select className="input" style={{ width: "auto" }} value={kine} onChange={(e) => setKine(e.target.value)} aria-label="Kiné"><option value="">Tout le cabinet</option>{ref.users.filter((u) => u.role !== "secretariat").map((u) => <option key={u.id} value={u.id}>{fmt.name(u)}</option>)}</Select>}
          <MonthInput className="input" style={{ width: "auto" }} value={month} onChange={(e) => setMonth(e.target.value)} aria-label="Mois" />
        </>
      } />
      {!data ? <Loading /> : (
        <>
          <div className="grid-4">
            <Stat label="Chiffre d'affaires" value={fmt.euros(data.current.ca_cents)} hint={delta(data.current.ca_cents, data.previous.ca_cents)} tone="clay" />
            <Stat label="Séances faites" value={data.current.sessions_done} hint={delta(data.current.sessions_done, data.previous.sessions_done)} />
            <Stat label="Taux d'occupation" value={data.current.occupancy === null ? "—" : `${data.current.occupancy} %`} hint="selon les horaires d'ouverture" />
            <Stat label="Absences" value={`${data.current.no_show_rate} %`} hint={`${data.current.no_shows} absent(s) · ${data.current.late_cancellations} annulation(s) tardive(s)`} tone={data.current.no_show_rate > 5 ? "alert" : "sage"} />
            <Stat label="Encaissé" value={fmt.euros(data.current.cash_cents)} />
            <Stat label="Panier moyen" value={fmt.euros(data.current.avg_basket_cents)} />
            <Stat label="Nouveaux patients" value={data.current.new_patients} hint={delta(data.current.new_patients, data.previous.new_patients)} />
            <Stat label="Satisfaction" value={data.current.satisfaction.avg ? `${data.current.satisfaction.avg}/5` : "—"} hint={`${data.current.satisfaction.count} avis`} />
          </div>
          <div className="grid-2">
            <Card title="Chiffre d'affaires sur 12 mois">
              <Spark values={data.trend.map((t) => t.ca_cents / 100)} labels={data.trend.map((t) => t.month)} height={90} />
              <div className="row between small muted mono"><span>{data.trend[0]?.month}</span><span>{data.trend[data.trend.length - 1]?.month}</span></div>
            </Card>
            {me.user.role === "titulaire" && !kine ? (
              <Card title="Par kiné">{data.current.by_kine.length ? <Bars items={data.current.by_kine.map((k) => ({ label: fmt.name(k), value: k.ca_cents, color: k.color }))} format={(v) => fmt.euros(v)} /> : <Empty icon="equipe" title="Pas de données" />}</Card>
            ) : (
              <Card title="Séances sur 12 mois"><Spark values={data.trend.map((t) => t.sessions)} color="#2E5A4C" height={90} /></Card>
            )}
          </div>
          <div className="grid-3">
            <Card title="D'où viennent les patients">{data.current.origins.length ? <Bars items={data.current.origins.map((o) => ({ label: ORIGIN[o.origin] ?? o.origin, value: o.n, color: "#D99A2B" }))} /> : <span className="muted">Pas de nouveau patient ce mois-ci.</span>}</Card>
            <Card title="Premiers prescripteurs">{data.current.top_prescribers.length ? <Bars items={data.current.top_prescribers.map((o) => ({ label: o.name, value: o.n }))} /> : <span className="muted">Aucune ordonnance enregistrée.</span>}</Card>
            <Card title="Cabinet connecté">
              <span>Entrées par code : <strong>{data.current.door_entries}</strong></span>
              <span>Messages reçus : <strong>{data.current.messages?.inbound ?? 0}</strong> · réponses du bot : <strong>{data.current.messages?.bot ?? 0}</strong> · de l'équipe : <strong>{data.current.messages?.human ?? 0}</strong></span>
              <span>Escalades : <strong>{data.current.escalations.count}</strong>{data.current.escalations.avg_hours ? ` · traitées en ${data.current.escalations.avg_hours} h en moyenne` : ""}</span>
              <span>Réservations en ligne : <strong>{data.current.online_share} %</strong></span>
              <span>Séances par prise en charge : <strong>{data.current.avg_sessions_per_episode ?? "—"}</strong></span>
            </Card>
          </div>
          <Card title="Patients à risque d'abandon">
            {!data.at_risk.length ? <Empty icon="valider" title="Aucun patient en décrochage" /> : (
              <div className="list">{<Paged items={data.at_risk}>{(pg) => pg.map((p) => (
                <button key={p.id} className="list-item" onClick={() => navigate(`/patients/${p.id}`)}>
                  <span className="mono" style={{ width: 44, color: p.score >= 70 ? "var(--alerte)" : "var(--ocre)" }}>{p.score}</span>
                  <span className="grow col"><strong>{fmt.name(p)}</strong><span className="small muted">{p.title} · {p.reasons.join(", ")}</span></span>
                </button>
              ))}</Paged>}</div>
            )}
          </Card>
          {me.user.role === "titulaire" && (
            <Card title="Poser une question sur l'activité">
              <div className="row gap-s"><input className="input" value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="Ex. : pourquoi le chiffre baisse ce mois-ci ?" onKeyDown={(e) => { if (e.key === "Enter" && question) void run(() => api.post<{ answer: string }>(`/stats/ask?month=${month}`, { question })).then((r) => r && setAnswer(r.answer)); }} />
                <Button variant="dark" busy={busy} disabled={question.length < 3} onClick={async () => { const r = await run(() => api.post<{ answer: string }>(`/stats/ask?month=${month}`, { question })); if (r) setAnswer(r.answer); }}>Demander</Button></div>
              {answer && <p>{answer}</p>}
              <span className="small muted">L'assistant répond seulement à partir des chiffres ci-dessus.</span>
            </Card>
          )}
        </>
      )}
    </>
  );
}
