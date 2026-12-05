import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { changeRequest } from '../features/isms/change-request.fixture';
import { IsmsApi } from './isms.api';

describe('IsmsApi', () => {
  let api: IsmsApi;
  let http: HttpTestingController;
  const body = { confidentiality: 2, integrity: null, availability: null, override: false, comment: 'why' };

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [provideZonelessChangeDetection(), provideHttpClient(), provideHttpClientTesting()],
    });
    api = TestBed.inject(IsmsApi);
    http = TestBed.inject(HttpTestingController);
  });

  afterEach(() => http.verify());

  it('reports a 200 protection PUT as applied', async () => {
    const result = api.setProtection('a 1', body);
    const req = http.expectOne('/api/v1/isms/assets/a%201/protection');
    expect(req.request.method).toBe('PUT');
    expect(req.request.body).toEqual(body);
    req.flush({ asset_id: 'a 1' }, { status: 200, statusText: 'OK' });
    expect(await result).toEqual({ kind: 'applied', protection: { asset_id: 'a 1' } });
  });

  it('reports a 202 protection PUT as a change request held for approval', async () => {
    const result = api.setProtection('a1', body);
    http.expectOne('/api/v1/isms/assets/a1/protection').flush(changeRequest(), { status: 202, statusText: 'Accepted' });
    expect(await result).toEqual({ kind: 'requested', request: changeRequest() });
  });

  it('lists, approves, rejects and withdraws change requests', async () => {
    const list = api.changeRequests({ status: 'pending', asset_id: 'a1', limit: 10, cursor: null });
    const listReq = http.expectOne((r) => r.url === '/api/v1/isms/change-requests');
    expect(listReq.request.params.toString()).toBe('status=pending&asset_id=a1&limit=10');
    listReq.flush({ items: [], total: 0, next_cursor: null });
    await list;

    for (const [call, action, sent] of [
      [() => api.approve('cr1', null), 'approve', { comment: null }],
      [() => api.reject('cr1', 'no'), 'reject', { comment: 'no' }],
      [() => api.withdraw('cr1', null), 'withdraw', { comment: null }],
    ] as const) {
      const done = call();
      const req = http.expectOne(`/api/v1/isms/change-requests/cr1/${action}`);
      expect(req.request.method).toBe('POST');
      expect(req.request.body).toEqual(sent);
      req.flush(changeRequest());
      await done;
    }
  });

  it('pages the unclassified primary assets', async () => {
    const page = api.unclassifiedPrimary({ limit: 25, cursor: 'c2' });
    const req = http.expectOne((r) => r.url === '/api/v1/isms/unclassified-primary');
    expect(req.request.params.toString()).toBe('limit=25&cursor=c2');
    req.flush({ items: [{ id: 'p1', name: 'Payroll', type_key: 'business_process' }], total: 1, next_cursor: null });
    expect((await page).items[0].name).toBe('Payroll');
  });
});
