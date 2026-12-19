import oaklib.datamodels.ontology_metadata as omd
from oaklib import OntologyResource
from oaklib.constants import OAKLIB_MODULE
from oaklib.implementations.sqldb.sql_implementation import SqlImplementation

from fastapi import HTTPException

from monarch_py.api.additional_models import SemsimSearchGroup
from monarch_py.service.ducksim import (
    DISEASE_TO_PHENOTYPE,
    GENE_TO_PHENOTYPE,
    GENOTYPE_TO_PHENOTYPE,
    EntityScope,
)

IS_A = omd.slots.subClassOf.curie
HP_DB_URL = "https://semanticsql.berkeleybop.io/hp.db.gz"


def compare_termsets(
    subjects=[""],
    objects=[""],
    predicates=[IS_A, "BFO:0000050"],
    offset: int = 0,
    limit: int = 20,
):
    hp_db = OAKLIB_MODULE.ensure_gunzip(
        url=HP_DB_URL,
        autoclean=False,
        download_kwargs={"backend": "requests", "headers": {"User-Agent": "monarch-app"}},
    )
    oi = SqlImplementation(OntologyResource(slug=hp_db))
    results = oi.termset_pairwise_similarity(subjects, objects, predicates)
    return results


# The gene and disease groups keep the association pool search used before genotypes joined it
# (gene and disease edges) and narrow it by prefix, so they rank exactly the entities they did.
# That pool includes the few HGNC subjects of disease-to-phenotype edges (#1490).
_GENE_DISEASE_POOL = (GENE_TO_PHENOTYPE, DISEASE_TO_PHENOTYPE)
_GENOTYPE_POOL = (GENOTYPE_TO_PHENOTYPE,)

# What each search group ranks: CURIE prefixes, association categories, and the annotation corpus
# (a `pheno_comparison_corpora` key monarch-ingest bakes) annotation IC scores it with.
SEARCH_GROUP_SCOPES = {
    SemsimSearchGroup.HGNC: EntityScope(("HGNC",), _GENE_DISEASE_POOL, "hgnc_hp"),
    SemsimSearchGroup.MGI: EntityScope(("MGI",), _GENE_DISEASE_POOL, "mgi_mp"),
    SemsimSearchGroup.RGD: EntityScope(("RGD",), _GENE_DISEASE_POOL, "rgd_mp"),
    SemsimSearchGroup.ZFIN: EntityScope(("ZFIN",), _GENE_DISEASE_POOL, "zfin_zp"),
    SemsimSearchGroup.WB: EntityScope(("WB",), _GENE_DISEASE_POOL, "wb_wbphenotype"),
    SemsimSearchGroup.MONDO: EntityScope(("MONDO",), _GENE_DISEASE_POOL, "mondo_hp"),
    SemsimSearchGroup.MGI_GENOTYPE: EntityScope(("MGI",), _GENOTYPE_POOL, "mgi_genotype_mp"),
    SemsimSearchGroup.MMRRC: EntityScope(("MMRRC",), _GENOTYPE_POOL, "mmrrc_mp"),
    SemsimSearchGroup.ZFIN_GENOTYPE: EntityScope(("ZFIN",), _GENOTYPE_POOL, "zfin_genotype_zp"),
    SemsimSearchGroup.RGD_GENOTYPE: EntityScope(("RGD",), _GENOTYPE_POOL, "rgd_genotype_mp"),
}

# Groups the semsimian server can search: it takes a bare CURIE prefix, the group's name. The
# others need ducksim's category filter, so a request for one is served by ducksim.
SEMSIMIAN_GROUPS = frozenset(
    {
        SemsimSearchGroup.HGNC,
        SemsimSearchGroup.MGI,
        SemsimSearchGroup.RGD,
        SemsimSearchGroup.ZFIN,
        SemsimSearchGroup.WB,
        SemsimSearchGroup.MONDO,
    }
)


def resolve_search_group(group) -> SemsimSearchGroup:
    """The group a request names, by enum member, name ("MGI") or value ("Mouse Genes")."""
    if isinstance(group, SemsimSearchGroup):
        return group
    if group in SemsimSearchGroup.__members__:
        return SemsimSearchGroup[group]
    try:
        return SemsimSearchGroup(group)
    except ValueError:
        raise HTTPException(status_code=404, detail=f"Unknown search group: {group}")


def search_group_scope(group) -> EntityScope:
    """The entities, association categories and annotation corpus a search group selects."""
    return SEARCH_GROUP_SCOPES[resolve_search_group(group)]
