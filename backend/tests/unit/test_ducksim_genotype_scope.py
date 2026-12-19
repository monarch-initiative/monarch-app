"""Search scopes in ducksim: MGI mints mouse genes and mouse genotypes alike, so a group is a CURIE
prefix plus an association category, and annotation IC is chosen by corpus, not by prefix.

Ontology (reflexive subClassOf): A1 < A < R, B1 < B < R.
Mouse genes (gene-to-phenotype):        MGI:G1 -> A1, MGI:G2 -> B1.
Mouse genotypes (genotype-to-phenotype): MGI:T1 -> A1, MGI:T2 -> {A1, B1}.
MMRRC strains (genotype-to-phenotype):   MMRRC:S1 -> A1.
Annotation corpora mgi_mp (genes) and mgi_genotype_mp (genotypes) both annotate MGI entities.
"""

import duckdb
import pytest

from monarch_py.api.additional_models import SemsimSearchGroup
from monarch_py.api.utils.similarity_utils import SEARCH_GROUP_SCOPES
from monarch_py.service.ducksim import (
    GENE_TO_PHENOTYPE,
    GENOTYPE_TO_PHENOTYPE,
    AnnotationICUnavailable,
    Ducksim,
)
from monarch_py.service.ducksim_service import DucksimService

CLOSURE = [("R", "R"), ("A", "A"), ("A", "R"), ("B", "B"), ("B", "R")]
CLOSURE += [("A1", "A1"), ("A1", "A"), ("A1", "R"), ("B1", "B1"), ("B1", "B"), ("B1", "R")]
EDGES = [
    ("MGI:G1", "A1", GENE_TO_PHENOTYPE),
    ("MGI:G2", "B1", GENE_TO_PHENOTYPE),
    ("MGI:T1", "A1", GENOTYPE_TO_PHENOTYPE),
    ("MGI:T2", "A1", GENOTYPE_TO_PHENOTYPE),
    ("MGI:T2", "B1", GENOTYPE_TO_PHENOTYPE),
    ("MMRRC:S1", "A1", GENOTYPE_TO_PHENOTYPE),
]
# Distinct IC per corpus, so a test can tell which corpus scored it.
ANNOTATION_IC = [("mgi_mp", "A1", 1.0), ("mgi_genotype_mp", "A1", 2.0), ("mmrrc_mp", "A1", 3.0)]
CORPORA = [
    ("mgi_mp", [GENE_TO_PHENOTYPE], ["MGI"]),
    ("mgi_genotype_mp", [GENOTYPE_TO_PHENOTYPE], ["MGI"]),
    ("mmrrc_mp", [GENOTYPE_TO_PHENOTYPE], ["MMRRC"]),
]

MOUSE_GENES = SEARCH_GROUP_SCOPES[SemsimSearchGroup.MGI]
MOUSE_GENOTYPES = SEARCH_GROUP_SCOPES[SemsimSearchGroup.MGI_GENOTYPE]
MOUSE_STRAINS = SEARCH_GROUP_SCOPES[SemsimSearchGroup.MMRRC]


@pytest.fixture
def engine(tmp_path):
    path = str(tmp_path / "kg.duckdb")
    con = duckdb.connect(path)
    con.execute("CREATE TABLE closure(subject_id VARCHAR, predicate_id VARCHAR, object_id VARCHAR)")
    con.executemany("INSERT INTO closure VALUES (?, 'rdfs:subClassOf', ?)", CLOSURE)
    con.execute(
        "CREATE TABLE edges(subject VARCHAR, object VARCHAR, category VARCHAR, predicate VARCHAR, negated VARCHAR)"
    )
    con.executemany("INSERT INTO edges VALUES (?, ?, ?, 'biolink:has_phenotype', NULL)", EDGES)
    con.execute("CREATE TABLE nodes(id VARCHAR, name VARCHAR)")
    con.executemany("INSERT INTO nodes VALUES (?, ?)", [(e, e) for e in sorted({e for e, _, _ in EDGES})])
    con.execute(
        """CREATE TABLE information_content AS
        WITH clo AS (SELECT object_id AS o FROM closure), n AS (SELECT count(DISTINCT o) AS nn FROM clo)
        SELECT o AS term, -log2(count(*)::DOUBLE / (SELECT nn FROM n)) AS ic FROM clo GROUP BY o"""
    )
    # koza's closure_size, over every phenotype-bearing entity (koza#245)
    con.execute(
        """CREATE TABLE closure_size AS
        SELECT e.subject AS entity, count(DISTINCT c.object_id) AS size
        FROM edges e JOIN closure c ON c.subject_id = e.object GROUP BY e.subject"""
    )
    con.execute("CREATE TABLE annotation_information_content(corpus VARCHAR, term VARCHAR, ic DOUBLE)")
    con.executemany("INSERT INTO annotation_information_content VALUES (?, ?, ?)", ANNOTATION_IC)
    con.execute(
        "CREATE TABLE pheno_comparison_corpora(corpus VARCHAR, categories VARCHAR[], subject_prefixes VARCHAR[])"
    )
    con.executemany("INSERT INTO pheno_comparison_corpora VALUES (?, ?, ?)", CORPORA)
    con.close()
    return Ducksim.from_duckdb(path)


def _ids(ranked):
    return sorted(e for e, *_ in ranked)


@pytest.mark.parametrize("mode", ["hybrid", "full"])
def test_genes_and_genotypes_with_one_prefix_are_separate_groups(engine, mode):
    assert _ids(engine.search(["A1"], scope=MOUSE_GENES, mode=mode)) == ["MGI:G1", "MGI:G2"]
    assert _ids(engine.search(["A1"], scope=MOUSE_GENOTYPES, mode=mode)) == ["MGI:T1", "MGI:T2"]
    assert _ids(engine.search(["A1"], scope=MOUSE_STRAINS, mode=mode)) == ["MMRRC:S1"]


def test_a_bare_prefix_still_means_every_entity_with_it(engine):
    assert _ids(engine.full_search(["A1"], prefix="MGI")) == ["MGI:G1", "MGI:G2", "MGI:T1", "MGI:T2"]


def test_a_scoped_result_lists_only_the_scopes_phenotypes(engine):
    (entity, _, comparison), *_ = engine.search(["B1"], scope=MOUSE_GENOTYPES, mode="full")
    assert entity == "MGI:T2"
    assert comparison["subject_termset"] == ["A1", "B1"]


def test_annotation_ic_comes_from_the_scopes_corpus(engine):
    def score(scope):
        ranked = engine.full_search(["A1"], scope=scope, information_content="annotation")
        return dict(ranked)

    assert score(MOUSE_GENES)["MGI:G1"] == pytest.approx(1.0)
    assert score(MOUSE_GENOTYPES)["MGI:T1"] == pytest.approx(2.0)
    assert score(MOUSE_STRAINS)["MMRRC:S1"] == pytest.approx(3.0)


def test_a_prefix_two_corpora_share_names_no_corpus(engine):
    """Picking whichever corpus sorts first would score mouse genes with genotype IC unnoticed."""
    assert "MGI" not in engine.annotation_ic_views
    assert engine.annotation_ic_views["MMRRC"] == "_ic_annotation_mmrrc_mp"
    with pytest.raises(AnnotationICUnavailable, match="several annotation corpora"):
        engine.ic_view("annotation", "MGI")
    assert engine.ic_view("annotation", "MGI", corpus="mgi_mp") == "_ic_annotation_mgi_mp"


def test_an_unknown_corpus_is_unavailable(engine):
    with pytest.raises(AnnotationICUnavailable, match="zfin_genotype_zp"):
        engine.ic_view("annotation", corpus="zfin_genotype_zp")


def test_compare_with_a_named_corpus(engine):
    result = engine.termset_pairwise_similarity(["A1"], ["A1"], information_content="annotation", corpus="mmrrc_mp")
    assert result["average_score"] == pytest.approx(3.0)


def test_service_search_passes_the_scope(engine):
    results = DucksimService(engine).search(["A1"], prefix="MGI", scope=MOUSE_GENOTYPES, search_mode="full")
    assert sorted(r.subject.id for r in results) == ["MGI:T1", "MGI:T2"]
