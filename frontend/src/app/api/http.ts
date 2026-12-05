import { HttpClient, HttpContext, HttpHeaders, HttpParams } from '@angular/common/http';
import { inject, Injectable } from '@angular/core';
import { firstValueFrom } from 'rxjs';
import { SILENT_ERRORS } from '../core/problem';

export const API = '/api/v1';

export type QueryValue = string | number | boolean | null | undefined | string[];

export function toParams(query: Record<string, QueryValue> = {}): HttpParams {
  let params = new HttpParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === null || value === undefined || value === '') continue;
    if (Array.isArray(value)) {
      if (value.length) params = params.set(key, value.join(','));
      continue;
    }
    params = params.set(key, String(value));
  }
  return params;
}

export interface CallOptions {
  /** Do not show the global error toast; the caller renders the problem itself. */
  silent?: boolean;
  headers?: Record<string, string>;
}

function ctx(opts?: CallOptions): HttpContext {
  return new HttpContext().set(SILENT_ERRORS, !!opts?.silent);
}

export function ifMatch(version: number): Record<string, string> {
  return { 'If-Match': `"${version}"` };
}

/** Promise-based JSON transport shared by the resource APIs. */
@Injectable({ providedIn: 'root' })
export class ApiHttp {
  private readonly http = inject(HttpClient);

  get<T>(path: string, query?: Record<string, QueryValue>, opts?: CallOptions): Promise<T> {
    return firstValueFrom(
      this.http.get<T>(API + path, {
        params: toParams(query),
        context: ctx(opts),
        headers: new HttpHeaders(opts?.headers ?? {}),
      }),
    );
  }

  post<T>(path: string, body: unknown, opts?: CallOptions & { query?: Record<string, QueryValue> }): Promise<T> {
    return firstValueFrom(
      this.http.post<T>(API + path, body ?? {}, {
        params: toParams(opts?.query),
        context: ctx(opts),
        headers: new HttpHeaders(opts?.headers ?? {}),
      }),
    );
  }

  put<T>(path: string, body: unknown, opts?: CallOptions): Promise<T> {
    return firstValueFrom(
      this.http.put<T>(API + path, body, { context: ctx(opts), headers: new HttpHeaders(opts?.headers ?? {}) }),
    );
  }

  /** PUT that also reports the HTTP status (for endpoints answering 200 or 202 with different bodies). */
  async putWithStatus<T>(path: string, body: unknown, opts?: CallOptions): Promise<{ status: number; body: T }> {
    const res = await firstValueFrom(
      this.http.put<T>(API + path, body, {
        context: ctx(opts),
        headers: new HttpHeaders(opts?.headers ?? {}),
        observe: 'response',
      }),
    );
    return { status: res.status, body: res.body as T };
  }

  patch<T>(path: string, body: unknown, opts?: CallOptions): Promise<T> {
    return firstValueFrom(
      this.http.patch<T>(API + path, body, { context: ctx(opts), headers: new HttpHeaders(opts?.headers ?? {}) }),
    );
  }

  delete(path: string, query?: Record<string, QueryValue>, opts?: CallOptions): Promise<unknown> {
    return firstValueFrom(
      this.http.delete(API + path, { params: toParams(query), context: ctx(opts) }),
    );
  }

  upload<T>(path: string, form: FormData, opts?: CallOptions): Promise<T> {
    return firstValueFrom(this.http.post<T>(API + path, form, { context: ctx(opts) }));
  }

  /** Absolute URL (with query) for downloads rendered as plain links. */
  url(path: string, query?: Record<string, QueryValue>): string {
    const qs = toParams(query).toString();
    return API + path + (qs ? `?${qs}` : '');
  }
}
