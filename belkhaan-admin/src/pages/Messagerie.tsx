import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { fmt, navigate, useAsync, useInterval, useLocation } from "../lib/util";
import { Badge, Button, Card, Empty, ErrorBox, Field, Icon, Loading, Modal, PageHead, Tabs, useAction, Paged } from "../ui/kit";
import { useMe } from "../App";
import { useRefData } from "./shared";
import { ask, Select, tell } from "../ui/controls";

type Conv = { phone: string; first_name: string | null; last_name: string | null; pid: string | null; last_body: string; last_direction: string; last_at: string; unread: number; escalation_level: string | null; escalation_id: string | null; ai_paused: number; assigned_to: string | null };
type Msg = { id: string; direction: "in" | "out" | "note"; author: string; body: string; channel: string; status: string; created_at: string; user_first_name: string | null };
type Thread = {
  conversation: { phone: string; ai_paused: number; summary: { points: string[]; todo: string; ai: boolean } | string; summary_at?: string; assigned_to: string | null };
  messages: Msg[]; patient: { id: string; first_name: string; last_name: string; language: string } | null;
  next_appointment: { start_at: string } | null; escalation: { id: string; level: string; reason: string; status: string; due_at: string; assigned_to: string | null } | null;
};
type Filter = "toutes" | "non_lues" | "escalades" | "ia_en_pause" | "a_moi";

export default function Messagerie() {
  const { query } = useLocation();
  const [filter, setFilter] = useState<Filter>((query.get("filter") as Filter) || "toutes");
  const [q, setQ] = useState("");
  const fixPhone = (v: string | null) => (v ? v.replace(/^ /, "+") : v); // « + » non encodé dans un lien = espace
  const [phone, setPhone] = useState<string | null>(fixPhone(query.get("phone")));
  const [view, setView] = useState<"conversations" | "escalades" | "campagnes">("conversations");
  const list = useAsync(() => api.get<{ items: Conv[] }>("/conversations", { filter, q }), [filter, q]);
  useInterval(list.reload, 20000);
  useEffect(() => { const p = fixPhone(query.get("phone")); if (p) setPhone(p); }, [query.get("phone")]);
  return (
    <>
      <PageHead title="Messagerie" kicker="WhatsApp, SMS et espace patient au même endroit" actions={<Tabs value={view} onChange={setView} items={[{ id: "conversations", label: "Conversations" }, { id: "escalades", label: "Escalades" }, { id: "campagnes", label: "Campagnes" }]} />} />
      {view === "escalades" && <Escalations onOpen={(p) => { setPhone(p); setView("conversations"); }} />}
      {view === "campagnes" && <Campaigns />}
      {view === "conversations" && (
        <div className="msg-grid">
          <Card pad={false} className="msg-list">
            <div className="col gap-s" style={{ padding: 14 }}>
              <input className="input" placeholder="Rechercher…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Rechercher une conversation" />
              <Select className="input" value={filter} onChange={(e) => setFilter(e.target.value as Filter)} aria-label="Filtre">
                <option value="toutes">Toutes</option><option value="non_lues">Non lues</option><option value="escalades">Escalades</option><option value="ia_en_pause">Bot en pause</option><option value="a_moi">Qui me sont confiées</option>
              </Select>
            </div>
            <div className="list" style={{ maxHeight: "68vh", overflowY: "auto", padding: "0 8px 8px" }}>
              {list.loading && !list.data ? <Loading /> : !list.data?.items.length ? <Empty icon="messages" title="Aucune conversation" /> : <Paged items={list.data.items}>{(pg) => pg.map((c) => (
                <button key={c.phone} className="list-item" aria-current={phone === c.phone} onClick={() => { setPhone(c.phone); navigate(`/messagerie?phone=${encodeURIComponent(c.phone)}`, true); }}>
                  <span className="col grow" style={{ minWidth: 0 }}>
                    <span className="row gap-s between"><strong style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{c.first_name ? fmt.name(c) : fmt.phone(c.phone)}</strong><span className="small muted">{c.last_at ? fmt.ago(c.last_at) : ""}</span></span>
                    <span className="small muted" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{c.last_direction === "out" ? "Vous : " : ""}{c.last_body}</span>
                    <span className="row gap-xs">{c.escalation_level ? <Badge tone={c.escalation_level === "urgent" ? "alert" : "ochre"}>Escalade</Badge> : null}{c.ai_paused ? <Badge>Bot en pause</Badge> : null}</span>
                  </span>
                  {c.unread ? <span className="nav-badge">{c.unread}</span> : null}
                </button>
              ))}</Paged>}
            </div>
          </Card>
          {phone ? <ThreadView phone={phone} onChanged={list.reload} /> : <><Card><Empty icon="messages" title="Choisissez une conversation" /></Card><span /></>}
        </div>
      )}
    </>
  );
}

function ThreadView({ phone, onChanged }: { phone: string; onChanged: () => void }) {
  const me = useMe();
  const ref = useRefData();
  const { data, error, reload } = useAsync(() => api.get<Thread>(`/conversations/${encodeURIComponent(phone)}`), [phone]);
  const [text, setText] = useState("");
  const [note, setNote] = useState(false);
  const [channel, setChannel] = useState<"whatsapp" | "sms" | "email">("whatsapp");
  const [quick, setQuick] = useState<{ id: string; label: string; body: string }[]>([]);
  const [summary, setSummary] = useState<{ points: string[]; todo: string; ai: boolean } | null>(null);
  const { busy, run } = useAction();
  const chatRef = useRef<HTMLDivElement>(null);
  useInterval(reload, 15000);
  useEffect(() => { api.get<{ items: typeof quick }>("/quick-replies").then((r) => setQuick(r.items)).catch(() => undefined); }, []);
  useEffect(() => { void api.patch(`/conversations/${encodeURIComponent(phone)}`, { mark_read: true }).then(onChanged).catch(() => undefined); setSummary(null); setText(""); }, [phone]);
  useEffect(() => { chatRef.current?.scrollTo({ top: chatRef.current.scrollHeight }); }, [data?.messages.length]);
  useEffect(() => { if (data && typeof data.conversation.summary === "object" && data.conversation.summary) setSummary(data.conversation.summary); }, [data]);
  if (error) return <ErrorBox error={error} onRetry={reload} />;
  if (!data) return <Card><Loading /></Card>;
  const enc = encodeURIComponent(phone);
  async function send() {
    if (!text.trim()) return;
    const r = note ? await run(() => api.post(`/conversations/${enc}/note`, { body: text }), "Note ajoutée") : await run(() => api.post<{ sent: boolean; channel: string; errors?: string[] }>(`/conversations/${enc}/send`, { body: text, channel, translate: !!data?.patient && data.patient.language !== "fr" }));
    if (r) {
      if (!note && !(r as { sent: boolean }).sent) void tell("Le message n'a pas pu partir (aucun canal configuré ou refus). Il reste visible pour un renvoi.");
      setText("");
      void reload();
      onChanged();
    }
  }
  const paused = !!data.conversation.ai_paused;
  const esc = data.escalation;
  return (
    <>
      <Card className="msg-thread">
        <div className="row between wrap gap-s">
          <div className="col">
            <h2>{data.patient ? fmt.name(data.patient) : fmt.phone(phone)}</h2>
            <span className="small muted">{fmt.phone(phone)}{data.patient && data.patient.language !== "fr" ? ` · langue : ${data.patient.language} (traduction auto)` : ""}</span>
          </div>
          <Button small variant={paused ? "primary" : "dark"} icon="ecoute" onClick={async () => { await run(() => api.patch(`/conversations/${enc}`, { ai_paused: !paused }), paused ? "Le bot répond de nouveau" : "Vous avez la main, le bot se tait"); void reload(); onChanged(); }}>{paused ? "Rendre la main au bot" : "Je prends la conversation"}</Button>
        </div>
        <div className="chat" ref={chatRef} aria-live="polite">
          {data.messages.map((m) => (
            <div key={m.id} className={`bubble ${m.direction === "note" ? "bubble-note" : m.direction === "in" ? "bubble-in" : m.author === "bot" || m.author === "systeme" ? "bubble-bot" : "bubble-out"}`}>
              {m.body}
              <span className="bubble-meta">
                {m.direction === "note" ? `Note interne · ${m.user_first_name ?? ""}` : m.direction === "in" ? "Patient" : m.author === "bot" ? "Bot" : m.author === "systeme" ? "Automatique" : m.user_first_name ?? "Cabinet"}
                {" · "}{fmt.dateTime(m.created_at)}{m.channel !== "whatsapp" && m.channel !== "interne" ? ` · ${m.channel}` : ""}{m.status === "non_envoye" ? " · NON ENVOYÉ" : ""}
              </span>
            </div>
          ))}
          {!data.messages.length && <Empty icon="messages" title="Pas encore de message" />}
        </div>
        <div className="row gap-xs wrap">
          {quick.map((q) => <button key={q.id} className="btn btn-sm" onClick={() => setText(q.body.replace("[PRENOM]", data.patient?.first_name ?? ""))}>{q.label}</button>)}
          <Button small icon="ecoute" busy={busy} onClick={async () => { const r = await run(() => api.post<{ body: string }>(`/conversations/${enc}/draft`)); if (r) setText(r.body); }}>Proposer une réponse</Button>
        </div>
        <div className="col gap-s">
          <textarea className="input" value={text} onChange={(e) => setText(e.target.value)} placeholder={note ? "Note visible uniquement par l'équipe…" : `Écrire à ${data.patient?.first_name ?? "ce patient"}…`} style={note ? { background: "var(--ocre-soft)", minHeight: 80 } : { minHeight: 80 }}
            onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) void send(); }} />
          <div className="row gap-s wrap between">
            <span className="row gap-s wrap">
              <label className="check small"><input type="checkbox" checked={note} onChange={(e) => setNote(e.target.checked)} />Note interne</label>
              {!note && <Select className="input" style={{ minHeight: 34, width: "auto" }} value={channel} onChange={(e) => setChannel(e.target.value as typeof channel)} aria-label="Canal"><option value="whatsapp">WhatsApp (SMS si échec)</option><option value="sms">SMS</option><option value="email">E-mail</option></Select>}
            </span>
            <Button variant="primary" icon="fleche" busy={busy} onClick={send} disabled={!text.trim()}>{note ? "Ajouter la note" : "Envoyer"}</Button>
          </div>
          {!note && !paused ? <span className="small muted">En répondant vous-même, le bot se met en pause sur cette conversation.</span> : null}
        </div>
      </Card>
      <div className="col gap-m msg-side">
        <Card dark title={<span className="row gap-s"><Icon name="ecoute" color="#D99A2B" />Résumé</span>} actions={<Button small variant="dark" style={{ borderColor: "#4A443D" }} busy={busy} onClick={async () => { const r = await run(() => api.post<{ points: string[]; todo: string; ai: boolean }>(`/conversations/${enc}/summary`)); if (r) setSummary(r); }}>{summary ? "Actualiser" : "Résumer"}</Button>}>
          {summary ? (
            <>
              <ul style={{ margin: 0, paddingLeft: 18 }}>{summary.points.map((p, i) => <li key={i}>{p}</li>)}</ul>
              {summary.todo ? <span><strong>À faire : </strong>{summary.todo.replace(/^À faire\s*:\s*/i, "")}</span> : null}
              {!summary.ai ? <span className="small muted">Résumé simple (IA non configurée).</span> : null}
            </>
          ) : <span className="muted small">Un clic pour résumer toute la conversation.</span>}
        </Card>
        {esc ? (
          <Card title={<span className="row gap-s"><Icon name="escalade" accent="#B3261E" />{esc.level === "urgent" ? "Escalade urgente" : esc.level === "info" ? "Pour information" : "Escalade à traiter"}</span>} className="card-alert">
            <span>{esc.reason || "À traiter"}</span>
            {esc.due_at ? <span className="small muted">À traiter avant {fmt.dateTime(esc.due_at)}</span> : null}
            <div className="row gap-s wrap">
              {([["ouverte", "Ouverte"], ["en_cours", "En cours"], ["resolue", "Résolue"]] as const).map(([k, l]) => (
                <button key={k} className="btn btn-sm" aria-pressed={esc.status === k} style={esc.status === k ? { background: "var(--encre)", color: "var(--lin)" } : undefined}
                  onClick={async () => { await run(() => api.patch(`/escalations/${esc.id}`, { status: k }), k === "resolue" ? "Escalade résolue, le bot reprend" : "Statut mis à jour"); void reload(); onChanged(); }}>{l}</button>
              ))}
            </div>
          </Card>
        ) : null}
        <Card title="Patient">
          <div className="row between small"><span className="muted">Prochain rdv</span><strong>{data.next_appointment ? fmt.dateTime(data.next_appointment.start_at) : "—"}</strong></div>
          <Field label="Confiée à">
            <Select value={data.conversation.assigned_to ?? ""} onChange={async (e) => { await run(() => api.patch(`/conversations/${enc}`, { assigned_to: e.target.value || null }), "Conversation confiée"); void reload(); }}>
              <option value="">Non attribuée</option>{ref.users.map((u) => <option key={u.id} value={u.id}>{u.id === me.user.id ? "Moi" : fmt.name(u)}</option>)}
            </Select>
          </Field>
          {data.patient ? <Button small icon="patients" onClick={() => navigate(`/patients/${data.patient!.id}`)}>Ouvrir la fiche</Button> : <Button small icon="plus" onClick={() => navigate(`/patients?nouveau=1`)}>Créer la fiche</Button>}
        </Card>
      </div>
    </>
  );
}

function Escalations({ onOpen }: { onOpen: (phone: string) => void }) {
  const [all, setAll] = useState(false);
  const { data, reload } = useAsync(() => api.get<{ items: { id: string; phone: string; first_name: string | null; last_name: string | null; level: string; reason: string; status: string; due_at: string; overdue: boolean; opened_at: string; assignee_first_name: string | null }[] }>("/escalations", { status: all ? "toutes" : "ouvertes" }), [all]);
  const { run } = useAction();
  const label: Record<string, string> = { ouverte: "Ouverte", en_cours: "En cours", attente_patient: "En attente du patient", resolue: "Résolue" };
  return (
    <Card title="Escalades" actions={<label className="check small"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />Voir aussi les résolues</label>}>
      {!data ? <Loading /> : !data.items.length ? <Empty icon="valider" title="Aucune escalade ouverte" /> : (
        <div className="table-wrap"><table className="table"><thead><tr><th>Patient</th><th>Niveau</th><th>Raison</th><th>Statut</th><th>Confiée à</th><th>Échéance</th><th /></tr></thead>
          <tbody>{<Paged items={data.items} table>{(pg) => pg.map((e) => (
            <tr key={e.id}>
              <td><button className="btn btn-sm" onClick={() => onOpen(e.phone)}>{e.first_name ? fmt.name(e) : fmt.phone(e.phone)}</button></td>
              <td><Badge tone={e.level === "urgent" ? "alert" : e.level === "normal" ? "ochre" : "neutral"}>{e.level}</Badge></td>
              <td style={{ maxWidth: 320 }}>{e.reason}</td>
              <td>{label[e.status]}</td>
              <td>{e.assignee_first_name ?? "—"}</td>
              <td>{e.overdue ? <Badge tone="alert">En retard</Badge> : e.due_at ? fmt.dateTime(e.due_at) : "—"}</td>
              <td>{e.status !== "resolue" && <Button small onClick={async () => { await run(() => api.patch(`/escalations/${e.id}`, { status: "resolue" }), "Résolue"); void reload(); }}>Résoudre</Button>}</td>
            </tr>
          ))}</Paged>}</tbody></table></div>
      )}
    </Card>
  );
}

function Campaigns() {
  const me = useMe();
  const { data, reload } = useAsync(() => api.get<{ items: { id: string; name: string; body: string; status: string; recipients: number; created_at: string; sent_at: string }[] }>("/campaigns"));
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState({ name: "", body: "Bonjour [PRENOM], ", tag: "", inactive_days: "" });
  const [preview, setPreview] = useState<{ count: number; sample: string[] } | null>(null);
  const { busy, run } = useAction();
  const audience = () => ({ ...(form.tag ? { tag: form.tag } : {}), ...(form.inactive_days ? { inactive_days: Number(form.inactive_days) } : {}) });
  if (me.user.role !== "titulaire" && me.user.role !== "secretariat") return <Card><p className="muted">Réservé au titulaire et au secrétariat.</p></Card>;
  return (
    <>
      <Card title="Campagnes" actions={<Button small variant="primary" icon="plus" onClick={() => setEditing(true)}>Nouvelle campagne</Button>}>
        <p className="small muted">Uniquement aux patients ayant accepté les informations du cabinet. Chaque message rappelle comment se désabonner (réponse STOP).</p>
        {!data ? <Loading /> : !data.items.length ? <Empty icon="messages" title="Aucune campagne" /> : (
          <div className="list">{<Paged items={data.items}>{(pg) => pg.map((c) => (
            <div key={c.id} className="list-item" style={{ cursor: "default" }}>
              <span className="grow col"><strong>{c.name}</strong><span className="small muted">{c.body.slice(0, 100)}</span></span>
              {c.status === "envoyee" ? <Badge tone="sage">Envoyée à {c.recipients}</Badge> : me.user.role === "titulaire" ? <Button small variant="primary" busy={busy} onClick={async () => { if (!(await ask("Envoyer cette campagne maintenant ?"))) return; await run(() => api.post(`/campaigns/${c.id}/send`), "Campagne envoyée"); void reload(); }}>Envoyer</Button> : <Badge>Brouillon</Badge>}
            </div>
          ))}</Paged>}</div>
        )}
      </Card>
      {editing && (
        <Modal title="Nouvelle campagne" onClose={() => setEditing(false)} footer={<><Button onClick={() => setEditing(false)}>Annuler</Button><Button variant="primary" busy={busy} onClick={async () => { const r = await run(() => api.post("/campaigns", { name: form.name, body: form.body, audience: audience() }), "Brouillon enregistré"); if (r) { setEditing(false); void reload(); } }}>Enregistrer le brouillon</Button></>}>
          <Field label="Nom"><input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Ex. : Atelier dos de janvier" /></Field>
          <Field label="Message" hint="[PRENOM] est remplacé par le prénom du patient."><textarea value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} /></Field>
          <div className="form-grid">
            <Field label="Étiquette (facultatif)"><input value={form.tag} onChange={(e) => setForm({ ...form, tag: e.target.value })} /></Field>
            <Field label="Sans rendez-vous depuis (jours)"><input type="number" value={form.inactive_days} onChange={(e) => setForm({ ...form, inactive_days: e.target.value })} /></Field>
          </div>
          <Button small onClick={async () => { const r = await run(() => api.post<{ count: number; sample: string[] }>("/campaigns/preview", { name: form.name || "x", body: form.body || "x", audience: audience() })); if (r) setPreview(r); }}>Combien de patients ?</Button>
          {preview && <p>{preview.count} patient(s) : {preview.sample.join(", ")}{preview.count > 10 ? "…" : ""}</p>}
        </Modal>
      )}
    </>
  );
}
