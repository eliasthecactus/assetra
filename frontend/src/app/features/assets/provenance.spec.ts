import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { AssetsApi } from '../../api/assets.api';
import { ConnectorsApi } from '../../api/connectors.api';
import { DirectoryApi } from '../../api/directory.api';
import { Asset, AssetSources, AssetType, FieldProvenance } from '../../api/models';
import { TypesApi } from '../../api/types.api';
import { Session } from '../../core/auth/session.service';
import { I18n } from '../../core/i18n/i18n.service';
import { run } from '../connectors/connector.fixture';
import { AssetDetailPage } from './asset-detail.page';
import { FieldLockComponent } from './field-lock.component';
import { SourceBadgeComponent } from './source-badge.component';
import { installResizeObserver } from '../../ui/resize-observer.fixture';

const fromConnector: FieldProvenance = {
  source: 'connector:tls-dmz',
  observed_at: '2026-12-05T10:00:05Z',
  locked: false,
  connector: { id: 'tls-dmz', name: 'DMZ certificates', kind: 'conn_tls' },
  run_id: 'run-1',
};

const lockedManual: FieldProvenance = {
  source: 'ui',
  observed_at: '2026-12-04T09:00:00Z',
  locked: true,
  locked_by: { id: 'u1', kind: 'user', display_name: 'Anna Muster', email: null },
  locked_at: '2026-12-04T09:00:00Z',
  lock_reason: 'Owner confirmed by IT',
};

describe('SourceBadgeComponent (provenance indicator)', () => {
  let fixture: ComponentFixture<SourceBadgeComponent>;
  const badge = () => (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('[data-testid="provenance"]');

  async function render(source: FieldProvenance | null): Promise<void> {
    TestBed.configureTestingModule({ providers: [provideZonelessChangeDetection()] });
    TestBed.inject(I18n).setLang('en');
    fixture = TestBed.createComponent(SourceBadgeComponent);
    fixture.componentRef.setInput('source', source);
    await fixture.whenStable();
  }

  it('names the connector and its run', async () => {
    await render(fromConnector);
    expect(badge()!.textContent).toContain('DMZ certificates');
    expect(badge()!.querySelector('.pi-sync')).not.toBeNull();
    expect(badge()!.title).toContain('Connector DMZ certificates (conn_tls)');
    expect(badge()!.title).toContain('run run-1');
    expect((fixture.nativeElement as HTMLElement).querySelector('[data-testid="provenance-lock"]')).toBeNull();
  });

  it('falls back to the connector id when the instance is gone', async () => {
    await render({ ...fromConnector, connector: null });
    expect(badge()!.textContent).toContain('tls-dmz');
  });

  it('shows locks with who, when and why', async () => {
    await render(lockedManual);
    expect(badge()!.textContent).toContain('UI');
    expect((fixture.nativeElement as HTMLElement).querySelector('[data-testid="provenance-lock"]')).not.toBeNull();
    expect(badge()!.title).toContain('Locked by Anna Muster');
    expect(badge()!.title).toContain('Reason: Owner confirmed by IT');
  });

  it('renders nothing without a source', async () => {
    await render(null);
    expect(badge()).toBeNull();
  });
});

describe('FieldLockComponent', () => {
  it('toggles with an accessible label and pressed state', async () => {
    TestBed.configureTestingModule({ providers: [provideZonelessChangeDetection()] });
    TestBed.inject(I18n).setLang('en');
    const fixture = TestBed.createComponent(FieldLockComponent);
    fixture.componentRef.setInput('field', 'serial');
    fixture.componentRef.setInput('label', 'Serial');
    fixture.componentRef.setInput('source', fromConnector);
    await fixture.whenStable();
    const toggled = vi.fn();
    fixture.componentInstance.lockChange.subscribe(toggled);
    const button = (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('[data-testid="lock-serial"]')!;
    expect(button.getAttribute('aria-label')).toBe('Lock Serial');
    expect(button.getAttribute('aria-pressed')).toBe('false');
    button.click();
    expect(toggled).toHaveBeenCalledWith(true);

    fixture.componentRef.setInput('source', { ...fromConnector, locked: true });
    await fixture.whenStable();
    expect(button.getAttribute('aria-label')).toBe('Unlock Serial');
    expect(button.getAttribute('aria-pressed')).toBe('true');
    button.click();
    expect(toggled).toHaveBeenLastCalledWith(false);
  });
});

describe('AssetDetailPage provenance, locks, stale and sources', () => {
  let fixture: ComponentFixture<AssetDetailPage>;
  let assetsApi: Record<string, ReturnType<typeof vi.fn>>;
  let connectorsRun: ReturnType<typeof vi.fn>;
  const perms = signal(new Set(['assets:read', 'assets:write', 'connectors:read', 'connectors:run']));
  const el = () => fixture.nativeElement as HTMLElement;
  const doc = () => document.body;
  const settle = async () => {
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  };

  const type = {
    key: 'certificate',
    name: 'Certificate',
    description: '',
    icon: 'pi pi-lock',
    parent_key: null,
    module: 'conn_tls',
    is_abstract: false,
    version: 1,
    fields: {},
    custom_fields: {},
    effective_fields: [{ name: 'serial', type: 'string', label: 'Serial', inherited_from: 'certificate', custom: false }],
    statuses: [],
    lineage: ['certificate'],
    subtypes: [],
    editable: false,
    enabled: true,
    asset_count: 1,
  } as unknown as AssetType;

  function asset(overrides: Partial<Asset> = {}): Asset {
    return {
      id: 'a1',
      type_key: 'certificate',
      type_name: 'Certificate',
      name: 'mail.example.ch',
      status: 'in_use',
      owner: null,
      org_unit: null,
      location: null,
      criticality: null,
      attributes: { serial: '01' },
      redacted_fields: [],
      sources: { serial: fromConnector, name: fromConnector },
      stale: false,
      tags: [],
      created_at: '2026-12-01T00:00:00Z',
      updated_at: '2026-12-05T10:00:05Z',
      created_by: null,
      updated_by: null,
      version: 2,
      deleted_at: null,
      ...overrides,
    };
  }

  const SOURCES: AssetSources = {
    stale: true,
    fields: {},
    links: [
      {
        connector: { id: 'tls-dmz', name: 'DMZ certificates', kind: 'conn_tls', enabled: true, kind_available: true },
        type_key: 'certificate',
        external_id: 'sha256:aa',
        first_seen_at: '2026-12-01T10:00:00Z',
        last_seen_at: '2026-12-02T10:00:00Z',
        last_seen_run_id: 'run-1',
        missed_runs: 3,
        stale: true,
        stale_since: '2026-12-03T10:00:00Z',
        scope_keys: [],
        context: { endpoint: 'mail.example.ch:443' },
        supports_refresh: true,
      },
    ],
  };

  async function render(a: Asset, tab?: string): Promise<void> {
    assetsApi = { get: vi.fn().mockResolvedValue(a), sources: vi.fn().mockResolvedValue(SOURCES), locks: vi.fn() };
    connectorsRun = vi.fn();
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        ConfirmationService,
        MessageService,
        { provide: AssetsApi, useValue: assetsApi },
        { provide: ConnectorsApi, useValue: { run: connectorsRun } },
        { provide: TypesApi, useValue: { list: () => Promise.resolve({ items: [type] }) } },
        { provide: DirectoryApi, useValue: {} },
        {
          provide: Session,
          useValue: {
            loggedIn: () => true,
            has: (...p: string[]) => p.every((x) => perms().has(x)),
            hasAny: (p: string[]) => p.some((x) => perms().has(x)),
            moduleEnabled: () => false,
          },
        },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    fixture = TestBed.createComponent(AssetDetailPage);
    fixture.componentRef.setInput('id', a.id);
    if (tab) fixture.componentRef.setInput('tab', tab);
    await settle();
  }

  beforeAll(() => installResizeObserver());
  beforeEach(() => perms.set(new Set(['assets:read', 'assets:write', 'connectors:read', 'connectors:run'])));
  afterEach(() => document.body.querySelectorAll('.p-dialog-mask').forEach((n) => n.remove()));

  it('shows the provenance of connector-written fields', async () => {
    await render(asset());
    const badges = [...el().querySelectorAll<HTMLElement>('[data-testid="provenance"]')];
    expect(badges.length).toBeGreaterThanOrEqual(2);
    expect(badges.every((b) => b.textContent!.includes('DMZ certificates'))).toBe(true);
  });

  it('locks a field with a reason', async () => {
    await render(asset());
    assetsApi['locks'].mockResolvedValue(asset({ sources: { ...asset().sources, serial: { ...fromConnector, locked: true } } }));
    el().querySelector<HTMLButtonElement>('[data-testid="lock-serial"]')!.click();
    await settle();
    const form = doc().querySelector<HTMLFormElement>('[data-testid="lock-dialog"]')!;
    expect(form.textContent).toContain('Connectors no longer overwrite a locked field.');
    const reason = form.querySelector<HTMLInputElement>('#lock-reason')!;
    reason.value = 'confirmed manually';
    reason.dispatchEvent(new Event('input'));
    form.dispatchEvent(new Event('submit'));
    await settle();
    expect(assetsApi['locks']).toHaveBeenCalledWith('a1', { lock: ['serial'], reason: 'confirmed manually' }, { silent: true });
    expect(el().querySelector('[data-testid="lock-serial"]')!.getAttribute('aria-pressed')).toBe('true');
  });

  it('unlocks a locked core field by its source key', async () => {
    await render(asset({ owner: { id: 'u1', kind: 'user', display_name: 'Anna', email: null }, sources: { owner_id: lockedManual } }));
    assetsApi['locks'].mockResolvedValue(asset({ sources: { owner_id: { ...lockedManual, locked: false } } }));
    el().querySelector<HTMLButtonElement>('[data-testid="lock-owner"]')!.click();
    await settle();
    const form = doc().querySelector<HTMLFormElement>('[data-testid="lock-dialog"]')!;
    expect(form.textContent).toContain('Owner confirmed by IT');
    form.dispatchEvent(new Event('submit'));
    await settle();
    expect(assetsApi['locks']).toHaveBeenCalledWith('a1', { unlock: ['owner_id'], reason: null }, { silent: true });
  });

  it('offers no lock toggles without assets:write', async () => {
    perms.set(new Set(['assets:read']));
    await render(asset());
    expect(el().querySelector('[data-testid^="lock-"]')).toBeNull();
    expect(el().querySelector('[data-testid="provenance"]')).not.toBeNull();
  });

  it('shows the stale badge with the time since', async () => {
    await render(asset({ stale: true }));
    const tag = el().querySelector<HTMLElement>('[data-testid="asset-stale"]')!;
    expect(tag.textContent).toContain('Stale');
    expect(tag.getAttribute('title')).toContain('A connector has not reported this asset since');
  });

  it('lists the connector links on the sources tab and refreshes from one', async () => {
    await render(asset({ stale: true }), 'sources');
    const table = el().querySelector('[data-testid="sources-table"]')!;
    expect(table.textContent).toContain('DMZ certificates');
    expect(table.textContent).toContain('sha256:aa');
    expect(table.textContent).toContain('3 runs missed');
    expect(table.querySelector('[data-testid="link-stale"]')).not.toBeNull();
    connectorsRun.mockResolvedValue(run({ id: 'run-5', status: 'queued', partial: true }));
    el().querySelector<HTMLButtonElement>('[data-testid="source-refresh-tls-dmz"] button')!.click();
    await settle();
    expect(connectorsRun).toHaveBeenCalledWith('tls-dmz', { dry_run: false, scope: { asset_ids: ['a1'] } }, { silent: true });
  });
});
