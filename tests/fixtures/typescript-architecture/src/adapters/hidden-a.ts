// A runtime cycle a -> b -> c -> a that the analyzer reports only through shorter cycles with type-only edges.
import { b } from './hidden-b.ts';
import type { C } from './hidden-c.ts';
export interface A { tag?: string }
export const a = () => 1;
