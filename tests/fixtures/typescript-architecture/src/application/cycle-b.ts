import type { A } from './cycle-a.ts';
export interface B { a?: A }
export const b = 1;
