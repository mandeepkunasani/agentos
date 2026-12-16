import { fromFlow, toFlow, NODE_META } from "../components/Flow";

const graph = {
  nodes: [
    { id: "start", type: "start", position: { x: 0, y: 0 }, data: { label: "Start" } },
    { id: "a", type: "agent", position: { x: 200, y: 0 }, data: { label: "Writer", agent_id: 7, instruction: "Write about {topic}" } },
    { id: "c", type: "condition", position: { x: 400, y: 0 }, data: { label: "OK?", default: "retry", rules: [] } },
    { id: "end", type: "end", position: { x: 600, y: 0 }, data: { label: "End" } },
  ],
  edges: [{ id: "e1", source: "start", target: "a" }, { id: "e2", source: "a", target: "c" }, { id: "e3", source: "c", target: "end", label: "ok" }, { id: "e4", source: "c", target: "a", label: "retry" }],
};

describe("workflow graph <-> React Flow", () => {
  it("round-trips without losing node config or edge labels", () => {
    const f = toFlow(graph, { 7: { name: "Writer agent" } }, { a: "running" }, { a: 2 });
    expect(f.nodes.find((n: any) => n.id === "a").data.sub).toBe("Writer agent");
    expect(f.nodes.find((n: any) => n.id === "a").data.status).toBe("running");
    const back = fromFlow(f.nodes, f.edges);
    expect(back.nodes.find((n) => n.id === "a")).toEqual(graph.nodes[1]);
    expect(back.edges.find((e) => e.id === "e4")?.label).toBe("retry");
    expect((back.nodes[0].data as any).status).toBeUndefined();
  });
  it("has metadata for every node type", () => {
    for (const t of ["start", "agent", "condition", "supervisor", "approval", "end"]) expect(NODE_META[t]).toBeTruthy();
  });
});
