// A runtime cycle a -> b -> c -> a that the analyzer reports only through shorter cycles with type-only edges.
import { c } from './hidden-c.ts';
import type { A } from './hidden-a.ts';
export interface B { tag?: string }
export const b = () => 1;
