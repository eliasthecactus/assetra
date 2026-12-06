import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter, Router, withComponentInputBinding } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { ConnectorsApi, ProposalsApi, ProposalQuery } from '../../api/connectors.api';
import { DirectoryApi } from '../../api/directory.api';
import { ConnectorProposal, Page } from '../../api/models';
import { TypesApi } from '../../api/types.api';
import { Session } from '../../core/auth/session.service';
import { I18n } from '../../core/i18n/i18n.service';
import { connector, proposal } from './connector.fixture';
import { ReviewCount } from './review-count.service';
import { parseReviewFilters, ReviewQueuePage, reviewQuery } from './review-queue.page';

describe('review queue filters', () => {
  it('parses the URL with safe defaults', () => {
    expect(parseReviewFilters({})).toEqual({ status: 'open', connector: null, type: null, kind: null, q: null });
    expect(parseReviewFilters({ status: 'all', connector: 'tls-dmz', kind: 'link', type: 'certificate', q: 'mail' })).toEqual({
      status: 'all',
      connector: 'tls-dmz',
      type: 'certificate',
      kind: 'link',
      q: 'mail',
    });
    expect(parseReviewFilters({ status: 'bogus', kind: 'other' })).toMatchObject({ status: 'open', kind: null });
  });

  it('builds the API query', () => {
    expect(reviewQuery(parseReviewFilters({ connector: 'tls-dmz', kind: 'create' }), 'c2')).toEqual({
      status: 'open',
      connector_id: 'tls-dmz',
      type: null,
      kind: 'create',
      q: null,
      limit: 50,
      cursor: 'c2',
    });
  });
});

describe('ReviewQueuePage', () => {
  let harness: RouterTestingHarness;
  let list: ReturnType<typeof vi.fn<(q: ProposalQuery) => Promise<Page<ConnectorProposal>>>>;
  let api: Record<string, ReturnType<typeof vi.fn>>;
  let refresh: ReturnType<typeof vi.fn>;
  const perms = signal(new Set(['connectors:read', 'connectors:review', 'assets:write']));
  const el = () => harness.routeNativeElement as HTMLElement;
  const doc = () => document.body;
  const settle = async () => {
    await harness.fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await harness.fixture.whenStable();
  };
  const click = async (root: ParentNode, testId: string) => {
    const host = root.querySelector(`[data-testid="${testId}"]`)!;
    (host.tagName === 'BUTTON' ? (host as HTMLButtonElement) : host.querySelector('button')!).click();
    await settle();
  };
  const submit = async (testId: string) => {
    doc().querySelector<HTMLFormElement>(`[data-testid="${testId}"]`)!.dispatchEvent(new Event('submit'));
    await settle();
  };
  const lastQuery = () => list.mock.calls.at(-1)![0];

  const P1 = proposal();
  const P2 = proposal({ id: 'p2', name: 'vpn.example.ch', external_id: 'sha256:bb' });
  const P3 = proposal({
    id: 'p3',
    kind: 'link',
    name: 'web01 cert',
    target: { id: 'a7', name: 'web01', type_key: 'certificate', status: 'in_use' },
    matched_by: ['serial'],
    changes: { not_after: { old: '2026-01-01', new: '2027-01-01' } },
  });
  const CLOSED = proposal({ id: 'p4', name: 'old.example.ch', status: 'rejected' });

  async function open(url: string, items: ConnectorProposal[] = [P1, P2, P3, CLOSED]): Promise<void> {
    list = vi.fn<(q: ProposalQuery) => Promise<Page<ConnectorProposal>>>().mockResolvedValue({ items, total: items.length, next_cursor: null });
    api = { list, accept: vi.fn(), reject: vi.fn(), acceptMany: vi.fn(), rejectMany: vi.fn() };
    refresh = vi.fn();
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([{ path: 'connectors/review', component: ReviewQueuePage }], withComponentInputBinding()),
        providePrimeNG({ theme: 'none' }),
        MessageService,
        { provide: ProposalsApi, useValue: api },
        { provide: ConnectorsApi, useValue: { list: () => Promise.resolve({ items: [connector()], total: 1, next_cursor: null }) } },
        { provide: ReviewCount, useValue: { open: signal(3), refresh } },
        { provide: TypesApi, useValue: { list: () => Promise.resolve({ items: [] }) } },
        {
          provide: DirectoryApi,
          useValue: { orgUnits: () => Promise.resolve({ items: [] }), tags: () => Promise.resolve({ items: [] }) },
        },
        { provide: Session, useValue: { loggedIn: () => true, has: (...p: string[]) => p.every((x) => perms().has(x)) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    harness = await RouterTestingHarness.create();
    await harness.navigateByUrl(url, ReviewQueuePage);
    await settle();
  }

  beforeEach(() => perms.set(new Set(['connectors:read', 'connectors:review', 'assets:write'])));
  afterEach(() => document.body.querySelectorAll('.p-dialog-mask, .p-drawer-mask').forEach((n) => n.remove()));

  it('loads with the filters of the URL and writes filter changes back', async () => {
    await open('/connectors/review?connector=tls-dmz&kind=create');
    expect(lastQuery()).toMatchObject({ status: 'open', connector_id: 'tls-dmz', kind: 'create' });
    const search = el().querySelector<HTMLInputElement>('input[type="search"]')!;
    search.value = 'vpn';
    search.dispatchEvent(new Event('input'));
    search.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
    await settle();
    expect(TestBed.inject(Router).url).toBe('/connectors/review?connector=tls-dmz&kind=create&q=vpn');
    expect(lastQuery()).toMatchObject({ q: 'vpn', connector_id: 'tls-dmz' });
  });

  it('lists proposals with kind, target and matching rule; decided ones offer no actions', async () => {
    await open('/connectors/review');
    const rows = el().querySelectorAll('tr[data-proposal]');
    expect(rows.length).toBe(4);
    const link = el().querySelector('tr[data-proposal="p3"]')!;
    expect(link.textContent).toContain('Link');
    expect(link.textContent).toContain('web01');
    expect(link.textContent).toContain('serial');
    expect(el().querySelector('tr[data-proposal="p1"]')!.textContent).toContain('New asset');
    expect(el().querySelector('[data-testid="accept-p4"]')).toBeNull();
    expect(el().querySelector('tr[data-proposal="p4"]')!.textContent).toContain('Rejected');
  });

  it('shows the diff of a link proposal in the detail drawer', async () => {
    await open('/connectors/review');
    el().querySelector<HTMLButtonElement>('[data-testid="proposal-p3"]')!.click();
    await settle();
    const detail = doc().querySelector('[data-testid="proposal-detail"]')!;
    expect(detail.textContent).toContain('not_after');
    expect(detail.textContent).toContain('2027-01-01');
    expect(detail.textContent).toContain('web01');
  });

  it('accepts a single proposal with a reason and refreshes the count', async () => {
    await open('/connectors/review');
    api['accept'].mockResolvedValue({ proposal: { ...P3, status: 'accepted' }, asset: { id: 'a7', name: 'web01' } });
    await click(el(), 'accept-p3');
    const reason = doc().querySelector<HTMLInputElement>('#accept-reason')!;
    reason.value = 'checked';
    reason.dispatchEvent(new Event('input'));
    await submit('accept-form');
    expect(api['accept']).toHaveBeenCalledWith('p3', { reason: 'checked' }, { silent: true });
    expect(refresh).toHaveBeenCalled();
    expect(list).toHaveBeenCalledTimes(2);
  });

  it('sends overrides for a create proposal', async () => {
    await open('/connectors/review');
    api['accept'].mockResolvedValue({ proposal: { ...P1, status: 'accepted' }, asset: { id: 'a9', name: 'Mail certificate' } });
    await click(el(), 'accept-p1');
    const name = doc().querySelector<HTMLInputElement>('#ov-name')!;
    expect(name.value).toBe('mail.example.ch');
    name.value = 'Mail certificate';
    name.dispatchEvent(new Event('input'));
    await submit('accept-form');
    expect(api['accept']).toHaveBeenCalledWith('p1', { overrides: { name: 'Mail certificate' } }, { silent: true });
  });

  it('keeps the dialog open with the error when accepting fails', async () => {
    await open('/connectors/review');
    const { HttpErrorResponse } = await import('@angular/common/http');
    api['accept'].mockRejectedValue(
      new HttpErrorResponse({ status: 409, error: { type: 'x', title: 'Conflict', status: 409, detail: 'The proposal is no longer open.' } }),
    );
    await click(el(), 'accept-p2');
    await submit('accept-form');
    expect(doc().querySelector('[data-testid="accept-form"]')!.textContent).toContain('The proposal is no longer open.');
  });

  it('rejects a single proposal with a comment', async () => {
    await open('/connectors/review');
    api['reject'].mockResolvedValue({ ...P2, status: 'rejected' });
    await click(el(), 'reject-p2');
    const comment = doc().querySelector<HTMLTextAreaElement>('#reject-comment')!;
    comment.value = 'test host';
    comment.dispatchEvent(new Event('input'));
    await submit('reject-form');
    expect(api['reject']).toHaveBeenCalledWith('p2', 'test host', { silent: true });
    expect(refresh).toHaveBeenCalled();
  });

  async function select(...ids: string[]): Promise<void> {
    for (const id of ids) {
      el().querySelector<HTMLInputElement>(`tr[data-proposal="${id}"] input[type="checkbox"]`)!.click();
      await settle();
    }
  }

  it('accepts selected proposals in bulk and lists the failures by name', async () => {
    await open('/connectors/review');
    await select('p1', 'p2');
    expect(el().querySelector('[data-testid="review-bulkbar"]')!.textContent).toContain('2 selected');
    api['acceptMany'].mockResolvedValue({
      results: [
        { id: 'p1', ok: true, status: 201, error: null, asset_id: 'a1' },
        { id: 'p2', ok: false, status: 409, error: 'name already exists', asset_id: null },
      ],
    });
    await click(el(), 'review-bulk-accept');
    await submit('bulk-accept-form');
    expect(api['acceptMany']).toHaveBeenCalledWith(['p1', 'p2'], null, { silent: true });
    const results = el().querySelector('[data-testid="review-bulk-results"]')!;
    expect(results.textContent).toContain('1 done, 1 failed.');
    expect(results.textContent).toContain('vpn.example.ch: name already exists');
    expect(refresh).toHaveBeenCalled();
  });

  it('rejects selected proposals in bulk', async () => {
    await open('/connectors/review');
    await select('p1', 'p3');
    api['rejectMany'].mockResolvedValue({
      results: [
        { id: 'p1', ok: true, status: 200, error: null, asset_id: null },
        { id: 'p3', ok: true, status: 200, error: null, asset_id: null },
      ],
    });
    await click(el(), 'review-bulk-reject');
    expect(doc().querySelector('[data-testid="reject-form"]')!.textContent).toContain('Reject 2 proposals?');
    await submit('reject-form');
    expect(api['rejectMany']).toHaveBeenCalledWith(['p1', 'p3'], null, { silent: true });
    expect(el().querySelector('[data-testid="review-bulk-results"]')!.textContent).toContain('2 done, 0 failed.');
  });

  it('hides decisions without connectors:review', async () => {
    perms.set(new Set(['connectors:read']));
    await open('/connectors/review');
    expect(el().querySelector('[data-testid="accept-p1"]')).toBeNull();
    expect(el().querySelector('[data-testid="reject-p1"]')).toBeNull();
    expect(el().querySelector('tr[data-proposal="p1"] input[type="checkbox"]')).toBeNull();
  });

  it('computes create overrides from the changed values only', () => {
    const base = {
      proposal: P1,
      reason: '',
      name: 'mail.example.ch',
      status: null,
      criticality: null,
      org_unit_id: null,
      owner_id: null,
      location_id: null,
      tags: [] as string[],
      fields: [],
      attributes: null,
    };
    expect(ReviewQueuePage.overrides(base, {})).toBeUndefined();
    expect(ReviewQueuePage.overrides({ ...base, status: 'in_use', tags: ['pci'], criticality: 'high' }, { serial: '02' })).toEqual({
      status: 'in_use',
      criticality: 'high',
      tags: ['pci'],
      attributes: { serial: '02' },
    });
  });
});
