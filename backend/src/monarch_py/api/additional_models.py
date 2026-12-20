from enum import Enum
from typing import List, Optional

from fastapi import Query, Request
from pydantic import BaseModel, Field

from monarch_py.datamodels.category_enums import EntityCategory


class PaginationParams(BaseModel):
    request: Request
    limit: int = Query(default=20, ge=0, le=500)
    offset: int = Query(default=0, ge=0)

    class Config:
        arbitrary_types_allowed = True


class OutputFormat(str, Enum):
    json = "json"
    tsv = "tsv"


# Every filterable axis of `/search`. Facet counts are the only practical way to discover
# what these accept — `subsets` in particular runs to many values, including raw PURLs — so
# `facets=true` returns all of them rather than making the caller name fields they would
# have to already know about. The expensive case is `q=*:*`, where the caller is asking for
# it on purpose.
ALL_SEARCH_FACET_FIELDS = ["category", "in_taxon", "in_taxon_label", "namespace", "subsets"]

# Solr caps facet values at 100 by default. These five fields are low cardinality, so
# returning all of them is what makes the switch a real answer to "what can I filter on"
# rather than a truncated sample.
ALL_FACET_VALUES = -1

# What `/search` facets when `facets` is not passed: the two the web UI renders. Keeps the
# response shape unchanged for existing callers.
DEFAULT_SEARCH_FACET_FIELDS = ["category", "in_taxon_label"]


class SearchMatchType(str, Enum):
    """How strict `/search` should be about what counts as a hit.

    `relevance` is the search contract: maximise recall and always return the best
    available hit. `exact` is the grounding contract: return an entity only when the
    query names it, and an empty result set otherwise.
    """

    relevance = "relevance"
    exact = "exact"

    def __str__(self):
        return self.value


class SemsimMetric(str, Enum):
    ANCESTOR_INFORMATION_CONTENT = "ancestor_information_content"
    # COSINE_SIMILARITY = "cosine_similarity"  # Not implemented
    JACCARD_SIMILARITY = "jaccard_similarity"
    PHENODIGM_SCORE = "phenodigm_score"

    def __str__(self):
        return self.value


class SemsimSearchGroup(Enum):
    """The entities a similarity search ranks. Requests may name a group by value ("Mouse Genes")
    or by name ("MGI"). What each group selects (CURIE prefix, association category and annotation
    corpus) is in `monarch_py.api.utils.similarity_utils.SEARCH_GROUP_SCOPES`."""

    HGNC = "Human Genes"
    MGI = "Mouse Genes"
    RGD = "Rat Genes"
    ZFIN = "Zebrafish Genes"
    WB = "C. Elegans Genes"
    MONDO = "Human Diseases"
    # Genotype groups. Their names aren't CURIE prefixes: MGI, ZFIN and RGD mint genes and genotypes
    # alike, so only ducksim, which filters on association category too, can serve them.
    MGI_GENOTYPE = "Mouse Genotypes"
    MMRRC = "Mouse Strains (MMRRC)"
    ZFIN_GENOTYPE = "Zebrafish Genotypes"
    RGD_GENOTYPE = "Rat Genotypes"


class SemsimDirectionality(str, Enum):
    BIDIRECTIONAL = "bidirectional"
    SUBJECT_TO_OBJECT = "subject_to_object"
    OBJECT_TO_SUBJECT = "object_to_subject"


class SemsimSearchMode(str, Enum):
    """How a search picks the entities it scores.

    `hybrid` ranks the group by a cheap set Jaccard first and scores only the top of that list.
    The Jaccard penalises entities with many annotations, so a richly annotated entity can be
    dropped before it is scored. `full` scores every entity in the group. Only ducksim
    supports `full`.
    """

    HYBRID = "hybrid"
    FULL = "full"

    def __str__(self):
        return self.value


class SemsimInformationContent(str, Enum):
    """Where a term's information content comes from.

    `ontology` counts the term's descendants in the ontology, so every leaf term gets the same
    maximum IC however many entities carry it. `annotation` counts the entities annotated to the
    term or a descendant within one corpus, such as human diseases or mouse genes, which makes a
    rarely annotated term worth more: inverse document frequency. Only ducksim supports
    `annotation`, and only for corpora the KG has an annotation-IC table for.
    """

    ONTOLOGY = "ontology"
    ANNOTATION = "annotation"

    def __str__(self):
        return self.value


class SemsimTieBreak(str, Enum):
    """How a search orders entities with equal scores.

    `none` orders them by id. `frequency` orders them by how frequent the matched phenotypes are
    in each entity, using OMIM patient counts and HPO frequency categories where the annotation
    records one and `default_frequency` where it doesn't. Only ducksim supports `frequency`.
    """

    NONE = "none"
    FREQUENCY = "frequency"

    def __str__(self):
        return self.value


DEFAULT_FREQUENCY = 0.5
TIE_BREAK_TITLE = "Order equal scores by id (none) or by matched phenotype frequency (frequency)"
DEFAULT_FREQUENCY_TITLE = "Frequency assumed where an annotation records none (frequency tie-break only)"

INFORMATION_CONTENT_TITLE = (
    "Information content from ontology structure (ontology) or annotation frequency (annotation)"
)
COMPARE_GROUP_TITLE = "Annotation corpus for information_content=annotation (e.g. Human Diseases)"
COMPARE_DIRECTIONALITY_TITLE = "Which best matches average_score averages: subject_to_object, object_to_subject or both"


class SemsimCompareRequest(BaseModel):
    subjects: List[str] = Field(..., title="List of subjects for comparison")
    objects: List[str] = Field(..., title="List of objects for comparison")
    metric: SemsimMetric = Field(SemsimMetric.ANCESTOR_INFORMATION_CONTENT, title="Similarity metric to use")
    information_content: SemsimInformationContent = Field(
        SemsimInformationContent.ONTOLOGY, title=INFORMATION_CONTENT_TITLE
    )
    group: Optional[SemsimSearchGroup] = Field(None, title=COMPARE_GROUP_TITLE)
    directionality: SemsimDirectionality = Field(SemsimDirectionality.BIDIRECTIONAL, title=COMPARE_DIRECTIONALITY_TITLE)


class SemsimMultiCompareObject(BaseModel):
    id: Optional[str] = Field(None, title="ID of the object set")
    label: str = Field(..., title="Label of the object set")
    phenotypes: List[str] = Field(..., title="List of object for comparison")


class SemsimMultiCompareRequest(BaseModel):
    subjects: List[str] = Field(..., title="List of subjects for comparison")
    object_sets: List[SemsimMultiCompareObject] = Field(..., title="List of object sets for comparison")
    metric: SemsimMetric = Field(SemsimMetric.ANCESTOR_INFORMATION_CONTENT, title="Similarity metric to use")
    information_content: SemsimInformationContent = Field(
        SemsimInformationContent.ONTOLOGY, title=INFORMATION_CONTENT_TITLE
    )
    group: Optional[SemsimSearchGroup] = Field(None, title=COMPARE_GROUP_TITLE)
    directionality: SemsimDirectionality = Field(SemsimDirectionality.BIDIRECTIONAL, title=COMPARE_DIRECTIONALITY_TITLE)


class SemsimSearchRequest(BaseModel):
    termset: List[str] = Field(..., title="Termset to search")
    group: SemsimSearchGroup = Field(..., title="Group of entities to search within (e.g. Human Genes)")
    metric: SemsimMetric = Field(SemsimMetric.ANCESTOR_INFORMATION_CONTENT, title="Similarity metric to use")
    directionality: SemsimDirectionality = Field(
        SemsimDirectionality.BIDIRECTIONAL, title="Directionality of the search"
    )
    search_mode: SemsimSearchMode = Field(
        SemsimSearchMode.HYBRID, title="Score a Jaccard-prefiltered candidate set (hybrid) or every entity (full)"
    )
    information_content: SemsimInformationContent = Field(
        SemsimInformationContent.ONTOLOGY, title=INFORMATION_CONTENT_TITLE
    )
    tie_break: SemsimTieBreak = Field(SemsimTieBreak.NONE, title=TIE_BREAK_TITLE)
    default_frequency: float = Field(DEFAULT_FREQUENCY, title=DEFAULT_FREQUENCY_TITLE, ge=0.01, le=1.0)
    limit: Optional[int] = Field(10, title="Limit the number of results", ge=1, le=50)


class TextAnnotationRequest(BaseModel):
    content: str = Field(..., title="The text content to annotate")
    prefix: Optional[List[str]] = Field(
        default=None,
        title="Restrict grounding results to entities using one of these CURIE prefixes (e.g. MONDO, HP)",
    )
    category: Optional[List[EntityCategory]] = Field(
        default=None,
        title="Restrict grounding results to entities of one of these biolink categories (e.g. biolink:Disease)",
    )
    include_phenotypes: bool = Field(
        default=False,
        title="Include each grounding match's phenotype annotations and their closures "
        "(large: these are most of the response when present)",
    )
    include_descendants: bool = Field(
        default=False,
        title="Include each grounding match's ontology descendants "
        "(large: these are most of the response when present)",
    )


class PathographNode(BaseModel):
    id: str = Field(..., title="Stable merged node id (anchor curie, or <mondo>::<name> when disorder-local)")
    label: str = Field(..., title="Human-readable node label")
    node_type: str = Field(..., title="dismech node type (pathophysiology, phenotype, genetic, …)")
    color: Optional[str] = Field(None, title="dismech node fill color")
    is_orphan: bool = Field(False, title="Whether this node is an unmatched edge target")
    description: Optional[str] = Field(None, title="Node description")
    meta: Optional[dict] = Field(None, title="dismech node metadata (term_id, gene_terms, …)")
    sources: List[str] = Field(..., title="Mondo ids of the disorders contributing this node")


class PathographEdge(BaseModel):
    source: str = Field(..., title="Source node id")
    target: str = Field(..., title="Target node id")
    predicate: Optional[str] = Field(None, title="Causal predicate")
    description: Optional[str] = Field(None, title="Edge description")
    sources: List[str] = Field(..., title="Mondo ids of the disorders contributing this edge")


class PathographSource(BaseModel):
    id: str = Field(..., title="Mondo id of a contributing disorder")
    name: str = Field(..., title="Disorder name")
    url: Optional[str] = Field(None, title="Direct link to this disorder's dismech page")


class Pathograph(BaseModel):
    node_id: str = Field(..., title="The queried node id (disease Mondo or gene HGNC)")
    category: str = Field(..., title="'disease' or 'gene'")
    nodes: List[PathographNode] = Field(default_factory=list)
    edges: List[PathographEdge] = Field(default_factory=list)
    sources: List[PathographSource] = Field(default_factory=list, title="Disorders merged into this pathograph")
