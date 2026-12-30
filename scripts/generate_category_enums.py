"""
Generates category enums for the API from facet counts in the Monarch KG.

By default this queries a running Monarch Solr instance (MONARCH_SOLR_URL,
default http://localhost:8983/solr).

With --from-api it reads the same association and entity facets from the
public Monarch API instead (MONARCH_API_URL, default
https://api-v3.monarchinitiative.org/v3/api), so the enums can be refreshed
without loading the KG into a local Solr. The API cannot facet the sssom
core, so in that mode MappingPredicate keeps its current values.

Either way, values referenced by association_type_mappings.yaml are always
included, even when the KG build being read lacks those edges.
"""

import argparse
import os
import re
from pathlib import Path

import requests

root = Path(__file__).parent.parent
output_file = Path(root) / "backend" / "src" / "monarch_py" / "datamodels" / "category_enums.py"


def toSnakeCase(string):
    return re.sub(r"(?<=[a-z])(?=[A-Z])|[^a-zA-Z]", "_", string).upper()


def solr_facets(solr_url):
    def facet(core, *fields):
        params = [("wt", "json"), ("rows", 0), ("q", "*:*"), ("facet", "true"), ("facet.limit", -1)]
        params += [("facet.field", f) for f in fields]
        response = requests.get(f"{solr_url}/{core}/select", params=params)
        response.raise_for_status()
        # Solr returns facets as a flat [value, count, value, count, ...] list
        return {
            field: [v for v in values if isinstance(v, str)]
            for field, values in response.json()["facet_counts"]["facet_fields"].items()
        }

    association = facet("association", "category", "predicate")
    entity = facet("entity", "category")
    sssom = facet("sssom", "predicate_id")
    return (
        association["category"],
        association["predicate"],
        entity["category"],
        sssom["predicate_id"],
    )


def api_facets(api_url):
    def facet(path, *fields):
        params = [("limit", 0)] + [("facet_fields", f) for f in fields]
        if path == "search":
            params.append(("q", "*:*"))
        response = requests.get(f"{api_url}/{path}", params=params)
        response.raise_for_status()
        return {f["label"]: [v["label"] for v in f["facet_values"]] for f in response.json()["facet_fields"]}

    from monarch_py.datamodels.category_enums import MappingPredicate

    association = facet("association", "category", "predicate")
    entity = facet("search", "category")
    return (
        association["category"],
        association["predicate"],
        entity["category"],
        [p.value for p in MappingPredicate],
    )


def with_mapping_values(values, field_names):
    """Append values referenced by association_type_mappings.yaml that the KG lacks.

    The mappings name the categories and predicates the app is built to show, so
    a regeneration against a KG build that is missing some edges must not drop
    them from the enums (the API would then 422 on them).
    """
    from monarch_py.utils.association_type_utils import AssociationTypeMappings

    referenced = {
        value
        for mapping in AssociationTypeMappings.get_mappings()
        for field in field_names
        for value in getattr(mapping, field) or []
    }
    return list(values) + sorted(referenced - set(values))


def entries(values, prefix):
    return [f"{toSnakeCase(v.replace(prefix, ''))} = '{v}'\n    " for v in values]


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument(
        "--from-api",
        action="store_true",
        help="Read facets from the public Monarch API instead of a local Solr",
    )
    args = parser.parse_args()

    if args.from_api:
        facets = api_facets(os.getenv("MONARCH_API_URL", "https://api-v3.monarchinitiative.org/v3/api"))
    else:
        facets = solr_facets(os.getenv("MONARCH_SOLR_URL", "http://localhost:8983/solr"))
    association_categories, association_predicates, entity_categories, mapping_predicates = facets
    association_categories = with_mapping_values(association_categories, ["category"])
    association_predicates = with_mapping_values(association_predicates, ["predicate"])
    entity_categories = with_mapping_values(entity_categories, ["subject_category", "object_category"])

    output = f'''from enum import Enum


class EntityCategory(Enum):
    """Entity categories"""
    {"".join(entries(entity_categories, "biolink:"))}

class AssociationCategory(Enum):
    """Association categories"""
    {"".join(entries(association_categories, "biolink:"))}

class AssociationPredicate(Enum):
    """Association predicates"""
    {"".join(entries(association_predicates, "biolink:"))}

class MappingPredicate(Enum):
    """Mapping predicates"""
    {"".join(entries(mapping_predicates, "skos:"))}
'''

    with open(output_file, "w") as f:
        f.write(output)


if __name__ == "__main__":
    main()
