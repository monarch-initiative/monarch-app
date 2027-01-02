"""Unit tests for the /pathograph FastAPI route.

Exercises the artifact loader, the disease pass-through, and the gene-page
merge against a crafted local artifact directory (no network).
"""

import json

import pytest
from fastapi.testclient import TestClient

from monarch_py.api import pathograph as route
from monarch_py.api.main import app

# Two disorders that share a gene (hgnc:111) and a phenotype (HP:0001250), and
# each have a free-text mechanism node with the SAME label (must NOT merge).
DISORDER_A = {
    "nodes": [
        {"id": "GeneX", "node_type": "genetic", "meta": {"gene_terms": [{"label": "GeneX", "id": "hgnc:111"}]}},
        {"id": "Mechanism", "node_type": "pathophysiology", "description": "A's mechanism"},
        {"id": "Seizure", "node_type": "phenotype", "meta": {"term_id": "HP:0001250"}},
    ],
    "edges": [
        {"source": "GeneX", "target": "Mechanism", "predicate": "causes"},
        {"source": "Mechanism", "target": "Seizure", "predicate": "causes"},
    ],
    "orphan_targets": [],
}
DISORDER_B = {
    "nodes": [
        {"id": "GeneX", "node_type": "genetic", "meta": {"gene_terms": [{"label": "GeneX", "id": "hgnc:111"}]}},
        {"id": "Mechanism", "node_type": "pathophysiology", "description": "B's mechanism"},
        {"id": "Seizure", "node_type": "phenotype", "meta": {"term_id": "HP:0001250"}},
    ],
    "edges": [
        {"source": "GeneX", "target": "Mechanism", "predicate": "causes"},
        {"source": "Mechanism", "target": "Seizure", "predicate": "causes"},
    ],
    "orphan_targets": [],
}


@pytest.fixture
def artifact_dir(tmp_path, monkeypatch):
    (tmp_path / "MONDO_0000001.json").write_text(json.dumps(DISORDER_A))
    (tmp_path / "MONDO_0000002.json").write_text(json.dumps(DISORDER_B))
    (tmp_path / "index.json").write_text(
        json.dumps(
            {
                "MONDO:0000001": [{"file": "MONDO_0000001.json", "name": "Disease A", "slug": "Disease_A"}],
                "MONDO:0000002": [{"file": "MONDO_0000002.json", "name": "Disease B", "slug": "Disease_B"}],
            }
        )
    )
    (tmp_path / "by_gene.json").write_text(json.dumps({"hgnc:111": ["MONDO:0000001", "MONDO:0000002"]}))
    monkeypatch.setattr(route.settings, "dismech_pathographs_url", str(tmp_path))
    return tmp_path


@pytest.fixture(autouse=True)
def clear_cache():
    route._index_cache.clear()
    yield
    route._index_cache.clear()


@pytest.fixture
def client():
    return TestClient(app)


def test_disease_returns_passthrough_graph(client, artifact_dir):
    r = client.get("/v3/api/pathograph/MONDO:0000001")
    assert r.status_code == 200
    body = r.json()
    assert body["category"] == "disease"
    assert body["node_id"] == "MONDO:0000001"
    assert [s["id"] for s in body["sources"]] == ["MONDO:0000001"]
    # Source deep-links to the disorder's dismech page, built from its slug.
    assert body["sources"][0]["url"].endswith("/pages/disorders/Disease_A.html")
    assert len(body["nodes"]) == 3
    assert len(body["edges"]) == 2
    # Every node is local to its dismech entry and keeps its own label.
    assert {n["id"]: n["label"] for n in body["nodes"]} == {
        "MONDO_0000001::GeneX": "GeneX",
        "MONDO_0000001::Mechanism": "Mechanism",
        "MONDO_0000001::Seizure": "Seizure",
    }


def test_gene_page_shares_only_gene_and_terminal_phenotype(client, artifact_dir):
    r = client.get("/v3/api/pathograph/HGNC:111")
    assert r.status_code == 200
    body = r.json()
    assert body["category"] == "gene"
    assert {s["id"] for s in body["sources"]} == {"MONDO:0000001", "MONDO:0000002"}

    nodes = {n["id"]: n for n in body["nodes"]}
    # The gene and the terminal phenotype are shared; lesions and same-named
    # free-text mechanisms stay with their own disorder.
    assert {i for i, n in nodes.items() if len(n["sources"]) == 2} == {"HGNC:111", "HP:0001250"}
    assert nodes["HGNC:111"]["label"] == "GeneX"
    assert nodes["HGNC:111"]["node_type"] == "gene"
    assert nodes["MONDO_0000001::GeneX"]["label"] == "GeneX (Disease A)"
    assert nodes["MONDO_0000002::GeneX"]["label"] == "GeneX (Disease B)"
    assert {(e["source"], e["target"]) for e in body["edges"]} == {
        ("HGNC:111", "MONDO_0000001::GeneX"),
        ("HGNC:111", "MONDO_0000002::GeneX"),
        ("MONDO_0000001::GeneX", "MONDO_0000001::Mechanism"),
        ("MONDO_0000002::GeneX", "MONDO_0000002::Mechanism"),
        ("MONDO_0000001::Mechanism", "HP:0001250"),
        ("MONDO_0000002::Mechanism", "HP:0001250"),
    }


def test_unknown_ids_return_404(client, artifact_dir):
    assert client.get("/v3/api/pathograph/MONDO:0009999").status_code == 404
    assert client.get("/v3/api/pathograph/HGNC:9999999").status_code == 404
    # Not a disease or gene.
    assert client.get("/v3/api/pathograph/CHEBI:12345").status_code == 404


def test_malformed_curie_returns_400(client, artifact_dir):
    r = client.get("/v3/api/pathograph/FOO:bar-baz")
    assert r.status_code == 400


def test_hgnc_uppercase_resolves(client, artifact_dir):
    # by_gene.json keys are lowercase (hgnc:111); the endpoint accepts HGNC:111.
    assert client.get("/v3/api/pathograph/HGNC:111").status_code == 200


def test_upstream_error_returns_502(client, artifact_dir, monkeypatch):
    async def boom(_client, name):
        raise route.HTTPException(status_code=502, detail="upstream down")

    monkeypatch.setattr(route, "_read_artifact", boom)
    assert client.get("/v3/api/pathograph/MONDO:0000001").status_code == 502


def test_malformed_artifact_json_returns_502(client, artifact_dir):
    # Corrupt the index so json parsing fails — should be a clean 502, not a 500.
    (artifact_dir / "index.json").write_text("{not valid json")
    r = client.get("/v3/api/pathograph/MONDO:0000001")
    assert r.status_code == 502


def test_normalize_curie_uppercases_only_prefix():
    assert route._normalize_curie("hgnc:111") == "HGNC:111"
    assert route._normalize_curie("MONDO:0100471") == "MONDO:0100471"
    # local id containing letters must not be corrupted
    assert route._normalize_curie("ensembl:ENSG001") == "ENSEMBL:ENSG001"
    assert route._normalize_curie("nocolon") == "nocolon"


def test_anchor_id_preserves_non_hp_phenotype_curie():
    # A phenotype carrying a MONDO term_id must anchor on that real curie, not a
    # prefix-forced "HP:0100471".
    node = {"node_type": "phenotype", "meta": {"term_id": "MONDO:0100471"}}
    assert route._anchor_id(node) == "MONDO:0100471"


def test_anchor_id_no_cross_ontology_collision():
    # HP:0001250 and MONDO:0001250 share a local id but must not collide.
    hp = {"node_type": "phenotype", "meta": {"term_id": "HP:0001250"}}
    mondo = {"node_type": "phenotype", "meta": {"term_id": "MONDO:0001250"}}
    assert route._anchor_id(hp) == "HP:0001250"
    assert route._anchor_id(mondo) == "MONDO:0001250"
    assert route._anchor_id(hp) != route._anchor_id(mondo)


def test_non_hp_phenotypes_with_shared_local_id_do_not_merge(client, artifact_dir, monkeypatch):
    # Disorder A has an HP phenotype, B has a MONDO phenotype with the SAME local
    # id; anchor-merged via a shared gene they must remain two separate nodes.
    disorder_a = json.loads(json.dumps(DISORDER_A))
    disorder_b = json.loads(json.dumps(DISORDER_B))
    disorder_b["nodes"][2]["meta"]["term_id"] = "MONDO:0001250"
    (artifact_dir / "MONDO_0000001.json").write_text(json.dumps(disorder_a))
    (artifact_dir / "MONDO_0000002.json").write_text(json.dumps(disorder_b))
    route._index_cache.clear()

    body = client.get("/v3/api/pathograph/HGNC:111").json()
    ids = {n["id"] for n in body["nodes"]}
    assert "HP:0001250" in ids
    assert "MONDO:0001250" in ids  # distinct anchor, not folded into HP:0001250


# --- lesions of one gene in several disorders (#1504) ---
# Trimmed from the dismech entries behind https://beta.monarchinitiative.org/HGNC:7132
# and HGNC:3689; node names are dismech's own.


def _lesion(name, gene_id, symbol, origin=None):
    meta = {"gene_terms": [{"id": gene_id, "label": symbol}], "variant_origin": origin}
    return {"id": name, "node_type": "genetic", "meta": meta}


def _mechanism(name):
    return {"id": name, "node_type": "pathophysiology"}


def _phenotype(name, term_id):
    return {"id": name, "node_type": "phenotype", "meta": {"term_id": term_id}}


def _graph(nodes, edges):
    return {"nodes": nodes, "edges": [{"source": s, "target": t, "predicate": p} for s, p, t in edges]}


KMT2A_ENTRIES = {
    "Acute Lymphoblastic Leukemia": _graph(
        [
            _lesion("KMT2A Rearrangement", "hgnc:7132", "KMT2A", "SOMATIC"),
            _mechanism("B-Lineage Developmental Program Disruption"),
            _phenotype("Recurrent Infections", "HP:0002719"),
        ],
        [
            ("KMT2A Rearrangement", "contributes_to", "B-Lineage Developmental Program Disruption"),
            ("B-Lineage Developmental Program Disruption", "causes", "Recurrent Infections"),
        ],
    ),
    "Wiedemann-Steiner Syndrome": _graph(
        [
            _lesion("KMT2A", "hgnc:7132", "KMT2A", "GERMLINE"),
            _mechanism("KMT2A Haploinsufficiency"),
            _phenotype("Immune Dysfunction and Recurrent Infections", "HP:0002719"),
        ],
        [
            ("KMT2A", "contributes_to", "KMT2A Haploinsufficiency"),
            ("KMT2A Haploinsufficiency", "causes", "Immune Dysfunction and Recurrent Infections"),
        ],
    ),
}

FGFR2_ENTRIES = {
    "FGFR-Altered Cholangiocarcinoma": _graph(
        [
            _lesion("FGFR Resistance Mutations", "hgnc:3689", "FGFR2"),
            _lesion("FGFR2 Fusions", "hgnc:3689", "FGFR2"),
            _mechanism("FGFR2 Fusion and Constitutive Activation"),
        ],
        [
            ("FGFR Resistance Mutations", "contributes_to", "FGFR2 Fusion and Constitutive Activation"),
            ("FGFR2 Fusions", "contributes_to", "FGFR2 Fusion and Constitutive Activation"),
        ],
    ),
    "Apert Syndrome": _graph(
        [
            _lesion("FGFR2 Mutations", "hgnc:3689", "FGFR2"),
            _lesion("p.Ser252Trp", "hgnc:3689", "FGFR2"),
            _lesion("p.Pro253Arg", "hgnc:3689", "FGFR2"),
            _mechanism("FGFR2 linker-region activating mutations"),
        ],
        [
            ("p.Ser252Trp", "variant_of", "FGFR2 Mutations"),
            ("p.Pro253Arg", "variant_of", "FGFR2 Mutations"),
            ("FGFR2 Mutations", "contributes_to", "FGFR2 linker-region activating mutations"),
        ],
    ),
    "FGFR2-Related Acinar Dysplasia": _graph(
        [
            _lesion("FGFR2", "hgnc:3689", "FGFR2", "GERMLINE"),
            _mechanism("FGFR2 Homozygous Partial Loss-of-Function Allele"),
        ],
        [("FGFR2", "contributes_to", "FGFR2 Homozygous Partial Loss-of-Function Allele")],
    ),
}


@pytest.fixture
def serve(tmp_path, monkeypatch, client):
    """Publish entries as an artifact for one gene; return a fetcher giving (nodes by id, edges, body).

    ``mondo_ids`` defaults to one id per entry; repeat an id to have entries share it.
    """

    def _serve(entries, gene, mondo_ids=None):
        mondo_ids = mondo_ids or [f"MONDO:000000{i}" for i in range(1, len(entries) + 1)]
        index = {}
        for i, (mondo, (name, graph)) in enumerate(zip(mondo_ids, entries.items())):
            (tmp_path / f"entry_{i}.json").write_text(json.dumps(graph))
            index.setdefault(mondo, []).append({"file": f"entry_{i}.json", "name": name, "slug": name})
        (tmp_path / "index.json").write_text(json.dumps(index))
        (tmp_path / "by_gene.json").write_text(json.dumps({gene: list(index)}))
        monkeypatch.setattr(route.settings, "dismech_pathographs_url", str(tmp_path))

        def _get(node_id):
            response = client.get(f"/v3/api/pathograph/{node_id}")
            assert response.status_code == 200
            body = response.json()
            return {n["id"]: n for n in body["nodes"]}, body["edges"], body

        return _get

    return _serve


def _downstream(start, edges):
    """Every node reachable from ``start`` along directed edges."""
    reached, frontier = set(), {start}
    while frontier:
        frontier = {e["target"] for e in edges if e["source"] in frontier} - reached
        reached |= frontier
    return reached


@pytest.mark.parametrize(
    "lesion, label, own_mechanism",
    [
        (
            "entry_0::KMT2A Rearrangement",
            "KMT2A Rearrangement (Acute Lymphoblastic Leukemia)",
            "entry_0::B-Lineage Developmental Program Disruption",
        ),
        ("entry_1::KMT2A", "KMT2A (Wiedemann-Steiner Syndrome)", "entry_1::KMT2A Haploinsufficiency"),
    ],
)
def test_kmt2a_lesions_reach_only_their_own_mechanism(serve, lesion, label, own_mechanism):
    nodes, edges, _ = serve(KMT2A_ENTRIES, "hgnc:7132")("HGNC:7132")
    assert nodes[lesion]["label"] == label
    # The shared phenotype is the only thing the two disorders have in common.
    assert _downstream(lesion, edges) == {own_mechanism, "HP:0002719"}


@pytest.mark.parametrize(
    "entries, gene, symbol, linked_lesions",
    [
        (KMT2A_ENTRIES, "hgnc:7132", "KMT2A", {"entry_0::KMT2A Rearrangement", "entry_1::KMT2A"}),
        (
            FGFR2_ENTRIES,
            "hgnc:3689",
            "FGFR2",
            # Apert's point variants hang off "FGFR2 Mutations", so only that is linked.
            {
                "entry_0::FGFR Resistance Mutations",
                "entry_0::FGFR2 Fusions",
                "entry_1::FGFR2 Mutations",
                "entry_2::FGFR2",
            },
        ),
    ],
)
def test_lesions_are_linked_to_one_neutral_gene_node(serve, entries, gene, symbol, linked_lesions):
    nodes, edges, body = serve(entries, gene)(gene.upper())
    gene_node = nodes[gene.upper()]
    assert (gene_node["label"], gene_node["node_type"]) == (symbol, "gene")
    assert gene_node["meta"] is None  # no origin, effect or evidence borrowed from a disorder
    assert gene_node["sources"] == [s["id"] for s in body["sources"]]
    assert {e["target"] for e in edges if e["source"] == gene.upper()} == linked_lesions
    assert not [e for e in edges if e["target"] == gene.upper()]


def test_fgfr2_lesions_do_not_reach_other_disorders(serve):
    nodes, edges, _ = serve(FGFR2_ENTRIES, "hgnc:3689")("HGNC:3689")
    for lesion in (i for i, n in nodes.items() if n["node_type"] == "genetic"):
        assert {i.split("::")[0] for i in _downstream(lesion, edges)} == {lesion.split("::")[0]}


def test_disease_page_keeps_its_own_variants_apart(serve):
    nodes, edges, _ = serve(FGFR2_ENTRIES, "hgnc:3689")("MONDO:0000002")
    assert {n["label"] for n in nodes.values()} == {n["id"] for n in FGFR2_ENTRIES["Apert Syndrome"]["nodes"]}
    assert len(edges) == 3
    assert not [e for e in edges if e["source"] == e["target"]]


@pytest.mark.parametrize(
    "name, has_gene_node",
    [
        ("FGFR-Altered Cholangiocarcinoma", True),  # two separate lesions
        ("Apert Syndrome", False),  # one lesion with two variants attached
        ("FGFR2-Related Acinar Dysplasia", False),  # one lesion
    ],
)
def test_single_disorder_gene_page(serve, name, has_gene_node):
    nodes, _, _ = serve({name: FGFR2_ENTRIES[name]}, "hgnc:3689")("HGNC:3689")
    assert ("HGNC:3689" in nodes) == has_gene_node
    # With one disorder there is nothing to tell apart, so labels are untouched.
    assert {n["label"] for i, n in nodes.items() if i != "HGNC:3689"} == {n["id"] for n in FGFR2_ENTRIES[name]["nodes"]}


@pytest.mark.parametrize("leads_on", [False, True])
def test_phenotype_is_shared_only_when_terminal_everywhere(serve, leads_on):
    """A septal defect that causes something in one disorder must not chain the two together."""
    defect = _phenotype("Ventricular septal defect", "HP:0001629")
    entries = {
        "Congenital Heart Disease": _graph(
            [_mechanism("Septation failure"), defect],
            [("Septation failure", "causes", "Ventricular septal defect")],
        ),
        "Coarctation of the Aorta": _graph(
            [defect, _mechanism("Reduced aortic flow")],
            [("Ventricular septal defect", "leads_to", "Reduced aortic flow")] if leads_on else [],
        ),
    }
    nodes, edges, _ = serve(entries, "hgnc:7881")("HGNC:7881")
    assert ("HP:0001629" in nodes) == (not leads_on)
    assert "entry_1::Reduced aortic flow" not in _downstream("entry_0::Septation failure", edges)


def test_entries_sharing_a_mondo_id_stay_separate(serve):
    """Several dismech entries can map to one Mondo id; each keeps its nodes and its name."""
    shared_id = ["MONDO:0005075"] * 2
    nodes, _, body = serve(KMT2A_ENTRIES, "hgnc:7132", shared_id)("HGNC:7132")
    assert [s["name"] for s in body["sources"]] == list(KMT2A_ENTRIES)
    assert {"entry_0::KMT2A Rearrangement", "entry_1::KMT2A"} <= set(nodes)
    assert nodes["HGNC:7132"]["sources"] == ["MONDO:0005075"]
