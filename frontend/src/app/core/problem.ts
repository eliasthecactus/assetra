import { HttpContextToken, HttpErrorResponse } from '@angular/common/http';

/** RFC 9457 problem details as returned by the backend. */
export interface ProblemError {
  field: string | null;
  message: string;
  row?: number;
  index?: number;
}

export interface Problem {
  type: string;
  title: string;
  status: number;
  detail?: string | null;
  instance?: string | null;
  errors?: ProblemError[];
  missing?: string[];
  [extra: string]: unknown;
}

/** Requests flagged with this token handle their own errors (no global toast). */
export const SILENT_ERRORS = new HttpContextToken<boolean>(() => false);
/** Requests flagged with this token are not retried after re-authentication. */
export const NO_REAUTH = new HttpContextToken<boolean>(() => false);

export function problemOf(err: unknown): Problem | null {
  if (!(err instanceof HttpErrorResponse)) return null;
  const body = err.error as unknown;
  if (body && typeof body === 'object' && 'status' in body && 'title' in body) {
    return body as Problem;
  }
  return {
    type: 'about:blank',
    title: err.statusText || 'Error',
    status: err.status,
    detail: err.status === 0 ? 'network' : err.message,
  };
}

/** Problem `type` slug (last path segment of the type URI). */
export function problemSlug(p: Problem | null): string {
  if (!p) return '';
  const t = p.type ?? '';
  return t.substring(t.lastIndexOf('/') + 1);
}

export function isProblem(err: unknown, slug: string): boolean {
  return problemSlug(problemOf(err)) === slug;
}

/** Field-keyed messages of a validation problem (`field` null → key ''). */
export function fieldErrors(p: Problem | null): Record<string, string> {
  const out: Record<string, string> = {};
  for (const e of p?.errors ?? []) {
    const key = e.field ?? '';
    out[key] = out[key] ? `${out[key]}; ${e.message}` : e.message;
  }
  return out;
}

export function problemMessage(p: Problem | null): string {
  if (!p) return '';
  const parts = [p.detail && p.detail !== p.title ? p.detail : null];
  for (const e of p.errors ?? []) {
    const where = [e.row != null ? `row ${e.row}` : null, e.index != null ? `#${e.index}` : null, e.field]
      .filter(Boolean)
      .join(' ');
    parts.push(where ? `${where}: ${e.message}` : e.message);
  }
  return parts.filter(Boolean).slice(0, 6).join('\n');
}
