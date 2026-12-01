type Graph = { nodes: { id: string }[]; edges: { source: string; target: string }[] };
export const BRANCH_COUNT = 8;
export const branchKey = (source: string, target: string) => JSON.stringify([source, target]);
export const branchStroke = (index: number) => `var(--branch-${index % BRANCH_COUNT})`;

// Use the complete graph so filtering, selection and local navigation never
// change a route's color. At merges/back edges the incoming route keeps its ink.
export function branchColors({ nodes, edges }: Graph): Map<string, number> {
  const ids = nodes.map(node => node.id).sort();
  const outgoing = new Map(ids.map(id => [id, new Set<string>()]));
  const incoming = new Set<string>();
  for (const { source, target } of edges) {
    if (!outgoing.has(source) || !outgoing.has(target)) continue;
    outgoing.get(source)!.add(target); incoming.add(target);
  }
  const routes = new Map<string, number>(), result = new Map<string, number>();
  const roots = [...(outgoing.has('start') ? ['start'] : []), ...ids.filter(id => !incoming.has(id)), ...ids];
  let group = 0;
  for (const root of roots) {
    if (routes.has(root)) continue;
    routes.set(root, group++ % BRANCH_COUNT);
    const queue = [root];
    for (let index = 0; index < queue.length; index++) {
      const source = queue[index], route = routes.get(source)!;
      const targets = [...outgoing.get(source)!].sort();
      targets.forEach((target, branch) => {
        const color = targets.length > 1 ? (route + branch + 1) % BRANCH_COUNT : route;
        result.set(branchKey(source, target), color);
        if (!routes.has(target)) { routes.set(target, color); queue.push(target); }
      });
    }
  }
  return result;
}
