import { useState } from "react";
import { api } from "../lib/api";
import { fmt, ROLE_LABEL, useAsync } from "../lib/util";
import { Badge, Button, Card, Field, PageHead, useAction, Paged } from "../ui/kit";
import { useMe } from "../App";

export default function Compte() {
  const me = useMe();
  const sessions = useAsync(() => api.get<{ items: { id: string; created_at: string; last_seen_at: string; ip: string; user_agent: string; current: boolean }[] }>("/auth/sessions"));
  const [pwd, setPwd] = useState({ current: "", next: "", again: "" });
  const { busy, run } = useAction();
  return (
    <>
      <PageHead title="Mon compte" kicker={`${fmt.name(me.user)} · ${ROLE_LABEL[me.user.role]}`} />
      <div className="grid-2">
        <Card title="Mot de passe">
          <Field label="Mot de passe actuel"><input type="password" autoComplete="current-password" value={pwd.current} onChange={(e) => setPwd({ ...pwd, current: e.target.value })} /></Field>
          <Field label="Nouveau" hint="12 caractères minimum, 3 types de caractères."><input type="password" autoComplete="new-password" value={pwd.next} onChange={(e) => setPwd({ ...pwd, next: e.target.value })} /></Field>
          <Field label="Confirmez"><input type="password" autoComplete="new-password" value={pwd.again} onChange={(e) => setPwd({ ...pwd, again: e.target.value })} /></Field>
          <Button variant="primary" busy={busy} disabled={!pwd.current || pwd.next.length < 12 || pwd.next !== pwd.again} onClick={async () => { const r = await run(() => api.post("/auth/password", { current: pwd.current, new: pwd.next }), "Mot de passe changé, vos autres appareils sont déconnectés"); if (r) setPwd({ current: "", next: "", again: "" }); }}>Changer le mot de passe</Button>
        </Card>
        <Card title="Appareils connectés">
          <p className="small muted">Double authentification : {me.user.totp_enabled ? <Badge tone="sage">activée</Badge> : <Badge tone="ochre">non activée</Badge>}. En cas de téléphone perdu, demandez au titulaire de réinitialiser votre accès.</p>
          <div className="list">{<Paged items={sessions.data?.items ?? []}>{(pg) => pg.map((s) => (
            <div key={s.id} className="list-item" style={{ cursor: "default" }}>
              <span className="grow col"><span>{/Mobile|iPhone|Android/.test(s.user_agent) ? "Téléphone" : "Ordinateur"} · {s.ip || "adresse inconnue"}</span><span className="small muted">dernière activité {fmt.ago(s.last_seen_at)}</span></span>
              {s.current ? <Badge tone="sage">Cet appareil</Badge> : <Button small onClick={async () => { await run(() => api.del(`/auth/sessions/${s.id}`), "Appareil déconnecté"); void sessions.reload(); }}>Déconnecter</Button>}
            </div>
          ))}</Paged>}</div>
        </Card>
      </div>
    </>
  );
}
