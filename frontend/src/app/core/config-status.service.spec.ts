import { provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { Reauth } from './auth/reauth.service';
import { Session } from './auth/session.service';
import { configStatus, DISABLED_CONFIG } from './config-status.fixture';
import { ConfigStatusService } from './config-status.service';
import { problemInterceptor } from './http/interceptors';

const URL = '/api/v1/admin/config-status';

describe('ConfigStatusService', () => {
  let service: ConfigStatusService;
  let http: HttpTestingController;
  let toast: { add: ReturnType<typeof vi.fn> };

  beforeEach(() => {
    toast = { add: vi.fn() };
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(withInterceptors([problemInterceptor])),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        { provide: MessageService, useValue: toast },
        { provide: Session, useValue: { clear: vi.fn() } },
        { provide: Reauth, useValue: { request: vi.fn() } },
      ],
    });
    service = TestBed.inject(ConfigStatusService);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('reports managed objects when assetra.yaml is enabled', async () => {
    const done = service.load();
    http.expectOne(URL).flush(configStatus());
    await done;

    expect(service.enabled()).toBe(true);
    expect(service.isManaged('roles', 'auditor')).toBe(true);
    expect(service.isManaged('roles', 'viewer')).toBe(false);
    expect(service.isManaged('settings', 'base_url')).toBe(true);
    expect(service.isManaged('org_units', ['ou-1', 'IT'])).toBe(true);
    // Tag names and org unit paths compare case-insensitively, as on the server.
    expect(service.isManaged('tags', 'PCI')).toBe(true);
    expect(service.isManaged('org_units', 'it')).toBe(true);
    expect(service.isManaged('org_units', 'IT/Infra')).toBe(false);
    expect(service.isManaged('roles', 'Auditor')).toBe(false);
    expect(service.isManaged('org_units', [null, undefined])).toBe(false);
    expect(service.isManaged('types', null)).toBe(false);
    expect(service.managed('modules')).toEqual(['isms']);
  });

  it('reports nothing when assetra.yaml is disabled', async () => {
    const done = service.load();
    http.expectOne(URL).flush(DISABLED_CONFIG);
    await done;

    expect(service.enabled()).toBe(false);
    expect(service.isManaged('roles', 'auditor')).toBe(false);
    expect(service.managed('roles')).toEqual([]);
  });

  it('treats 403 (not an admin) as disabled without an error toast', async () => {
    const done = service.load();
    http
      .expectOne(URL)
      .flush(
        { type: 'https://assetra.dev/problems/forbidden', title: 'Forbidden', status: 403, missing: [] },
        { status: 403, statusText: 'Forbidden' },
      );
    await done;

    expect(service.status()).toBeNull();
    expect(service.enabled()).toBe(false);
    expect(toast.add).not.toHaveBeenCalled();
  });

  it('treats 404 (backend before 1.1) as disabled without an error toast', async () => {
    // A status from an earlier visit must not survive.
    const first = service.load();
    http.expectOne(URL).flush(configStatus());
    await first;

    const done = service.load();
    http.expectOne(URL).flush({ detail: 'Not Found' }, { status: 404, statusText: 'Not Found' });
    await done;

    expect(service.status()).toBeNull();
    expect(service.isManaged('roles', 'auditor')).toBe(false);
    expect(toast.add).not.toHaveBeenCalled();
  });

  it('shares one request between concurrent loads and fetches again on the next page visit', async () => {
    const a = service.load();
    const b = service.load();
    http.expectOne(URL).flush(DISABLED_CONFIG);
    await Promise.all([a, b]);

    const c = service.load();
    http.expectOne(URL).flush(configStatus());
    await c;
    expect(service.enabled()).toBe(true);
  });
});
