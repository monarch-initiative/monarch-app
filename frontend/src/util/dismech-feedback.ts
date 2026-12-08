import { truncate } from "lodash";
import type {
  DismechEvidence,
  MechanismEdge,
  MechanismNode,
} from "@/api/dismech";
import { dismechDisorderUrl } from "@/util/dismech";
import { collapse } from "@/util/string";

export type DismechFeedbackKind =
  | "phenotype"
  | "gene"
  | "treatment"
  | "mechanism"
  | "pathograph";

/** one node of a graph a report can be about */
export type DismechFeedbackNode = {
  id: string;
  label: string;
  type?: string;
  description?: string;
  evidence: DismechEvidence[];
  /** the node's links in and out, as labeled edges */
  chain: { source: string; target: string }[];
};

/** a dismech record as shown on the page, for a feedback issue */
export type DismechFeedbackRecord = {
  kind: DismechFeedbackKind;
  /** the record's claim in a few words, e.g. Wilson disease: Jaundice */
  claim: string;
  disorder: string;
  /** empty when the record spans several disorders */
  disorder_file: string;
  release: string;
  /** what the record says, e.g. ["Frequency", "Very frequent"] */
  fields: [string, string][];
  evidence: DismechEvidence[];
  /** the mechanism chain shown with the record, as labeled edges */
  chain: { source: string; target: string }[];
  /** whether dismech marks the phenotype diagnostic */
  diagnostic?: boolean;
  /** graph nodes the reporter can single out, for a whole graph */
  nodes?: DismechFeedbackNode[];
};

/**
 * one-click problems per record kind. a first draft, not a settled error
 * taxonomy: free text is always allowed, and the issue keeps the label
 * verbatim, so these can change without breaking anything downstream.
 */
export const FEEDBACK_REASONS: Record<DismechFeedbackKind, string[]> = {
  phenotype: [
    "Not a feature of this disease",
    "Frequency is wrong",
    "Shouldn't be diagnostic",
    "Wrong phenotype term",
    "Mechanism chain is wrong",
    "Evidence doesn't support it",
  ],
  gene: [
    "Gene isn't associated with this disease",
    "Wrong relationship (causal vs correlated)",
    "Wrong validity classification",
    "Mechanism is wrong",
    "Evidence doesn't support it",
  ],
  treatment: [
    "Not used for this disease",
    "Wrong mechanism target",
    "Wrong phenotypes treated",
    "Matched to the wrong drug",
    "Evidence doesn't support it",
  ],
  mechanism: [
    "Term doesn't apply to this mechanism",
    "Mechanism is wrong",
    "Leads to the wrong phenotypes",
    "Evidence doesn't support it",
  ],
  pathograph: [
    "Mechanism is wrong",
    "Causal link is wrong",
    "Missing a step",
    "Wrong phenotype",
    "Wrong term on a node",
    "Evidence doesn't support it",
  ],
};

/** the one-click problems that apply to a record */
export const reasonsFor = (record: DismechFeedbackRecord) =>
  FEEDBACK_REASONS[record.kind].filter(
    (r) => record.diagnostic || r !== "Shouldn't be diagnostic",
  );

export const KIND_LABELS: Record<DismechFeedbackKind, string> = {
  phenotype: "Phenotype",
  gene: "Gene",
  treatment: "Treatment",
  mechanism: "Disease mechanism",
  pathograph: "Pathograph",
};

/** largest chain sent in an issue; bigger ones link to the pathograph instead */
const MAX_CHAIN = 40;

/** a mechanism chain's edges, labeled with node names */
export const labeledChain = (
  edges: MechanismEdge[],
  nodes: Record<string, MechanismNode>,
) =>
  edges.map((e) => ({
    source: nodes[e.source]?.name ?? e.source,
    target: nodes[e.target]?.name ?? e.target,
  }));

/** a mermaid flowchart, which GitHub renders in the issue */
const mermaid = (chain: DismechFeedbackRecord["chain"]) => {
  const ids = new Map<string, string>();
  const node = (label: string) => {
    if (!ids.has(label)) ids.set(label, `n${ids.size}`);
    return `${ids.get(label)}["${label.replace(/"/g, "#quot;")}"]`;
  };
  return [
    "```mermaid",
    "flowchart TD",
    ...chain.map((e) => `  ${node(e.source)} --> ${node(e.target)}`),
    "```",
  ];
};

const evidenceLine = (e: DismechEvidence) => {
  const ref = e.reference.startsWith("PMID:")
    ? `[${e.reference}](https://pubmed.ncbi.nlm.nih.gov/${e.reference.slice(5)})`
    : e.reference;
  const supports = e.supports ? ` (${e.supports.toLowerCase()})` : "";
  return `- ${ref}${supports}${e.snippet ? `: "${collapse(e.snippet)}"` : ""}`;
};

/** helpdesk issue title and markdown body for feedback on a record */
export const feedbackIssue = (
  record: DismechFeedbackRecord,
  reasons: string[],
  comment: string,
  contact: { name: string; email: string; github: string },
  details: Record<string, string>,
  /** the graph node the report is about, if the reporter picked one */
  node?: DismechFeedbackNode,
) => {
  const claim = node ? `${record.claim}: ${node.label}` : record.claim;
  const title = [
    "Dismech feedback",
    KIND_LABELS[record.kind],
    truncate(claim, { length: 60 }),
    truncate(reasons.join(", ") || collapse(comment), { length: 60 }),
  ].join(" - ");

  /** a picked node narrows the evidence and chain to it */
  const evidence = node ? node.evidence : record.evidence;
  const fullChain = node ? node.chain : record.chain;
  const chain = fullChain.slice(0, MAX_CHAIN);
  const disorder = record.disorder_file
    ? `[${record.disorder}](${dismechDisorderUrl(record.disorder_file)})`
    : record.disorder;
  const body = [
    `**Dismech ${KIND_LABELS[record.kind].toLowerCase()} record**: ${record.claim}`,
    "",
    ...(node
      ? [
          `**About node**: ${node.label}${node.type ? ` (${node.type})` : ""}`,
          "",
        ]
      : []),
    `**Problem**: ${reasons.join("; ") || "(none selected)"}`,
    "",
    comment || "_No comment_",
    "",
    "### Record",
    "",
    "| | |",
    "|-|-|",
    `| Disorder | ${disorder} |`,
    ...record.fields.map(([k, v]) => `| ${k} | ${v.replace(/\|/g, "\\|")} |`),
    ...(node
      ? [
          `| Node | ${node.label.replace(/\|/g, "\\|")} |`,
          ...(node.type ? [`| Node type | ${node.type} |`] : []),
          ...(node.description
            ? [
                `| Node description | ${collapse(node.description).replace(/\|/g, "\\|")} |`,
              ]
            : []),
        ]
      : []),
    `| Dismech release | ${record.release} |`,
    "",
    "### Evidence",
    "",
    ...(evidence.length ? evidence.map(evidenceLine) : ["_None cited_"]),
    "",
    ...(chain.length
      ? [
          node ? "### The node's links" : "### Mechanism chain",
          "",
          ...mermaid(chain),
          ...(fullChain.length > MAX_CHAIN
            ? [`_${fullChain.length - MAX_CHAIN} more edges not shown_`]
            : []),
          "",
        ]
      : []),
    ...(contact.name || contact.email || contact.github
      ? [
          "### Reporter",
          "",
          `Name: ${contact.name}`,
          `Email: ${contact.email}`,
          `GitHub: ${contact.github}`,
          "",
        ]
      : []),
    "### Details",
    "",
    ...Object.entries(details).map(([key, value]) => `${key}: ${value}`),
  ].join("\n");

  return { title, body };
};
