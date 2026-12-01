import { layoutGraph, type LayoutInput } from './graphLayout';
self.onmessage = (event: MessageEvent<LayoutInput>) => { self.postMessage(layoutGraph(event.data)); };
