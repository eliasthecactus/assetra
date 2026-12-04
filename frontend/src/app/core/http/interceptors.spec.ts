import { HttpClient, HttpContext, provideHttpClient, withInterceptors, withXsrfConfiguration } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { firstValueFrom } from 'rxjs';
import { oidcReauthTarget, Reauth } from '../auth/reauth.service';
import { Session } from '../auth/session.service';
import { I18n } from '../i18n/i18n.service';
import { SILENT_ERRORS } from '../problem';
import { problemInterceptor } from './interceptors';

const PROBLEM = { 'Content-Type': 'application/problem+json' };
const tick = () => new Promise((resolve) => setTimeout(resolve));

describe('HTTP interceptors', () => {
  let http: HttpClient;
  let backend: HttpTestingController;
  let toast: { add: ReturnType<typeof vi.fn> };
  let session: { clear: ReturnType<typeof vi.fn> };
  let reauth: { request: ReturnType<typeof vi.fn> };
  let router: Router;

  beforeEach(() => {
    toast = { add: vi.fn() };
    session = { clear: vi.fn() };
    reauth = { request: vi.fn() };
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(
          withXsrfConfiguration({ cookieName: 'XSRF-TOKEN', headerName: 'X-XSRF-TOKEN' }),
          withInterceptors([problemInterceptor]),
        ),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        { provide: MessageService, useValue: toast },
        { provide: Session, useValue: session },
        { provide: Reauth, useValue: reauth },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    http = TestBed.inject(HttpClient);
    backend = TestBed.inject(HttpTestingController);
    router = TestBed.inject(Router);
  });

  afterEach(() => {
    backend.verify();
    document.cookie = 'XSRF-TOKEN=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/';
  });

  describe('XSRF', () => {
    it('sends the XSRF cookie as header on unsafe requests', async () => {
      document.cookie = 'XSRF-TOKEN=tok-123; path=/';
      for (const method of ['POST', 'PUT', 'PATCH', 'DELETE']) {
        const done = firstValueFrom(http.request(method, '/api/v1/assets/x', { body: {} }));
        const req = backend.expectOne('/api/v1/assets/x');
        expect(req.request.headers.get('X-XSRF-TOKEN'), method).toBe('tok-123');
        req.flush({});
        await done;
      }
    });

    it('does not send it on safe requests or to other origins', async () => {
      document.cookie = 'XSRF-TOKEN=tok-123; path=/';
      const get = firstValueFrom(http.get('/api/v1/assets'));
      const getReq = backend.expectOne('/api/v1/assets');
      expect(getReq.request.headers.has('X-XSRF-TOKEN')).toBe(false);
      getReq.flush({});
      await get;

      const ext = firstValueFrom(http.post('https://evil.example/api', {}));
      const extReq = backend.expectOne('https://evil.example/api');
      expect(extReq.request.headers.has('X-XSRF-TOKEN')).toBe(false);
      extReq.flush({});
      await ext;
    });
  });

  describe('problem mapping', () => {
    it('shows a toast with title and field errors of a problem', async () => {
      const done = firstValueFrom(http.post('/api/v1/assets', {})).catch((e: unknown) => e);
      backend.expectOne('/api/v1/assets').flush(
        {
          type: 'https://assetra.dev/problems/validation-failed',
          title: 'Validation failed',
          status: 422,
          detail: 'request validation failed',
          errors: [{ field: 'attributes.serial', message: 'required' }],
        },
        { status: 422, statusText: 'Unprocessable', headers: PROBLEM },
      );
      await done;
      expect(toast.add).toHaveBeenCalledTimes(1);
      const msg = toast.add.mock.calls[0][0];
      expect(msg.severity).toBe('error');
      expect(msg.summary).toBe('Validation failed');
      expect(msg.detail).toContain('attributes.serial: required');
    });

    it('lists missing permissions of a forbidden problem', async () => {
      const done = firstValueFrom(http.get('/api/v1/admin/roles')).catch((e: unknown) => e);
      backend.expectOne('/api/v1/admin/roles').flush(
        { type: 'https://assetra.dev/problems/forbidden', title: 'Forbidden', status: 403, missing: ['admin.roles:manage'] },
        { status: 403, statusText: 'Forbidden', headers: PROBLEM },
      );
      await done;
      expect(toast.add.mock.calls[0][0].detail).toBe('Missing permissions: admin.roles:manage');
    });

    it('stays silent for requests that render their own errors', async () => {
      const context = new HttpContext().set(SILENT_ERRORS, true);
      const done = firstValueFrom(http.get('/api/v1/assets', { context })).catch((e: unknown) => e);
      backend.expectOne('/api/v1/assets').flush(
        { type: 'about:blank', title: 'Not found', status: 404 },
        { status: 404, statusText: 'Not Found', headers: PROBLEM },
      );
      expect(await done).toBeTruthy();
      expect(toast.add).not.toHaveBeenCalled();
    });

    it('reports network failures', async () => {
      const done = firstValueFrom(http.get('/api/v1/assets')).catch((e: unknown) => e);
      backend.expectOne('/api/v1/assets').error(new ProgressEvent('error'), { status: 0 });
      await done;
      expect(toast.add.mock.calls[0][0].summary).toBe('The server cannot be reached');
    });
  });

  describe('401 handling', () => {
    it('forgets the session and redirects to login with the current URL', async () => {
      const navigate = vi.spyOn(router, 'navigate').mockResolvedValue(true);
      vi.spyOn(router, 'url', 'get').mockReturnValue('/assets?type=laptop');
      const done = firstValueFrom(http.get('/api/v1/assets')).catch((e: unknown) => e);
      backend.expectOne('/api/v1/assets').flush(
        { type: 'https://assetra.dev/problems/unauthorized', title: 'Unauthorized', status: 401 },
        { status: 401, statusText: 'Unauthorized', headers: PROBLEM },
      );
      await done;
      expect(session.clear).toHaveBeenCalled();
      expect(navigate).toHaveBeenCalledWith(['/login'], { queryParams: { next: '/assets?type=laptop' } });
    });

    it('treats 401 from session probes as an answer, not an expiry', async () => {
      const navigate = vi.spyOn(router, 'navigate').mockResolvedValue(true);
      const context = new HttpContext().set(SILENT_ERRORS, true);
      const done = firstValueFrom(http.get('/api/v1/meta/me', { context })).catch((e: unknown) => e);
      backend.expectOne('/api/v1/meta/me').flush(
        { type: 'about:blank', title: 'Unauthorized', status: 401 },
        { status: 401, statusText: 'Unauthorized', headers: PROBLEM },
      );
      await done;
      expect(session.clear).not.toHaveBeenCalled();
      expect(navigate).not.toHaveBeenCalled();
    });
  });

  describe('re-authentication', () => {
    const reauthProblem = (extra: Record<string, unknown>) => ({
      type: 'https://assetra.dev/problems/reauth-required',
      title: 'Re-authentication required',
      status: 403,
      ...extra,
    });

    it('asks for re-authentication and retries the request once', async () => {
      reauth.request.mockResolvedValue(true);
      const done = firstValueFrom(http.patch<{ ok: boolean }>('/api/v1/admin/settings', { local_login: 'all' }));
      backend
        .expectOne('/api/v1/admin/settings')
        .flush(reauthProblem({ auth_source: 'local', reauth_url: '/api/v1/auth/reauth' }), {
          status: 403,
          statusText: 'Forbidden',
          headers: PROBLEM,
        });
      await tick();
      expect(reauth.request).toHaveBeenCalledWith({ authSource: 'local', reauthUrl: '/api/v1/auth/reauth' });
      const retry = backend.expectOne('/api/v1/admin/settings');
      expect(retry.request.body).toEqual({ local_login: 'all' });
      retry.flush({ ok: true });
      expect(await done).toEqual({ ok: true });
      expect(toast.add).not.toHaveBeenCalled();
    });

    it('passes the OIDC hint and fails when the user cancels', async () => {
      reauth.request.mockResolvedValue(false);
      const done = firstValueFrom(http.delete('/api/v1/admin/roles/x')).catch((e: unknown) => e);
      backend.expectOne('/api/v1/admin/roles/x').flush(
        reauthProblem({ auth_source: 'entra', reauth_url: '/api/v1/auth/oidc/entra/login?reauth=1' }),
        { status: 403, statusText: 'Forbidden', headers: PROBLEM },
      );
      const err = (await done) as { status: number };
      expect(err.status).toBe(403);
      expect(reauth.request).toHaveBeenCalledWith({ authSource: 'entra', reauthUrl: '/api/v1/auth/oidc/entra/login?reauth=1' });
      backend.expectNone('/api/v1/admin/roles/x');
    });

    it('does not prompt API-token callers, who can never re-authenticate', async () => {
      const done = firstValueFrom(http.delete('/api/v1/admin/roles/x')).catch((e: unknown) => e);
      backend.expectOne('/api/v1/admin/roles/x').flush(reauthProblem({ auth_source: 'token', reauth_url: null }), {
        status: 403,
        statusText: 'Forbidden',
        headers: PROBLEM,
      });
      await done;
      expect(reauth.request).not.toHaveBeenCalled();
      expect(toast.add).toHaveBeenCalledTimes(1);
    });

    it('builds the OIDC re-auth navigation target with the current path', () => {
      expect(oidcReauthTarget('/api/v1/auth/oidc/entra/login?reauth=1', '/admin/roles?x=1')).toBe(
        '/api/v1/auth/oidc/entra/login?reauth=1&next=%2Fadmin%2Froles%3Fx%3D1',
      );
      expect(oidcReauthTarget('/api/v1/auth/oidc/kc/login', '//evil.example')).toBe(
        '/api/v1/auth/oidc/kc/login?reauth=1&next=%2F',
      );
    });
  });
});
