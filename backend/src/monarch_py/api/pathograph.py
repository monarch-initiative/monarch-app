"""API endpoint serving dismech pathographs for disease and gene pages.

Proxies the dismech pathograph artifact (``index.json``, ``by_gene.json`` and
per-disorder ``MONDO_<id>.json`` files) so the frontend fetches same-origin —
no CORS — and so the gene-page merge happens once, server-side, instead
of N cross-origin fetches in the browser.

The artifact base is ``settings.dismech_pathographs_url`` (a published URL in
prod, a local directory while developing against an un-pushed dismech export).
"""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, NamedTuple

import httpx
from fastapi import APIRouter, HTTPException, Path as PathParam

from monarch_py.api.additional_models import (
    Pathograph,
    PathographEdge,
    PathographNode,
    PathographSource,
)
from monarch_py.api.config import settings

router = APIRouter(tags=["pathograph"], responses={404: {"description": "Not Found"}})

# CURIE shape — node ids feed artifact lookups, so keep them strict.
_CURIE_PATTERN = re.compile(r"^[A-Za-z]+:[A-Za-z0-9]+$")

# index.json / by_gene.json are hit on every request; cache them briefly.
_INDEX_TTL_SECONDS = 300
_index_cache: dict[str, tuple[float, dict]] = {}
_index_lock = threading.Lock()


async def _read_artifact(client: httpx.AsyncClient, name: str) -> str | None:
    """Read one artifact file by name from the configured base (URL or dir).

    URL mode fetches over the shared async client (non-blocking); local-dir mode
    reads from disk. ``name`` can come from the artifact's own index.json
    (entry["file"]), so local reads are confined to the base directory.
    """
    base = settings.dismech_pathographs_url
    if base.startswith(("http://", "https://")):
        try:
            resp = await client.get(f"{base.rstrip('/')}/{name}")
        except httpx.HTTPError as e:
            raise HTTPException(status_code=502, detail=f"Failed to fetch {name}: {e}") from e
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.text
    base_dir = Path(base).resolve()
    path = (base_dir / name).resolve()
    if not path.is_relative_to(base_dir):
        raise HTTPException(status_code=400, detail="Invalid artifact path")
    return path.read_text() if path.exists() else None


def _parse_json(text: str, name: str) -> Any:
    """Parse an artifact body, surfacing a corrupt file as a 502 (not a 500)."""
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=502, detail=f"Pathograph artifact {name} is not valid JSON: {e}") from e


async def _load_index(client: httpx.AsyncClient, name: str) -> dict:
    """Load and cache a top-level index artifact (index.json or by_gene.json)."""
    with _index_lock:
        cached = _index_cache.get(name)
        if cached and (time.time() - cached[0]) < _INDEX_TTL_SECONDS:
            return cached[1]
    text = await _read_artifact(client, name)
    if text is None:
        raise HTTPException(status_code=502, detail=f"Pathograph artifact {name} is unavailable")
    data = _parse_json(text, name)
    with _index_lock:
        _index_cache[name] = (time.time(), data)
    return data


def _normalize_curie(curie: str) -> str:
    """Return a CURIE with an uppercased *prefix*, local id untouched.

    e.g. ``hgnc:1956`` -> ``HGNC:1956``; ``MONDO:0100471`` -> ``MONDO:0100471``.
    Only the prefix is uppercased, so a local id containing letters (e.g.
    ``ensembl:ENSG00000...``) is not corrupted. A string without a ``:`` is
    returned unchanged.
    """
    prefix, sep, local = curie.partition(":")
    if not sep:
        return curie
    return f"{prefix.upper()}:{local}"


def _anchor_id(node: dict[str, Any]) -> str | None:
    """Ontology term id on which a phenotype node can merge across disorders.

    Any ontology counts (HP, MONDO, CHEBI, ...), and the anchor is the node's
    *real* CURIE, never a prefix-forced one, so ids that share a local part
    (HP:0001250 vs MONDO:0001250) do not collide. Genetic nodes have no anchor:
    each describes one disorder's lesion, not the gene itself (#1504).

    >>> _anchor_id({"node_type": "phenotype", "meta": {"term_id": "HP:0001250"}})
    'HP:0001250'
    >>> _anchor_id({"node_type": "genetic", "meta": {"gene_terms": [{"id": "hgnc:7132"}]}})
    """
    term_id = (node.get("meta") or {}).get("term_id")
    if node.get("node_type") == "phenotype" and term_id and ":" in str(term_id):
        return _normalize_curie(str(term_id))
    return None


def _gene_symbols(node: dict[str, Any]) -> dict[str, str]:
    """Map each gene CURIE on a genetic node to its symbol.

    >>> _gene_symbols({"node_type": "genetic", "meta": {"gene_terms": [{"id": "hgnc:7132", "label": "KMT2A"}]}})
    {'HGNC:7132': 'KMT2A'}
    """
    if node.get("node_type") != "genetic":
        return {}
    gene_terms = (node.get("meta") or {}).get("gene_terms") or []
    return {_normalize_curie(gt["id"]): gt.get("label") or gt["id"] for gt in gene_terms if gt.get("id")}


def _disorder_url(slug: str | None) -> str | None:
    """Deep link to a disorder's dismech page, from the slug carried in index.json."""
    if not slug:
        return None
    return f"{settings.dismech_site_url.rstrip('/')}/pages/disorders/{slug}.html"


class _DisorderGraph(NamedTuple):
    """One dismech entry's graph. ``scope`` is unique per entry; ``mondo`` is not."""

    mondo: str
    name: str
    slug: str | None
    scope: str
    graph: dict[str, Any]


def _local_id(scope: str, node: dict[str, Any]) -> str:
    """Id of a node that belongs to a single dismech entry."""
    return f"{scope}::{node['id']}"


def _merge(graphs: list[_DisorderGraph]) -> tuple[list[PathographNode], list[PathographEdge]]:
    """Combine per-disorder graphs, sharing only terminal phenotypes.

    A phenotype collapses to one node (carrying every contributing Mondo id in
    ``sources``) only if no disorder draws an edge out of it. Sharing a node
    that leads somewhere would chain one disorder's causes to another's effects.
    Every other node is namespaced by its dismech entry. A single graph is a
    faithful pass-through.
    """
    anchors = {(g.scope, node["id"]): _anchor_id(node) for g in graphs for node in g.graph.get("nodes", [])}
    non_terminal = {anchors.get((g.scope, edge["source"])) for g in graphs for edge in g.graph.get("edges", [])}

    nodes: dict[str, PathographNode] = {}
    edges: dict[tuple[str, str, str | None], PathographEdge] = {}

    for mondo, _name, _slug, scope, graph in graphs:
        local_to_gid: dict[str, str] = {}
        for node in graph.get("nodes", []):
            anchor = anchors[(scope, node["id"])]
            mergeable = len(graphs) > 1 and anchor is not None and anchor not in non_terminal
            gid = anchor if mergeable else _local_id(scope, node)
            local_to_gid[node["id"]] = gid
            existing = nodes.get(gid)
            if existing is None:
                nodes[gid] = PathographNode(
                    id=gid,
                    label=node["id"],
                    node_type=node.get("node_type", "unknown"),
                    color=node.get("color"),
                    is_orphan=node.get("is_orphan", False),
                    description=node.get("description"),
                    meta=node.get("meta"),
                    sources=[mondo],
                )
            else:
                if mondo not in existing.sources:
                    existing.sources.append(mondo)
                existing.description = existing.description or node.get("description")
                existing.meta = existing.meta or node.get("meta")

        for edge in graph.get("edges", []):
            source = local_to_gid.get(edge["source"])
            target = local_to_gid.get(edge["target"])
            if source is None or target is None:
                continue
            key = (source, target, edge.get("predicate"))
            existing_edge = edges.get(key)
            if existing_edge is None:
                edges[key] = PathographEdge(
                    source=source,
                    target=target,
                    predicate=edge.get("predicate"),
                    description=edge.get("description"),
                    sources=[mondo],
                )
            elif mondo not in existing_edge.sources:
                existing_edge.sources.append(mondo)

    return list(nodes.values()), list(edges.values())


def _add_gene_node(
    gene_id: str,
    graphs: list[_DisorderGraph],
    nodes: list[PathographNode],
    edges: list[PathographEdge],
) -> tuple[list[PathographNode], list[PathographEdge]]:
    """Link each disorder's lesions of a gene to one neutral node for the gene.

    The gene node makes no claim about origin or effect, so a germline
    loss-of-function lesion and a somatic fusion can share it. Variants already
    attached to another lesion of the gene (``variant_of``) are reached through
    that lesion. A lone lesion needs no gene node. When several disorders are
    shown, each linked lesion's label names its disorder, because dismech often
    labels a lesion with just the gene symbol.
    """
    by_id = {node.id: node for node in nodes}
    links: list[PathographEdge] = []
    for g in graphs:
        lesions = {node["id"]: node for node in g.graph.get("nodes", []) if gene_id in _gene_symbols(node)}
        attached = {
            edge["source"]
            for edge in g.graph.get("edges", [])
            if edge.get("predicate") == "variant_of" and edge["target"] in lesions and edge["source"] != edge["target"]
        }
        for name, lesion in lesions.items():
            if name in attached:
                continue
            lesion_id = _local_id(g.scope, lesion)
            if len(graphs) > 1:
                by_id[lesion_id].label = f"{name} ({g.name})"
            links.append(
                PathographEdge(source=gene_id, target=lesion_id, predicate="has_genetic_factor", sources=[g.mondo])
            )
            symbol, color = _gene_symbols(lesion)[gene_id], lesion.get("color")
    if len(links) < 2:
        return nodes, edges

    gene_node = PathographNode(
        id=gene_id,
        label=symbol,
        node_type="gene",
        color=color,
        sources=list(dict.fromkeys(link.sources[0] for link in links)),
    )
    return [gene_node, *nodes], [*links, *edges]


async def _collect_graphs(client: httpx.AsyncClient, mondo_ids: list[str], index: dict) -> list[_DisorderGraph]:
    """Load every disorder graph for the given Mondo ids (with name + dismech slug).

    Disorder files are fetched concurrently — a gene linked to many disorders
    would otherwise stack one blocking fetch per disorder.
    """
    entries = [(mondo, entry) for mondo in mondo_ids for entry in index.get(mondo, [])]
    texts = await asyncio.gather(*(_read_artifact(client, entry["file"]) for _mondo, entry in entries))
    collected: list[_DisorderGraph] = []
    for (mondo, entry), text in zip(entries, texts):
        if text is None:
            continue
        collected.append(
            _DisorderGraph(
                mondo=mondo,
                name=entry.get("name", mondo),
                slug=entry.get("slug"),
                scope=Path(entry["file"]).stem,
                graph=_parse_json(text, entry["file"]),
            )
        )
    return collected


@router.get("/{node_id}")
async def _get_pathograph(
    node_id: str = PathParam(
        title="Disease (MONDO) or gene (HGNC) id to fetch a pathograph for",
        examples=["MONDO:0018923", "HGNC:870"],
    ),
) -> Pathograph:
    """Return a dismech pathograph for a disease or gene node.

    Disease (``MONDO:…``) returns that disorder's pathograph. Gene (``HGNC:…``)
    returns every disorder pathograph the gene participates in, combined into one
    graph: each disorder keeps its own lesions and mechanisms, linked through one
    neutral gene node and shared terminal phenotypes. 404 when no pathograph exists for the node.
    """
    if not _CURIE_PATTERN.match(node_id):
        raise HTTPException(status_code=400, detail="Invalid node id; expected a CURIE like MONDO:0018923")

    upper = node_id.upper()
    async with httpx.AsyncClient(timeout=15) as client:
        index = await _load_index(client, "index.json")

        if upper.startswith("MONDO:"):
            if upper not in index:
                raise HTTPException(status_code=404, detail=f"No pathograph for {upper}")
            mondo_ids = [upper]
            category = "disease"
        elif upper.startswith("HGNC:"):
            by_gene = await _load_index(client, "by_gene.json")
            mondo_ids = by_gene.get(node_id.lower())
            if not mondo_ids:
                raise HTTPException(status_code=404, detail=f"No pathographs reference {upper}")
            category = "gene"
        else:
            raise HTTPException(
                status_code=404, detail=f"Pathographs are only available for diseases and genes, not {upper}"
            )

        graphs = await _collect_graphs(client, mondo_ids, index)
    if not graphs:
        raise HTTPException(status_code=404, detail=f"No pathograph data found for {upper}")

    nodes, edges = _merge(graphs)
    if category == "gene":
        nodes, edges = _add_gene_node(upper, graphs, nodes, edges)

    return Pathograph(
        node_id=upper,
        category=category,
        nodes=nodes,
        edges=edges,
        sources=[PathographSource(id=g.mondo, name=g.name, url=_disorder_url(g.slug)) for g in graphs],
    )
