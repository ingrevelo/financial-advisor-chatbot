# -*- coding: utf-8 -*-
"""Dump the 'chunk right / answer wrong' cases with their gold key figures and the
generated answer, so each can be classified by hand (genuine extraction miss vs
over-refusal vs scoring artifact vs narrative-with-incidental-figure)."""
from __future__ import annotations

import json
from pathlib import Path

POC = Path(r"C:\Proyectos\AnyoneAI\fact-poc-resultados")
REPO = Path(r"C:\Proyectos\AnyoneAI\financial-advisor-chatbot")
DRAFT = POC / "parte2" / "enrichment_draft"
GEN = json.loads((POC / "parte3" / "out" / "generation_detail.json").read_text(encoding="utf-8"))

GOLD = {
    "NTAP": REPO / "tests" / "eval" / "ntap_2022_questions.json",
    "AAPL": DRAFT / "aapl_2022_validated.json",
    "MDRX": DRAFT / "mdrx_2021_validated.json",
    "MSFT": DRAFT / "msft_2021_validated.json",
    "CSCO": DRAFT / "csco_2020_validated.json",
    "FLWS": DRAFT / "flws_2021_validated.json",
    "PEGA": DRAFT / "pega_2020_validated.json",
}
kf_by_id = {}
for tkr, p in GOLD.items():
    data = json.loads(Path(p).read_text(encoding="utf-8"))
    for q in data["questions"]:
        qid = q.get("id")
        if qid:
            kf_by_id[qid] = q.get("key_figures", [])

fails = [g for g in GEN if g["numeric_q"] and g["retrieval_hit@5"] and not g["answer_correct"]]
print(f"{len(fails)} 'chunk right / answer wrong' cases\n" + "=" * 80)
for g in fails:
    print(f"\n### {g['id']}  [{g['answer_type']}]  grounded_kf={g['n_grounded_kf']} present={g['n_present_in_answer']}")
    print(f"Q: {g['question']}")
    kfs = kf_by_id.get(g["id"], [])
    print("GOLD key_figures:")
    for kf in kfs:
        print(f"   - {kf.get('label','')!r} = {kf.get('value')} (tol {kf.get('tolerance',0)})")
    print("ANSWER:")
    print("   " + (g["answer"].replace("\n", "\n   ")[:900] or "(empty)"))
