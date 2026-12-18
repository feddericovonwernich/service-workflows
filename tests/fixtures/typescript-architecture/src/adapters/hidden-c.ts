// A runtime cycle a -> b -> c -> a that the analyzer reports only through shorter cycles with type-only edges.
import { a } from './hidden-a.ts';
import type { B } from './hidden-b.ts';
export interface C { tag?: string }
export const c = () => 1;
