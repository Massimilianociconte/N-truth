#!/usr/bin/env python3
"""Raccoglie articoli open access CC BY o CC0 con una sezione Metodi, per il silver.

Fonte: Europe PMC (ricerca per sezione ``METHODS``), un pool per strato tematico
del dominio N-Truth (roditori, pozzetti, donatori, imaging, istologia, organoidi,
omiche...). Ammissione per articolo e fail-closed:

1. campo licenza dell'API ``cc by`` o ``cc0``;
2. nodo ``<license>`` del JATS con URL Creative Commons BY (qualsiasi versione) o
   CC0, e nessun segno di NC, ND o SA in tutto il testo della licenza;
3. tipo di articolo di ricerca e sezione Metodi riconoscibile;
4. nessuna sovrapposizione con articoli gia usati altrove (SourceData, MeasEval,
   pilot JATS riservato all'ancora reale, bootstrap locale, casi di validazione).

Ogni rifiuto e registrato. I testi restano sul volume dati (mai nel repository):
``raw/silver_methods/<versione>/articles/PMCID.xml`` con ``provenance.jsonl``,
``rejected.jsonl`` e ``collection_manifest.json``. La selezione e deterministica:
stesso seed, stessi candidati, stesso ordine.

Uso:
  python3 training/silver/harvest_methods.py --root "$NTRUTH_DATA_ARCHIVE" \\
      --repo . --version v2026-09-27 --per-stratum 45

Silver mirato (profilo ``targeted``, costrutti rari; articoli della prima raccolta
esclusi):
  python3 training/silver/harvest_methods.py --root "$NTRUTH_DATA_ARCHIVE" \\
      --repo . --version v2026-09-30 --profile targeted --per-stratum 32 \\
      --exclude-version v2026-09-27
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

APP_VERSION = "1.2.0"  # 1.2.0: profilo mirato, esclusione delle raccolte precedenti
USER_AGENT = f"NTruthSilverMethods/{APP_VERSION} (research; contact via repository)"
BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest"

FILTER = 'OPEN_ACCESS:y AND HAS_FT:y AND IN_EPMC:y AND (LICENSE:"cc by" OR LICENSE:"cc0")'

#: L'API ordina per data: un pool per fascia di anni evita un corpus tutto del 2026 e
#: porta stili di scrittura di epoche diverse.
YEAR_BUCKETS = ("2014 TO 2017", "2018 TO 2020", "2021 TO 2023", "2024 TO 2026")

#: Strati tematici: coprono i tipi di unita dell'ontologia N-Truth e stili di scrittura
#: diversi. Ogni strato contribuisce lo stesso numero di articoli.
STRATA: dict[str, str] = {
    "rodent_housing": 'METHODS:"per cage" AND (METHODS:"mice" OR METHODS:"rats")',
    "rodent_breeding": 'METHODS:"litters" AND METHODS:"pups" AND METHODS:"dams"',
    "rodent_groups": (
        '(METHODS:"mice per group" OR METHODS:"rats per group" OR METHODS:"animals per group")'
    ),
    "cell_wells": 'METHODS:"96-well" AND METHODS:"triplicate" AND METHODS:"cells"',
    "cell_line_experiments": 'METHODS:"independent experiments" AND METHODS:"cell line"',
    "primary_cultures": 'METHODS:"primary cultures" AND METHODS:"coverslips"',
    "human_donors": 'METHODS:"donors" AND (METHODS:"PBMC" OR METHODS:"PBMCs")',
    "patient_samples": 'METHODS:"biopsies" AND METHODS:"patients" AND METHODS:"sections"',
    "imaging_fields": 'METHODS:"fields of view" AND METHODS:"cells"',
    "imaging_rois": 'METHODS:"regions of interest" AND METHODS:"images" AND METHODS:"mice"',
    "histology_sections": 'METHODS:"sections" AND METHODS:"per animal"',
    "organoids": 'METHODS:"organoids" AND METHODS:"wells"',
    "explants_slices": '(METHODS:"explants" OR METHODS:"organotypic slices")',
    "omics_libraries": 'METHODS:"libraries" AND METHODS:"sequencing" AND METHODS:"pooled"',
    "zebrafish": 'METHODS:"zebrafish" AND METHODS:"larvae" AND METHODS:"embryos"',
    "replicate_structure": 'METHODS:"biological replicates" AND METHODS:"technical replicates"',
    "flow_cytometry": 'METHODS:"flow cytometry" AND METHODS:"n =" AND METHODS:"mice"',
    "electrophysiology": 'METHODS:"recordings" AND METHODS:"neurons" AND METHODS:"slices"',
}

#: Strati mirati (profilo ``targeted``, silver v2): i costrutti rari nel primo silver
#: e decisivi per la pseudoreplicazione e il ciclo di vita dei conteggi. Nel primo
#: silver le gabbie contate erano 3, le coorti 1, i lotti 2, le madri 31 su 1.747
#: conteggi; esclusioni, n analizzati e pianificati non avevano un'etichetta.
TARGETED_STRATA: dict[str, str] = {
    "cage_units": (
        '(METHODS:"cages were randomly" OR METHODS:"cage as the experimental unit" OR '
        'METHODS:"cage was the experimental unit" OR METHODS:"cages per group" OR '
        'METHODS:"cages per treatment")'
    ),
    "litter_design": (
        '(METHODS:"litter effect" OR METHODS:"per litter" OR METHODS:"from each litter" OR '
        'METHODS:"litters per group") AND (METHODS:"dams" OR METHODS:"pups")'
    ),
    "cohorts": (
        '(METHODS:"independent cohorts" OR METHODS:"two cohorts" OR METHODS:"three cohorts" OR '
        'METHODS:"separate cohorts") AND (METHODS:"mice" OR METHODS:"rats")'
    ),
    "technical_biological": (
        '(METHODS:"technical triplicates" OR METHODS:"technical duplicates" OR '
        'METHODS:"technical replicates") AND METHODS:"biological replicates"'
    ),
    "pooled_samples": (
        'METHODS:"were pooled" AND (METHODS:"pools" OR METHODS:"pool of" OR '
        'METHODS:"pooled from") AND (METHODS:"mice" OR METHODS:"larvae" OR METHODS:"animals" '
        'OR METHODS:"donors")'
    ),
    "batches": (
        'METHODS:"batches" AND (METHODS:"batch effect" OR METHODS:"independent batches" OR '
        'METHODS:"different batches")'
    ),
    "exclusions": (
        '(METHODS:"were excluded from the analysis" OR METHODS:"were excluded from analysis" '
        'OR METHODS:"excluded from further analysis") AND (METHODS:"mice" OR METHODS:"rats" '
        'OR METHODS:"animals")'
    ),
    "attrition": (
        '(METHODS:"died" OR METHODS:"humane endpoint" OR METHODS:"were euthanized before") AND '
        'METHODS:"excluded" AND (METHODS:"mice" OR METHODS:"rats")'
    ),
    "sample_size_planning": (
        '(METHODS:"power analysis" OR METHODS:"sample size was calculated" OR '
        'METHODS:"sample size calculation" OR METHODS:"sample size was determined") AND '
        '(METHODS:"mice" OR METHODS:"rats" OR METHODS:"animals")'
    ),
    "allocation": (
        '(METHODS:"randomly assigned" OR METHODS:"randomly allocated" OR '
        'METHODS:"randomly divided") AND METHODS:"per group" AND (METHODS:"mice" OR '
        'METHODS:"rats")'
    ),
    "analyzed_n": (
        '(METHODS:"included in the analysis" OR METHODS:"included in the final analysis" OR '
        'METHODS:"were analyzed per" OR METHODS:"were analysed per") AND (METHODS:"mice" OR '
        'METHODS:"rats" OR METHODS:"animals" OR METHODS:"samples")'
    ),
    "plate_units": (
        '(METHODS:"independent plates" OR METHODS:"per plate" OR METHODS:"separate plates" OR '
        'METHODS:"different plates") AND METHODS:"wells"'
    ),
    "donor_replicates": (
        'METHODS:"donors" AND (METHODS:"technical replicates" OR METHODS:"in triplicate") AND '
        '(METHODS:"cells" OR METHODS:"samples")'
    ),
    "zebrafish_clutches": 'METHODS:"clutches" AND METHODS:"larvae"',
    "aliquots_thaws": (
        'METHODS:"aliquots" AND (METHODS:"freeze-thaw" OR METHODS:"thawed") AND '
        '(METHODS:"samples" OR METHODS:"serum" OR METHODS:"plasma")'
    ),
}

#: Strati mirati del terzo giro (profilo ``targeted2``, silver v1.4): i tipi e le fasi
#: ancora scarsi dopo i due silver (conteggi di passaggi di coltura e scongelamenti 0,
#: linee cellulari e corse 7, librerie 13, coorti, organoidi e colture primarie 15,
#: piastre 19, oggetti 21, pool 27, lotti 29; fase pianificata 53) e i contesti
#: umani e in vitro, meno coperti dei roditori.
TARGETED2_STRATA: dict[str, str] = {
    "organoid_lines": (
        'METHODS:"organoids" AND (METHODS:"organoid lines" OR METHODS:"independent organoid" '
        'OR METHODS:"organoids per" OR METHODS:"organoids from each")'
    ),
    "primary_preparations": (
        '(METHODS:"primary cultures" OR METHODS:"primary neurons" OR METHODS:"primary '
        'hepatocytes" OR METHODS:"primary cells") AND (METHODS:"independent cultures" OR '
        'METHODS:"independent preparations" OR METHODS:"separate cultures" OR '
        'METHODS:"independent isolations")'
    ),
    "cell_passages": (
        '(METHODS:"passage number" OR METHODS:"between passages" OR METHODS:"at passage" OR '
        'METHODS:"passages 3") AND (METHODS:"independent experiments" OR '
        'METHODS:"biological replicates")'
    ),
    "cell_line_panels": (
        '(METHODS:"cell lines were" OR METHODS:"per cell line" OR METHODS:"each cell line") '
        'AND (METHODS:"independent experiments" OR METHODS:"in triplicate")'
    ),
    "sequencing_runs": (
        '(METHODS:"sequencing run" OR METHODS:"flow cell" OR METHODS:"lanes") AND '
        'METHODS:"libraries" AND (METHODS:"per sample" OR METHODS:"pooled" OR '
        'METHODS:"multiplexed")'
    ),
    "human_cohorts": (
        '(METHODS:"discovery cohort" OR METHODS:"validation cohort" OR METHODS:"replication '
        'cohort" OR METHODS:"independent cohort") AND (METHODS:"participants" OR '
        'METHODS:"patients")'
    ),
    "human_attrition": (
        '(METHODS:"lost to follow-up" OR METHODS:"withdrew" OR METHODS:"dropped out" OR '
        'METHODS:"were excluded because") AND (METHODS:"participants" OR METHODS:"patients")'
    ),
    "planned_size_human": (
        '(METHODS:"power analysis" OR METHODS:"sample size calculation" OR METHODS:"sample '
        'size was calculated") AND (METHODS:"participants" OR METHODS:"patients" OR '
        'METHODS:"samples")'
    ),
    "pools_per": (
        '(METHODS:"per pool" OR METHODS:"each pool" OR METHODS:"pools of") AND '
        '(METHODS:"pooled" OR METHODS:"pools")'
    ),
    "processing_batches": (
        '(METHODS:"in two batches" OR METHODS:"in three batches" OR METHODS:"per batch" OR '
        'METHODS:"processed in batches" OR METHODS:"each batch")'
    ),
    "objects_per": (
        '(METHODS:"nuclei per" OR METHODS:"puncta per" OR METHODS:"spines per" OR '
        'METHODS:"colonies per" OR METHODS:"cells per image") AND (METHODS:"images" OR '
        'METHODS:"fields")'
    ),
    "plates_per": (
        '(METHODS:"plates per" OR METHODS:"per plate" OR METHODS:"independent plates") AND '
        '(METHODS:"colonies" OR METHODS:"organoids" OR METHODS:"cells")'
    ),
    "exclusions_invitro": (
        '(METHODS:"were excluded" OR METHODS:"were discarded") AND (METHODS:"wells" OR '
        'METHODS:"recordings" OR METHODS:"images" OR METHODS:"cells")'
    ),
    "explants_per": '(METHODS:"explants per" OR METHODS:"explants from each" OR '
    'METHODS:"explants were" ) AND METHODS:"cultured"',
    "thaws": (
        '(METHODS:"freeze-thaw cycles" OR METHODS:"thawed once" OR METHODS:"single thaw" OR '
        'METHODS:"repeated freeze") AND METHODS:"aliquots"'
    ),
}

PROFILES: dict[str, dict[str, str]] = {
    "base": STRATA,
    "targeted": TARGETED_STRATA,
    "targeted2": TARGETED2_STRATA,
}

ARTICLE_TYPES = {
    "research-article",
    "article",
    "brief-report",
    "short-report",
    "rapid-communication",
}

_BY = re.compile(r"creativecommons\.org/licen[cs]es/by/(\d\.\d)")
_ZERO = re.compile(r"creativecommons\.org/publicdomain/zero/1\.0")
_BY_TEXT = re.compile(r"\b(?:cc[- ]by|creative commons attribution)(?: license)?[ ,(]*(\d\.\d)")
_RESTRICTED = re.compile(
    r"by-nc|by-nd|by-sa|\bnc\b|\bnd\b|non-?commercial|no-?deriv|share-?alike|sharealike"
)

METHODS_TITLE = re.compile(
    r"^\s*(?:\d+[.\s]*)?(?:materials? and methods|methods|methods and materials|"
    r"experimental procedures|materials and experimental methods|star\s*\W?\s*methods|"
    r"experimental section|methodology|online methods)\b",
    re.IGNORECASE,
)


def utc_now() -> str:
    return dt.datetime.now(dt.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def http_get(url: str, timeout: int = 45, attempts: int = 8) -> bytes:
    """GET con attese crescenti (Europe PMC risponde 503 a raffiche sotto carico)."""

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return bytes(response.read())
        except Exception:
            if attempt == attempts - 1:
                raise
            time.sleep(min(60.0, 3.0 * 2**attempt))
    raise AssertionError("unreachable")


def stratum_pool(query: str, pool: int) -> list[dict[str, Any]]:
    """Pool dello strato: stessa quota per ogni fascia di anni, deduplicato per PMCID."""

    out: dict[str, dict[str, Any]] = {}
    for years in YEAR_BUCKETS:
        for item in search(f"({query}) AND PUB_YEAR:[{years}]", pool // len(YEAR_BUCKETS)):
            out.setdefault(str(item["pmcid"]), item)
    return list(out.values())


def search(query: str, pool: int) -> list[dict[str, Any]]:
    """Primi ``pool`` risultati (ordine dell'API), deduplicati per PMCID."""

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor = "*"
    while len(out) < pool:
        params = urllib.parse.urlencode(
            {
                "query": f"({query}) AND {FILTER}",
                "format": "json",
                "resultType": "core",
                "pageSize": str(min(pool, 250)),
                "cursorMark": cursor,
            }
        )
        payload = json.loads(http_get(f"{BASE}/search?{params}").decode("utf-8"))
        results = payload.get("resultList", {}).get("result", [])
        if not results:
            break
        for item in results:
            pmcid = str(item.get("pmcid") or "")
            if pmcid.startswith("PMC") and pmcid not in seen:
                seen.add(pmcid)
                out.append(item)
        next_cursor = payload.get("nextCursorMark")
        if not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor
        time.sleep(0.3)
    return out[:pool]


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def licence_of(root: ET.Element) -> dict[str, Any]:
    """Licenza dal JATS: ammessa solo CC BY (qualsiasi versione) o CC0, senza restrizioni."""

    evidence: list[str] = []
    for element in root.iter():
        if local(element.tag) != "license":
            continue
        for key, value in element.attrib.items():
            if key.endswith("href"):
                evidence.append(value)
        for child in element.iter():
            for key, value in child.attrib.items():
                if key.endswith("href"):
                    evidence.append(value)
        evidence.append(" ".join("".join(element.itertext()).split()))
    text = " ".join(evidence).lower()
    if not text:
        return {"verified": False, "reason": "no_license_node"}
    if _RESTRICTED.search(text):
        return {"verified": False, "reason": "restricted_terms", "evidence": text[:300]}
    by = _BY.search(text)
    if by:
        return {"verified": True, "licence": f"CC BY {by.group(1)}", "basis": "url"}
    if _ZERO.search(text):
        return {"verified": True, "licence": "CC0 1.0", "basis": "url"}
    by_text = _BY_TEXT.search(text)
    if by_text:
        return {"verified": True, "licence": f"CC BY {by_text.group(1)}", "basis": "text"}
    return {"verified": False, "reason": "no_cc_by_or_cc0_evidence", "evidence": text[:300]}


def methods_sections(root: ET.Element) -> list[ET.Element]:
    """Sezioni Metodi di primo livello del corpo (``sec-type`` o titolo)."""

    body = next((e for e in root.iter() if local(e.tag) == "body"), None)
    if body is None:
        return []
    found: list[ET.Element] = []
    for sec in body.iter():
        if local(sec.tag) != "sec" or any(sec is f or _contains(f, sec) for f in found):
            continue
        sec_type = (sec.attrib.get("sec-type") or "").lower()
        title = next((c for c in sec if local(c.tag) == "title"), None)
        title_text = " ".join("".join(title.itertext()).split()) if title is not None else ""
        if "method" in sec_type or METHODS_TITLE.match(title_text):
            found.append(sec)
    return found


def _contains(ancestor: ET.Element, node: ET.Element) -> bool:
    return any(child is node for child in ancestor.iter())


def exclusion_set(root: Path, repo: Path, previous_versions: Iterable[str] = ()) -> dict[str, str]:
    """DOI e PMCID gia usati altrove, con il motivo.

    ``previous_versions`` sono raccolte silver precedenti: i loro articoli non
    tornano in una raccolta nuova (un articolo, una sola raccolta e un solo split).
    """

    excluded: dict[str, str] = {}

    def add(identifier: str, reason: str) -> None:
        if identifier:
            excluded.setdefault(identifier.strip().lower(), reason)

    for version in previous_versions:
        for row in load_jsonl(root / "raw" / "silver_methods" / version / "provenance.jsonl"):
            add(str(row.get("pmcid") or ""), f"silver_{version}")
            add(str(row.get("doi") or ""), f"silver_{version}")

    sourcedata = (
        root
        / "task_corpora/entity_roles/sourcedata/v2.0.3/provenance/sourcedata_provenance_map.jsonl"
    )
    if sourcedata.is_file():
        with sourcedata.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    add(str(json.loads(line).get("article_doi") or ""), "sourcedata")
    pilot = root / "raw/jats_pilot/v2026-08-25/provenance.jsonl"
    if pilot.is_file():
        for line in pilot.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                row = json.loads(line)
                add(row.get("pmcid", ""), "jats_pilot_reserved")
                add(row.get("doi", ""), "jats_pilot_reserved")
    measeval = root / "manifests/licenses/measeval_attribution_20260927.json"
    if measeval.is_file():
        for doc in json.loads(measeval.read_text(encoding="utf-8")).get("documents", []):
            add(str(doc.get("doi") or ""), "measeval")
    for path in (repo / "local-data/raw/incoming").rglob("PMC*.xml"):
        add(path.stem.split(".")[0], "local_bootstrap")
    for path in (repo / "local-data/validation").rglob("reference_*.json"):
        for doi in re.findall(r"10\.\d{4,9}/[^\s\"]+", path.read_text(encoding="utf-8")):
            add(doi, "local_validation_case")
    return excluded


def rank_key(seed: str, pmcid: str) -> str:
    return hashlib.sha256(f"{seed}:{pmcid}".encode()).hexdigest()


def journal_of(item: dict[str, Any]) -> str:
    info = item.get("journalInfo") or {}
    return str((info.get("journal") or {}).get("title") or item.get("journalTitle") or "")


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").split("\n") if x.strip()]


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows),
        encoding="utf-8",
    )
    tmp.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--root", type=Path, required=True, help="radice N-Truth-Datasets")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--version", default="v2026-09-27")
    parser.add_argument("--per-stratum", type=int, default=45)
    parser.add_argument("--pool", type=int, default=400, help="candidati per strato")
    parser.add_argument("--journal-share", type=float, default=0.08)
    parser.add_argument("--seed", default="20260927")
    parser.add_argument("--profile", choices=sorted(PROFILES), default="base")
    parser.add_argument("--strata", nargs="*", default=None, help="sottoinsieme del profilo")
    parser.add_argument(
        "--exclude-version",
        action="append",
        default=[],
        help="raccolta silver precedente i cui articoli restano esclusi (ripetibile)",
    )
    parser.add_argument("--dest", type=Path, default=None, help="solo per prove")
    parser.add_argument("--workers", type=int, default=6, help="download in parallelo")
    args = parser.parse_args()
    strata = PROFILES[args.profile]
    chosen_strata = args.strata or list(strata)

    dest = args.dest or args.root / "raw" / "silver_methods" / args.version
    articles = dest / "articles"
    articles.mkdir(parents=True, exist_ok=True)
    provenance_path, rejected_path = dest / "provenance.jsonl", dest / "rejected.jsonl"
    accepted = {row["pmcid"]: row for row in load_jsonl(provenance_path)}
    rejected = {row["pmcid"]: row for row in load_jsonl(rejected_path)}
    excluded = exclusion_set(args.root, args.repo, args.exclude_version)
    total_target = args.per_stratum * len(strata)
    journal_cap = max(1, int(args.journal_share * total_target))
    journals = Counter(row["journal"] for row in accepted.values())
    queries: dict[str, dict[str, Any]] = {}
    executor = ThreadPoolExecutor(max_workers=args.workers)

    def needs_download(item: dict[str, Any]) -> bool:
        pmcid = str(item["pmcid"])
        doi = str(item.get("doi") or "").lower()
        return (
            pmcid not in accepted
            and pmcid not in rejected
            and not (excluded.get(pmcid.lower()) or excluded.get(doi))
            and str(item.get("license") or "").strip().lower() in {"cc by", "cc0"}
        )

    for stratum in chosen_strata:
        query = strata[stratum]
        try:
            pool = stratum_pool(query, args.pool)
        except Exception as exc:
            # Il servizio a volte risponde 5xx per minuti: lo strato si riprende rilanciando.
            print(f"{stratum}: ricerca fallita ({type(exc).__name__}), rilanciare", flush=True)
            queries[stratum] = {"query": query, "error": type(exc).__name__}
            continue
        pool.sort(key=lambda item: rank_key(args.seed, str(item["pmcid"])))
        have = sum(1 for row in accepted.values() if row["stratum"] == stratum)
        queries[stratum] = {"query": query, "pool": len(pool), "accepted_before": have}
        # Download anticipati per i prossimi candidati; l'elaborazione resta in ordine,
        # quindi il risultato e lo stesso della versione sequenziale.
        futures: dict[str, Future[bytes]] = {}

        def prefetch(
            start: int,
            pool: list[dict[str, Any]] = pool,
            futures: dict[str, Future[bytes]] = futures,
        ) -> None:
            submitted = 0
            for candidate in pool[start:]:
                if submitted >= args.workers:
                    break
                if not needs_download(candidate):
                    continue
                key = str(candidate["pmcid"])
                if key not in futures:
                    futures[key] = executor.submit(http_get, f"{BASE}/{key}/fullTextXML")
                submitted += 1

        for index, item in enumerate(pool):
            if have >= args.per_stratum:
                break
            pmcid = str(item["pmcid"])
            if pmcid in accepted or pmcid in rejected:
                continue
            doi = str(item.get("doi") or "").lower()
            journal = journal_of(item)

            def reject(
                stage: str,
                reason: str,
                pmcid: str = pmcid,
                doi: str = doi,
                stratum: str = stratum,
                **extra: Any,
            ) -> None:
                rejected[pmcid] = {
                    "pmcid": pmcid,
                    "doi": doi,
                    "stratum": stratum,
                    "stage": stage,
                    "reason": reason,
                    **extra,
                }

            hit = excluded.get(pmcid.lower()) or excluded.get(doi)
            if hit:
                reject("exclusion", hit)
                continue
            if journals[journal] >= journal_cap:
                continue  # non e un rifiuto: il tetto per rivista resta per gli strati dopo
            api_licence = str(item.get("license") or "").strip().lower()
            if api_licence not in {"cc by", "cc0"}:
                reject("api_licence", api_licence or "missing")
                continue
            prefetch(index)
            try:
                future = futures.pop(pmcid, None)
                xml_bytes = future.result() if future else http_get(f"{BASE}/{pmcid}/fullTextXML")
                root = ET.fromstring(xml_bytes)
            except Exception as exc:
                reject("download", type(exc).__name__)
                continue
            article_type = root.attrib.get("article-type", "")
            if article_type not in ARTICLE_TYPES:
                reject("article_type", article_type or "missing")
                continue
            licence = licence_of(root)
            if not licence["verified"]:
                reject("jats_licence", licence["reason"], evidence=licence.get("evidence", ""))
                continue
            sections = methods_sections(root)
            if not sections:
                reject("methods", "no_methods_section")
                continue
            path = articles / f"{pmcid}.xml"
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(xml_bytes)
            tmp.replace(path)
            accepted[pmcid] = {
                "pmcid": pmcid,
                "pmid": str(item.get("pmid") or ""),
                "doi": doi,
                "title": str(item.get("title") or ""),
                "authors": str(item.get("authorString") or ""),
                "journal": journal,
                "pub_year": str(item.get("pubYear") or ""),
                "article_type": article_type,
                "api_licence": api_licence,
                "licence": licence["licence"],
                "licence_basis": licence["basis"],
                "stratum": stratum,
                "source_url": f"{BASE}/{pmcid}/fullTextXML",
                "stored_path": f"raw/silver_methods/{args.version}/articles/{pmcid}.xml",
                "sha256": hashlib.sha256(xml_bytes).hexdigest(),
                "bytes": len(xml_bytes),
                "retrieved_at_utc": utc_now(),
                "leakage_group": doi or pmcid,
            }
            journals[journal] += 1
            have += 1
            # Provenienza scritta a ogni articolo: un'interruzione non lascia XML orfani.
            write_jsonl(provenance_path, sorted(accepted.values(), key=lambda r: r["pmcid"]))
        for future in futures.values():
            future.cancel()
        queries[stratum]["accepted_after"] = have
        write_jsonl(provenance_path, sorted(accepted.values(), key=lambda r: r["pmcid"]))
        write_jsonl(rejected_path, sorted(rejected.values(), key=lambda r: r["pmcid"]))
        print(f"{stratum}: {have}/{args.per_stratum} (pool {len(pool)})", flush=True)

    manifest = {
        "schema_version": "ntruth.silver-methods-collection.v1",
        "created_at_utc": utc_now(),
        "tool": f"training/silver/harvest_methods.py {APP_VERSION}",
        "policy": (
            "Per-article fail-closed admission: Europe PMC licence field cc by/cc0 AND JATS "
            "<license> node with a Creative Commons BY (any version) or CC0 URL/text and no "
            "NC/ND/SA marker; research article with an identifiable Methods section; not used "
            "by SourceData, MeasEval, the JATS pilot (reserved for the real anchor), the local "
            "bootstrap or local validation cases."
        ),
        "filter": FILTER,
        "profile": args.profile,
        "excluded_versions": args.exclude_version,
        "strata": queries,
        "seed": args.seed,
        "year_buckets": list(YEAR_BUCKETS),
        "selection_rule": (
            "per stratum: equal API pool per year bucket, ranked by sha256(seed:pmcid); journal cap"
        ),
        "journal_cap": journal_cap,
        "accepted": len(accepted),
        "rejected": len(rejected),
        "rejected_by_stage": dict(Counter(r["stage"] for r in rejected.values())),
        "licences": dict(Counter(r["licence"] for r in accepted.values())),
        "journals": dict(Counter(r["journal"] for r in accepted.values()).most_common()),
        "years": dict(sorted(Counter(r["pub_year"] for r in accepted.values()).items())),
        "exclusion_identifiers": len(excluded),
        "status": "RAW_UNANNOTATED; uso governato dalla determinazione silver (D6, da ratificare)",
    }
    (dest / "collection_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: manifest[k] for k in ("accepted", "rejected", "licences")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
