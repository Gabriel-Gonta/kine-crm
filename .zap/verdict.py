"""Lit le rapport JSON de ZAP, affiche chaque alerte (annotations GitHub + résumé) et échoue
sur toute alerte de risque Moyen ou Élevé qui n'est pas explicitement acceptée dans .zap/rules.tsv."""

import json
import os
import sys

report, rules = sys.argv[1], sys.argv[2]
accepted = set()
with open(rules) as f:
    for line in f:
        parts = line.strip().split("\t")
        if parts and parts[0].isdigit() and len(parts) > 1 and parts[1] == "IGNORE":
            accepted.add(parts[0])

data = json.load(open(report))
rows, blocking = [], 0
for site in data.get("site", []):
    for a in site.get("alerts", []):
        rid, risk, name = a.get("pluginid", "?"), int(a.get("riskcode", 0)), a.get("alert", "?")
        uri = (a.get("instances") or [{}])[0].get("uri", "")
        status = "acceptée" if rid in accepted else ("BLOQUANTE" if risk >= 2 else "info")
        if status == "BLOQUANTE":
            blocking += 1
            print(f"::error title=ZAP {rid}::{name} (risque {risk}) sur {uri}")
        else:
            print(f"::notice title=ZAP {rid}::{name} (risque {risk}, {status}) sur {uri}")
        rows.append(f"| {rid} | {name} | {risk} | {status} |")

summary = os.environ.get("GITHUB_STEP_SUMMARY")
if summary:
    with open(summary, "a") as f:
        f.write("### Attaque ZAP\n\n| Règle | Alerte | Risque (0-3) | Verdict |\n|---|---|---|---|\n")
        f.write("\n".join(rows) or "| – | Aucune alerte | – | ok |")
        f.write(f"\n\n**{blocking} alerte(s) bloquante(s).**\n")
print(f"{len(rows)} alerte(s), {blocking} bloquante(s)")
sys.exit(1 if blocking else 0)
