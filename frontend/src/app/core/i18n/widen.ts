/**
 * Shape of a dictionary with literal strings widened, so a translation must provide exactly the
 * keys of the English source (compile-time completeness check) with arbitrary text.
 */
export type Widen<T> = T extends string
  ? string
  : T extends number
    ? number
    : T extends readonly string[]
      ? string[]
      : { [K in keyof T]: Widen<T[K]> };
