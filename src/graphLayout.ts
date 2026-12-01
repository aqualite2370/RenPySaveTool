export type LayoutInput = { nodes: { id: string }[]; edges: { source: string; target: string }[]; root?: string };
export const TREE_X = 320, TREE_Y = 150;

// A start-rooted spanning forest gives every branch an independent lane.
// Cycles and shared successors remain real directed edges, never duplicate cards.
export function layoutGraph({ nodes, edges, root = 'start' }: LayoutInput): Record<string, { x: number; y: number }> {
  const ids = nodes.map(node => node.id);
  const outgoing = new Map(ids.map(id => [id, [] as string[]]));
  const indegree = new Map(ids.map(id => [id, 0]));
  for (const edge of edges) {
    if (!outgoing.has(edge.source) || !outgoing.has(edge.target) || edge.source === edge.target) continue;
    const list = outgoing.get(edge.source)!;
    if (!list.includes(edge.target)) { list.push(edge.target); indegree.set(edge.target, indegree.get(edge.target)! + 1); }
  }
  const children = new Map(ids.map(id => [id, [] as string[]]));
  const depth = new Map<string, number>(), roots: string[] = [], traversal: string[] = [];
  const candidates = [...(outgoing.has(root) ? [root] : []), ...ids.filter(id => !indegree.get(id)), ...ids];
  for (const candidate of candidates) {
    if (depth.has(candidate)) continue;
    roots.push(candidate); depth.set(candidate, 0);
    const queue = [candidate];
    for (let index = 0; index < queue.length; index++) {
      const id = queue[index]; traversal.push(id);
      for (const next of outgoing.get(id)!) {
        if (depth.has(next)) continue;
        children.get(id)!.push(next); depth.set(next, depth.get(id)! + 1); queue.push(next);
      }
    }
  }
  // Pack subtree contours at shared depths. Long chains do not reserve an
  // entire vertical lane after they have ended. Iterative for deep scripts.
  const shapes = new Map<string, { min: number[]; max: number[]; offsets: number[] }>();
  for (const id of [...traversal].reverse()) {
    const min = [0], max = [0], offsets: number[] = [];
    for (const next of children.get(id)!) {
      const shape = shapes.get(next)!;
      let shift = 0;
      if (offsets.length) {
        for (let d = 0; d < shape.min.length; d++) {
          if (max[d + 1] !== undefined) shift = Math.max(shift, max[d + 1] - shape.min[d] + TREE_Y);
        }
      }
      offsets.push(shift);
      for (let d = 0; d < shape.min.length; d++) {
        min[d + 1] = Math.min(min[d + 1] ?? Infinity, shape.min[d] + shift);
        max[d + 1] = Math.max(max[d + 1] ?? -Infinity, shape.max[d] + shift);
      }
    }
    const center = offsets.length ? (offsets[0] + offsets[offsets.length - 1]) / 2 : 0;
    shapes.set(id, { min: min.map((value, index) => index ? value - center : 0), max: max.map((value, index) => index ? value - center : 0), offsets: offsets.map(value => value - center) });
  }
  const positions: Record<string, { x: number; y: number }> = Object.create(null);
  const firstShape = shapes.get(roots[0]);
  const mainWidth = (firstShape?.min.length || 1) * TREE_X;
  const mainHeight = firstShape ? Math.max(...firstShape.max) - Math.min(...firstShape.min) + TREE_Y : 0;
  const columnHeight = Math.max(mainHeight, Math.min(22000, Math.max(6000, Math.sqrt(nodes.length) * 380)));
  let columnX = mainWidth + TREE_X, columnY = 0, columnWidth = 0;
  for (const [index, treeRoot] of roots.entries()) {
    const shape = shapes.get(treeRoot)!;
    const top = Math.min(...shape.min), height = Math.max(...shape.max) - top + TREE_Y;
    if (index && columnY && columnY + height > columnHeight) {
      columnX += columnWidth + TREE_X; columnY = 0; columnWidth = 0;
    }
    const baseX = index ? columnX : 0, baseY = (index ? columnY : 0) - top;
    const stack: [string, number][] = [[treeRoot, baseY]];
    while (stack.length) {
      const [id, y] = stack.pop()!;
      positions[id] = { x: baseX + depth.get(id)! * TREE_X, y };
      children.get(id)!.forEach((next, childIndex) => stack.push([next, y + shapes.get(id)!.offsets[childIndex]]));
    }
    if (index) {
      columnY += height + TREE_Y;
      columnWidth = Math.max(columnWidth, shape.min.length * TREE_X);
    }
  }
  return positions;
}
