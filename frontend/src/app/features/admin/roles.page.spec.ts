import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { AdminApi } from '../../api/admin.api';
import { MetaApi } from '../../api/auth.api';
import { ConfigApi } from '../../api/config.api';
import { Permission, Role } from '../../api/models';
import { configStatus } from '../../core/config-status.fixture';
import { I18n } from '../../core/i18n/i18n.service';
import { RolesPage } from './roles.page';

const perm = (key: string, module = 'core'): Permission => ({ key, description: `desc ${key}`, module });

const CATALOG: Permission[] = [
  perm('assets:read'),
  perm('assets:write'),
  perm('assets:purge'),
  perm('assets.confidential:read'),
  perm('audit:read'),
  perm('isms:read', 'isms'),
  perm('isms:write', 'isms'),
  perm('isms:approve', 'isms'),
];

const role = (key: string, permissions: string[], builtin = false): Role => ({
  key,
  name: key.toUpperCase(),
  description: '',
  permissions,
  builtin,
});

/** Protected members the template binds to. */
interface Internals {
  draft: { key: string; name: string; permissions: Set<string> };
  extraPermissions(): string[];
  startNew(): void;
  open(r: Role): void;
  toggle(key: string, on: boolean): void;
  save(): Promise<void>;
}

describe('RolesPage', () => {
  let fixture: ComponentFixture<RolesPage>;
  let page: Internals;
  const createRole = vi.fn();
  const updateRole = vi.fn();
  const el = () => fixture.nativeElement as HTMLElement;
  const settle = async () => {
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  };
  const checkbox = (key: string) => el().querySelector<HTMLInputElement>(`input[id="perm-${key}"]`);
  const covered = () => [...el().querySelectorAll('[data-covered-by]')].map((e) => e.getAttribute('data-covered-by'));

  beforeEach(async () => {
    createRole.mockReset().mockImplementation((body: Role) => Promise.resolve({ ...body, builtin: false }));
    updateRole.mockReset().mockImplementation((key: string, body: Partial<Role>) =>
      Promise.resolve({ key, builtin: false, ...body }),
    );
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        ConfirmationService,
        MessageService,
        {
          provide: AdminApi,
          useValue: {
            roles: () =>
              Promise.resolve({
                items: [role('auditor', ['assets:read', 'audit:read']), role('isms_admin', ['isms.*', 'assets:read'])],
              }),
            createRole,
            updateRole,
          },
        },
        { provide: MetaApi, useValue: { permissions: () => Promise.resolve({ items: CATALOG }) } },
        { provide: ConfigApi, useValue: { status: () => Promise.resolve(configStatus()) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    fixture = TestBed.createComponent(RolesPage);
    page = fixture.componentInstance as unknown as Internals;
    await settle();
  });

  it('offers a wildcard per module of the catalog, including the core modules', async () => {
    page.startNew();
    await settle();
    for (const wildcard of ['isms.*', 'assets.*', 'audit.*']) {
      expect(checkbox(wildcard), wildcard).not.toBeNull();
    }
    const isms = el().querySelector('.perm-section[data-module="isms"]')!;
    expect(isms.textContent).toContain('isms.*');
    expect(isms.textContent).toContain('All isms permissions, including ones added later');
    expect(covered()).toEqual([]);
  });

  it('grants a module wildcard, shows its permissions as covered and saves a minimal role', async () => {
    page.startNew();
    page.draft.key = 'isms_lead';
    page.draft.name = 'ISMS lead';
    page.toggle('isms:read', true);
    page.toggle('assets:read', true);
    await settle();

    el().querySelector<HTMLLabelElement>('label[for="perm-isms.*"]')!.click();
    await settle();

    expect(page.draft.permissions.has('isms.*')).toBe(true);
    expect(checkbox('isms.*')!.checked).toBe(true);
    expect(covered()).toEqual(['isms.*', 'isms.*', 'isms.*']);
    for (const key of ['isms:approve', 'isms:read', 'isms:write']) {
      expect(checkbox(key)!.checked, key).toBe(true);
      expect(checkbox(key)!.disabled, key).toBe(true);
    }
    const approve = el().querySelector('[data-covered-by]')!;
    expect(approve.textContent).toContain('covered by isms.*');
    expect(checkbox('assets:write')!.disabled).toBe(false);

    await page.save();
    expect(createRole).toHaveBeenCalledWith(
      { key: 'isms_lead', name: 'ISMS lead', description: '', permissions: ['assets:read', 'isms.*'] },
      { silent: true },
    );
  });

  it('ungranting the wildcard restores the individual choices', async () => {
    page.startNew();
    page.toggle('isms:read', true);
    page.toggle('isms.*', true);
    await settle();
    expect(covered().length).toBe(3);

    page.toggle('isms.*', false);
    await settle();
    expect(covered()).toEqual([]);
    expect(checkbox('isms:read')!.checked).toBe(true);
    expect(checkbox('isms:write')!.checked).toBe(false);
    expect(checkbox('isms:write')!.disabled).toBe(false);
  });

  it('shows a granted wildcard of an existing role in its module, not under other permissions', async () => {
    page.open(role('isms_admin', ['isms.*', 'assets:read', '*', 'legacy.*']));
    await settle();

    expect(checkbox('isms.*')!.checked).toBe(true);
    expect(covered()).toEqual(['isms.*', 'isms.*', 'isms.*']);
    // `*` stays where it was; wildcards of modules not in the catalog (disabled) too.
    expect(page.extraPermissions()).toEqual(['*', 'legacy.*']);

    page.toggle('isms.*', false);
    await page.save();
    expect(updateRole).toHaveBeenCalledWith(
      'isms_admin',
      { name: 'ISMS_ADMIN', description: '', permissions: ['*', 'assets:read', 'legacy.*'] },
      { silent: true },
    );
  });

  it('a core module wildcard covers the confidential sub-resource as well', async () => {
    page.startNew();
    page.toggle('assets.*', true);
    await settle();
    expect(covered()).toEqual(['assets.*', 'assets.*', 'assets.*', 'assets.*']);
    expect(checkbox('assets.confidential:read')!.disabled).toBe(true);
    expect(checkbox('audit:read')!.disabled).toBe(false);
  });

  it('marks roles defined in assetra.yaml in the list and warns in their edit form', async () => {
    const rows = [...el().querySelectorAll('tbody tr')];
    const auditor = rows.find((r) => r.textContent?.includes('auditor'))!;
    const other = rows.find((r) => r.textContent?.includes('isms_admin'))!;
    expect(auditor.querySelector('[data-testid="managed-badge"]')?.textContent).toContain('Managed by assetra.yaml');
    expect(other.querySelector('[data-testid="managed-badge"]')).toBeNull();
    expect(el().querySelector('[data-testid="managed-warning"]')).toBeNull();

    page.open(role('auditor', ['assets:read']));
    await settle();
    expect(el().querySelector('[data-testid="managed-warning"]')?.textContent).toContain(
      'Defined in assetra.yaml. Changes made here are overwritten at the next restart.',
    );

    page.open(role('isms_admin', ['isms.*']));
    await settle();
    expect(el().querySelector('[data-testid="managed-warning"]')).toBeNull();
  });
});
