import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { ConfigApi } from '../../api/config.api';
import { ConnectorsApi } from '../../api/connectors.api';
import { JobsApi } from '../../api/jobs.api';
import { ConnectorInstance, Page } from '../../api/models';
import { Session } from '../../core/auth/session.service';
import { configStatus } from '../../core/config-status.fixture';
import { I18n } from '../../core/i18n/i18n.service';
import { connector, problem, run } from './connector.fixture';
import { ConnectorListPage } from './connector-list.page';

describe('ConnectorListPage', () => {
  let fixture: ComponentFixture<ConnectorListPage>;
  let list: ReturnType<typeof vi.fn<() => Promise<Page<ConnectorInstance>>>>;
  let update: ReturnType<typeof vi.fn>;
  let runFn: ReturnType<typeof vi.fn>;
  let toast: MessageService;
  const perms = signal(new Set(['connectors:read', 'connectors:manage', 'connectors:run']));
  const el = () => fixture.nativeElement as HTMLElement;
  const row = (id: string) => el().querySelector<HTMLElement>(`tr[data-connector="${id}"]`)!;
  const settle = async () => {
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  };

  async function render(items: ConnectorInstance[]): Promise<void> {
    list = vi.fn<() => Promise<Page<ConnectorInstance>>>().mockResolvedValue({ items, total: items.length, next_cursor: null });
    update = vi.fn();
    runFn = vi.fn();
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        ConfirmationService,
        MessageService,
        { provide: ConnectorsApi, useValue: { list, update, run: runFn } },
        { provide: ConfigApi, useValue: { status: () => Promise.resolve(configStatus({ managed: { ...configStatus().managed, connectors: ['tls-internal'] } })) } },
        { provide: JobsApi, useValue: { status: () => Promise.resolve({ in_process: true, workers: [] }) } },
        { provide: Session, useValue: { loggedIn: () => true, has: (...p: string[]) => p.every((x) => perms().has(x)) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    toast = TestBed.inject(MessageService);
    fixture = TestBed.createComponent(ConnectorListPage);
    await settle();
  }

  beforeEach(() => perms.set(new Set(['connectors:read', 'connectors:manage', 'connectors:run'])));

  it('lists connectors with kind, mode, schedule, last run and counts', async () => {
    await render([connector(), connector({ id: 'tls-internal', name: 'Internal', mode: 'propose', schedule: null, last_run: null })]);
    const dmz = row('tls-dmz');
    expect(dmz.textContent).toContain('DMZ certificates');
    expect(dmz.textContent).toContain('TLS certificates');
    expect(dmz.textContent).toContain('Apply');
    expect(dmz.textContent).toContain('0 */6 * * *');
    expect(dmz.querySelector('[data-testid="run-status"]')!.textContent).toContain('Succeeded');
    expect(dmz.querySelector('[data-count="created"]')!.textContent).toContain('2');
    const internal = row('tls-internal');
    expect(internal.textContent).toContain('Propose');
    expect(internal.textContent).toContain('Manual only');
    expect(internal.textContent).toContain('Never run');
  });

  it('marks connectors managed by assetra.yaml', async () => {
    await render([connector(), connector({ id: 'tls-internal', name: 'Internal' })]);
    expect(row('tls-internal').querySelector('[data-testid="managed-badge"]')).not.toBeNull();
    expect(row('tls-dmz').querySelector('[data-testid="managed-badge"]')).toBeNull();
  });

  it('shows stale counts, open proposals and unavailable kinds', async () => {
    await render([connector({ stats: { links: 4, stale: 2, open_proposals: 3 }, kind_available: false })]);
    expect(row('tls-dmz').textContent).toContain('2 stale');
    expect(row('tls-dmz').textContent).toContain('3 open proposals');
    expect(row('tls-dmz').textContent).toContain('Module disabled');
    expect(el().querySelector('[data-testid="review-link"]')!.textContent).toContain('3');
    expect(el().querySelector<HTMLButtonElement>('[data-testid="connector-run-tls-dmz"] button')!.disabled).toBe(true);
  });

  it('enables and disables with If-Match', async () => {
    await render([connector()]);
    update.mockResolvedValue(connector({ enabled: false, version: 4 }));
    el().querySelector<HTMLInputElement>('[data-testid="connector-enabled-tls-dmz"] input')!.click();
    await settle();
    expect(update).toHaveBeenCalledWith('tls-dmz', 3, { enabled: false }, { silent: true });
    // A disabled connector can only dry run.
    expect(el().querySelector<HTMLButtonElement>('[data-testid="connector-run-tls-dmz"] button')!.disabled).toBe(true);
    expect(el().querySelector<HTMLButtonElement>('[data-testid="connector-dry-run-tls-dmz"] button')!.disabled).toBe(false);
  });

  it('runs now and reloads', async () => {
    await render([connector()]);
    runFn.mockResolvedValue(run({ id: 'run-2', status: 'queued' }));
    const add = vi.spyOn(toast, 'add');
    el().querySelector<HTMLButtonElement>('[data-testid="connector-run-tls-dmz"] button')!.click();
    await settle();
    expect(runFn).toHaveBeenCalledWith('tls-dmz', { dry_run: false }, { silent: true });
    expect(add).toHaveBeenCalledWith(expect.objectContaining({ severity: 'success', summary: 'Run of DMZ certificates queued.' }));
    expect(list).toHaveBeenCalledTimes(2);
  });

  it('opens the run after a dry run', async () => {
    await render([connector()]);
    runFn.mockResolvedValue(run({ id: 'run-9', status: 'queued', dry_run: true }));
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    el().querySelector<HTMLButtonElement>('[data-testid="connector-dry-run-tls-dmz"] button')!.click();
    await settle();
    expect(runFn).toHaveBeenCalledWith('tls-dmz', { dry_run: true }, { silent: true });
    expect(navigate).toHaveBeenCalledWith(['/connectors', 'tls-dmz', 'runs', 'run-9']);
  });

  it('warns when a run is already active', async () => {
    await render([connector()]);
    runFn.mockRejectedValue(problem(409, { run_id: 'run-1' }));
    const add = vi.spyOn(toast, 'add');
    el().querySelector<HTMLButtonElement>('[data-testid="connector-run-tls-dmz"] button')!.click();
    await settle();
    expect(add).toHaveBeenCalledWith(expect.objectContaining({ severity: 'warn', summary: 'A run of this connector is already queued or running.' }));
  });

  it('hides actions without the permissions', async () => {
    perms.set(new Set(['connectors:read']));
    await render([connector()]);
    expect(el().querySelector('[data-testid="connector-run-tls-dmz"]')).toBeNull();
    expect(el().querySelector('[data-testid="connector-enabled-tls-dmz"]')).toBeNull();
    expect(el().querySelector('[data-testid="connector-new"]')).toBeNull();
    expect(row('tls-dmz').textContent).toContain('Enabled');
  });
});
