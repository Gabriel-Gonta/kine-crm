import { useState } from "react";
import { api } from "../lib/api";
import { fmt, useAsync } from "../lib/util";
import { Card, Empty, Loading, PageHead, Paged } from "../ui/kit";
import { Select } from "../ui/controls";

type Row = { id: number; at: string; actor: string; action: string; entity: string; entity_id: string; ip: string; detail: string };

export default function Audit() {
  const [entity, setEntity] = useState("");
  const { data } = useAsync(() => api.get<{ items: Row[] }>("/audit", { entity, limit: 500 }), [entity]);
  return (
    <>
      <PageHead title="Journal d'audit" kicker="Qui a consulté ou modifié quoi, et quand. Non modifiable." actions={
        <Select className="input" style={{ width: "auto" }} value={entity} onChange={(e) => setEntity(e.target.value)} aria-label="Filtrer">
          <option value="">Tout</option><option value="patient">Dossiers patients</option><option value="user">Comptes et connexions</option><option value="appointment">Rendez-vous</option><option value="invoice">Facturation</option><option value="door">Porte</option><option value="document">Documents</option><option value="settings">Réglages</option>
        </Select>
      } />
      <Card pad={false}>
        {!data ? <div style={{ padding: 20 }}><Loading /></div> : !data.items.length ? <Empty icon="document" title="Rien pour l'instant" /> : (
          <div className="table-wrap"><table className="table"><thead><tr><th>Quand</th><th>Qui</th><th>Action</th><th>Objet</th><th>Détail</th><th>Adresse IP</th></tr></thead>
            <tbody>{<Paged items={data.items} table>{(pg) => pg.map((r) => <tr key={r.id}><td className="mono small">{fmt.dateTime(r.at)}</td><td>{r.actor}</td><td>{r.action.replace(/_/g, " ")}</td><td className="small">{r.entity} <span className="mono muted">{r.entity_id.slice(0, 8)}</span></td><td className="small" style={{ maxWidth: 280 }}>{r.detail}</td><td className="mono small">{r.ip}</td></tr>)}</Paged>}</tbody></table></div>
        )}
      </Card>
    </>
  );
}
