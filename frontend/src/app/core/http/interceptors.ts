import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { Router } from '@angular/router';
import { MessageService } from 'primeng/api';
import { catchError, from, switchMap, throwError } from 'rxjs';
import { Reauth } from '../auth/reauth.service';
import { Session } from '../auth/session.service';
import { I18n } from '../i18n/i18n.service';
import { NO_REAUTH, problemMessage, problemOf, problemSlug, SILENT_ERRORS } from '../problem';

/** Endpoints whose 401 is an expected answer, not an expired session. */
const AUTH_PROBES = ['/api/v1/meta/me', '/api/v1/auth/', '/api/v1/setup/'];

/**
 * Central API error handling:
 * - 401 → forget the session and go to `/login?next=<current url>`
 * - 403 `reauth-required` → open the re-auth dialog, then retry the request once
 * - other problems → error toast with the problem title and details (unless `SILENT_ERRORS`)
 */
export const problemInterceptor: HttpInterceptorFn = (req, next) => {
  const router = inject(Router);
  const session = inject(Session);
  const reauth = inject(Reauth);
  const toast = inject(MessageService);
  const i18n = inject(I18n);

  return next(req).pipe(
    catchError((err: unknown) => {
      if (!(err instanceof HttpErrorResponse)) return throwError(() => err);
      const problem = problemOf(err);
      const slug = problemSlug(problem);

      if (err.status === 401 && !AUTH_PROBES.some((p) => req.url.startsWith(p))) {
        session.clear();
        const current = router.url;
        if (!current.startsWith('/login')) {
          toast.add({ severity: 'warn', summary: i18n.t('errors.sessionExpired'), life: 5000 });
          void router.navigate(['/login'], { queryParams: { next: current } });
        }
        return throwError(() => err);
      }

      if (err.status === 403 && slug === 'reauth-required' && !req.context.get(NO_REAUTH)) {
        const hint = {
          authSource: typeof problem?.['auth_source'] === 'string' ? (problem['auth_source'] as string) : null,
          reauthUrl: typeof problem?.['reauth_url'] === 'string' ? (problem['reauth_url'] as string) : null,
        };
        // Token callers (no reauth URL) can never re-authenticate: report the error instead.
        if (hint.authSource !== null && hint.reauthUrl === null) {
          if (!req.context.get(SILENT_ERRORS)) {
            toast.add({ severity: 'error', summary: problem?.title || i18n.t('errors.generic'), detail: problemMessage(problem), life: 8000 });
          }
          return throwError(() => err);
        }
        return from(reauth.request(hint)).pipe(
          switchMap((ok) => (ok ? next(req) : throwError(() => err))),
        );
      }

      if (!req.context.get(SILENT_ERRORS)) {
        const summary =
          err.status === 0 ? i18n.t('errors.network') : problem?.title || i18n.t('errors.generic');
        let detail = problemMessage(problem);
        if (slug === 'forbidden' && problem?.missing?.length) {
          detail = i18n.t('errors.missingPermissions', { perms: problem.missing.join(', ') });
        }
        toast.add({ severity: 'error', summary, detail, life: 8000 });
      }
      return throwError(() => err);
    }),
  );
};
