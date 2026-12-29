import { useState } from "react";
import { api } from "../lib/api";
import { fmt, navigate, useAsync } from "../lib/util";
import { Badge, Button, Card, Empty, Icon, Loading, PageHead, Tabs, useAction, Paged } from "../ui/kit";

type Doc = { id: string; kind: string; filename: string; mime: string; size: number; source: string; validated: number; created_at: string; patient_id: string | null; first_name: string | null; last_name: string | null };
const LABEL: Record<string, string> = { ordonnance: "Ordonnance", imagerie: "Imagerie", compte_rendu: "Compte rendu", bilan: "Bilan", consentement: "Consentement", contrat: "Contrat", facture_fournisseur: "Justificatif", video: "Vidéo", autre: "Autre" };

export default function Documents() {
  const [tab, setTab] = useState<"a_verifier" | "tous">("a_verifier");
  const { data, reload } = useAsync(() => api.get<{ items: Doc[] }>("/documents", { unvalidated: tab === "a_verifier" }), [tab]);
  const { run } = useAction();
  return (
    <>
      <PageHead kicker="Ordonnances et pièces reçues (WhatsApp, espace patient, cabinet)" title="Documents" actions={<Tabs value={tab} onChange={setTab} items={[{ id: "a_verifier", label: "À vérifier" }, { id: "tous", label: "Tous" }]} />} />
      <Card pad={false}>
        {!data ? <div style={{ padding: 20 }}><Loading /></div> : !data.items.length ? <Empty icon="document" title={tab === "a_verifier" ? "Tout est vérifié" : "Aucun document"} /> : (
          <div className="table-wrap"><table className="table"><thead><tr><th>Document</th><th>Type</th><th>Patient</th><th>Reçu</th><th /></tr></thead>
            <tbody>{<Paged items={data.items} table>{(pg) => pg.map((d) => (
              <tr key={d.id}>
                <td><a href={api.url(`/documents/${d.id}/file`)} target="_blank" rel="noopener noreferrer" className="row gap-s"><Icon name={d.mime.startsWith("video") ? "video" : "document"} />{d.filename}</a></td>
                <td><Badge>{LABEL[d.kind] ?? d.kind}</Badge></td>
                <td>{d.patient_id ? <a href={`/patients/${d.patient_id}`} onClick={(e) => { e.preventDefault(); navigate(`/patients/${d.patient_id}`); }}>{fmt.name(d)}</a> : <span className="muted">Non rattaché</span>}</td>
                <td>{fmt.dateTime(d.created_at)}</td>
                <td>{d.validated ? <Badge tone="sage">Vérifié</Badge> : <Button small onClick={async () => { await run(() => api.patch(`/documents/${d.id}`, { validated: true }), "Document vérifié"); void reload(); }}>Marquer vérifié</Button>}</td>
              </tr>
            ))}</Paged>}</tbody></table></div>
        )}
      </Card>
    </>
  );
}
