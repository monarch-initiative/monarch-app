### make a singleton class that uses prefixmap and curies to expand curies

from prefixmaps import load_converter

__all__ = [
    "converter",
]

# Use the Monarch-specific clone of the "merged" prefixmap context. Aligns
# with kg-phenio's normalize step
# (https://github.com/linkml/prefixmaps/blob/main/src/prefixmaps/data/merged.monarch.csv)
converter = load_converter("merged.monarch")
# GARD's old /diseases/<id>/index URLs don't accept zero-padded IDs, which is
# how Mondo records them. Use the gard_id query form, which expects them.
converter.add_prefix("GARD", "https://rarediseases.info.nih.gov/?gard_id=")
converter.add_prefix("NORD", "https://rarediseases.org/?p=")
converter.add_prefix("Orphanet", "https://www.orpha.net/en/disease/detail/", merge=True)
# icd.codes is dead/returning 403s, override to use icd10data.com search
# (add_prefix merge only adds as synonym, so patch prefix_map directly)
converter.prefix_map["ICD10CM"] = "https://www.icd10data.com/search?s="
# bioregistry's canonical NANDO expansion uses a slash (.../NANDO/2200622),
# which doesn't resolve; identifiers.org expects a colon (.../NANDO:2200622).
# The colon form is only a prefix_alias upstream, so patch prefix_map directly.
converter.prefix_map["NANDO"] = "http://identifiers.org/NANDO:"
# TEMPORARY: prefixmaps expands MMRRC to identifiers.org/mmrrc/, which only accepts
# digits, so MMRRC IDs with a distribution-centre suffix (e.g. MMRRC:042996-MU) 404.
# The MMRRC catalog resolves both forms. Remove once the upstream fix is released:
# https://github.com/linkml/prefixmaps/pull/89
converter.prefix_map["MMRRC"] = "https://www.mmrrc.org/catalog/sds.php?mmrrc_id="
converter.add_prefix(
    "phenopacket.store",
    "https://github.com/monarch-initiative/phenopacket-store/blob/main/notebooks/",
)
