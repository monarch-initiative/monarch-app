import { beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import type { Pathograph } from "@/api/pathograph";
import DismechFeedback from "@/pages/node/DismechFeedback.vue";
import type { DismechFeedbackRecord } from "@/util/dismech-feedback";
import { feedbackIssue } from "@/util/dismech-feedback";
import { mount } from "./setup";

// never the real help desk
const postFeedback = vi.fn<string[], Promise<string>>(
  async () => "https://issue",
);
vi.mock("@/api/feedback", () => ({
  postFeedback: (title: string, body: string) => postFeedback(title, body),
}));

const pathograph: Pathograph = {
  node_id: "MONDO:0010200",
  category: "disease",
  sources: [
    {
      id: "MONDO:0010200",
      name: "Wilson Disease",
      url: "https://dismech.monarchinitiative.org/pages/disorders/Wilson_Disease.html",
    },
  ],
  nodes: [
    {
      id: "w::defect",
      label: "ATP7B Defect",
      node_type: "mechanism",
      is_orphan: false,
      sources: ["MONDO:0010200"],
    },
    {
      id: "w::copper",
      label: "Hepatic Copper",
      node_type: "biochemical",
      is_orphan: false,
      description: "Copper builds up in the liver.",
      meta: {
        evidence: [{ reference: "PMID:1", snippet: "copper in the liver" }],
      },
      sources: ["MONDO:0010200"],
    },
    {
      id: "HP:0001394",
      label: "Cirrhosis",
      node_type: "phenotype",
      is_orphan: false,
      sources: ["MONDO:0010200"],
    },
  ],
  edges: [
    { source: "w::defect", target: "w::copper", sources: [] },
    { source: "w::copper", target: "HP:0001394", sources: [] },
  ],
};

const getPathograph = vi.fn<string[], Promise<Pathograph>>(
  async () => pathograph,
);
vi.mock("@/api/pathograph", () => ({
  getPathograph: (id: string) => getPathograph(id),
}));
vi.mock("@/api/dismech", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/api/dismech")>()),
  getDismechStatus: async () => ({ release: "v0.1.47" }),
}));

const record = (
  over: Partial<DismechFeedbackRecord> = {},
): DismechFeedbackRecord => ({
  kind: "pathograph",
  claim: "Wilson disease pathograph",
  disorder: "Wilson Disease",
  disorder_file: "Wilson_Disease",
  release: "v0.1.47",
  fields: [],
  evidence: [],
  chain: [
    { source: "ATP7B Defect", target: "Hepatic Copper" },
    { source: "Hepatic Copper", target: "Cirrhosis" },
  ],
  ...over,
});

const copper = {
  id: "w::copper",
  label: "Hepatic Copper",
  type: "biochemical",
  description: "Copper builds up in the liver.",
  evidence: [{ reference: "PMID:1", snippet: "copper in the liver" }],
  chain: [{ source: "ATP7B Defect", target: "Hepatic Copper" }],
};

const contact = { name: "", email: "", github: "" };

// jsdom has no canvas; the pathograph then estimates label widths
HTMLCanvasElement.prototype.getContext = () => null;

beforeEach(() => postFeedback.mockClear());

describe("feedbackIssue", () => {
  it("reports on the whole graph when no node is picked", () => {
    const { title, body } = feedbackIssue(
      record(),
      ["Missing a step"],
      "",
      contact,
      {},
    );
    expect(title).toBe(
      "Dismech feedback - Pathograph - Wilson disease pathograph - Missing a step",
    );
    expect(body).not.toContain("About node");
    expect(body).toContain("### Mechanism chain");
    expect(body).toContain('n1["Hepatic Copper"] --> n2["Cirrhosis"]');
  });

  it("narrows the issue to a picked node", () => {
    const { title, body } = feedbackIssue(
      record(),
      ["Wrong term on a node"],
      "",
      contact,
      {},
      copper,
    );
    expect(title).toContain("Wilson disease pathograph: Hepatic Copper");
    expect(body).toContain("**About node**: Hepatic Copper (biochemical)");
    expect(body).toContain(
      "| Node description | Copper builds up in the liver. |",
    );
    expect(body).toContain(
      'PMID:1](https://pubmed.ncbi.nlm.nih.gov/1): "copper in the liver"',
    );
    // only the node's own links
    expect(body).toContain("### The node's links");
    expect(body).not.toContain("Cirrhosis");
  });

  it("names several disorders without a dismech link", () => {
    const { body } = feedbackIssue(
      record({ disorder: "Wilson Disease, Menkes Disease", disorder_file: "" }),
      [],
      "x",
      contact,
      {},
    );
    expect(body).toContain("| Disorder | Wilson Disease, Menkes Disease |");
  });
});

describe("DismechFeedback", () => {
  it("offers no node picker for a single record", async () => {
    const wrapper = mount(DismechFeedback, { props: { record: record() } });
    await wrapper.find("button").trigger("click");
    expect(wrapper.find("select").exists()).toBe(false);
  });

  it("sends the picked node with the report", async () => {
    const wrapper = mount(DismechFeedback, {
      props: { record: record({ nodes: [copper] }) },
    });
    await wrapper.find("button").trigger("click");
    const select = wrapper.find("select");
    expect(select.findAll("option").map((o) => o.text())).toEqual([
      "The whole graph",
      "Hepatic Copper",
    ]);
    await select.setValue("w::copper");
    expect(wrapper.text()).toContain("Copper builds up in the liver.");
    expect(wrapper.find(".preview summary").text()).toContain(
      "the node you picked",
    );

    await wrapper.find("form textarea").setValue("should be serum copper");
    await wrapper.find("form").trigger("submit");
    await flushPromises();
    const [title, body] = postFeedback.mock.calls[0]!;
    expect(title).toContain("Hepatic Copper");
    expect(body).toContain("**About node**: Hepatic Copper");
    // the picker starts over after a submit
    expect((select.element as HTMLSelectElement).value).toBe("");
  });
});

describe("SectionPathograph", () => {
  it("offers a report on the whole graph, any node pickable", async () => {
    const { default: SectionPathograph } =
      await import("@/pages/node/SectionPathograph.vue");
    const wrapper = mount(SectionPathograph, {
      props: {
        node: {
          id: "MONDO:0010200",
          name: "Wilson disease",
          category: "biolink:Disease",
        },
      },
    });
    await flushPromises();
    const report = wrapper
      .findAll("button")
      .find((b) => b.text().includes("Report a problem"))!;
    await report.trigger("click");
    const options = wrapper.findAll("select option").map((o) => o.text());
    expect(options).toEqual([
      "The whole graph",
      "ATP7B Defect",
      "Cirrhosis",
      "Hepatic Copper",
    ]);
    expect(wrapper.find(".preview pre").text()).toContain(
      "[Wilson Disease](https://dismech.monarchinitiative.org/pages/disorders/Wilson_Disease.html)",
    );
    await wrapper.find("select").setValue("w::copper");
    const body = wrapper.find(".preview pre").text();
    expect(body).toContain('n0["ATP7B Defect"] --> n1["Hepatic Copper"]');
    expect(body).toContain('n1["Hepatic Copper"] --> n2["Cirrhosis"]');
    expect(body).toContain("| Dismech release | v0.1.47 |");
  });
});
