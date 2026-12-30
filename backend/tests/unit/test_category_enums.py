"""The category enums are generated from KG facets (scripts/generate_category_enums.py).

A regeneration against a KG build that happens to lack some edges silently drops
values from the enums, and the API then rejects them with a 422. The association
type mappings name the categories and predicates the app is built to display, so
they must always be valid enum values.
"""

import pytest

from monarch_py.datamodels.category_enums import AssociationCategory, AssociationPredicate, EntityCategory
from monarch_py.utils.association_type_utils import AssociationTypeMappings


def _mapping_values(field):
    return sorted(
        {value for mapping in AssociationTypeMappings.get_mappings() for value in getattr(mapping, field) or []}
    )


@pytest.mark.parametrize(
    "field, enum",
    [
        ("category", AssociationCategory),
        ("predicate", AssociationPredicate),
        ("subject_category", EntityCategory),
        ("object_category", EntityCategory),
    ],
)
def test_association_type_mapping_values_are_in_enums(field, enum):
    enum_values = {member.value for member in enum}
    missing = [value for value in _mapping_values(field) if value not in enum_values]
    assert not missing, f"{field} values in association_type_mappings.yaml missing from {enum.__name__}: {missing}"


def test_drug_to_disease_category_is_present():
    assert (
        AssociationCategory("biolink:ChemicalOrDrugOrTreatmentToDiseaseOrPhenotypicFeatureAssociation")
        is AssociationCategory.CHEMICAL_OR_DRUG_OR_TREATMENT_TO_DISEASE_OR_PHENOTYPIC_FEATURE_ASSOCIATION
    )
