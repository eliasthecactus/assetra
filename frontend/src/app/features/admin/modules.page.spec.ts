import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { AdminApi } from '../../api/admin.api';
import { ConfigApi } from '../../api/config.api';
import { ConfigStatus, ModuleAdmin } from '../../api/models';
import { configStatus, DISABLED_CONFIG } from '../../core/config-status.fixture';
import { I18n } from '../../core/i18n/i18n.service';
import { ModulesPage } from './modules.page';

const mod = (id: string, name: string): ModuleAdmin => ({
  id,
  name,
  version: '1.0.0',
  description: '',
  depends_on: [],
  default_enabled: true,
  enabled: true,
  ui: {},
  dependants: [],
  missing: [],
});

describe('ModulesPage config-as-code badge', () => {
  let fixture: ComponentFixture<ModulesPage>;
  const el = () => fixture.nativeElement as HTMLElement;
  const badge = (id: string) => el().querySelector(`li[data-module="${id}"] [data-testid="managed-badge"]`);

  async function render(status: () => Promise<ConfigStatus>): Promise<void> {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        ConfirmationService,
        MessageService,
        { provide: AdminApi, useValue: { modules: () => Promise.resolve({ items: [mod('isms', 'ISMS'), mod('dns', 'DNS')] }) } },
        { provide: ConfigApi, useValue: { status } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    fixture = TestBed.createComponent(ModulesPage);
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  }

  it('marks the modules assetra.yaml defines', async () => {
    await render(() => Promise.resolve(configStatus()));
    expect(badge('isms')?.textContent).toContain('Managed by assetra.yaml');
    expect(badge('isms')?.textContent).toContain('Changes made here are overwritten at the next restart.');
    expect(badge('dns')).toBeNull();
  });

  it('shows no badge when assetra.yaml is disabled', async () => {
    await render(() => Promise.resolve(DISABLED_CONFIG));
    expect(el().querySelectorAll('li[data-module]').length).toBe(2);
    expect(el().querySelector('[data-testid="managed-badge"]')).toBeNull();
  });

  it('shows no badge when the status endpoint is missing (older backend)', async () => {
    await render(() => Promise.reject(new Error('404')));
    expect(el().querySelectorAll('li[data-module]').length).toBe(2);
    expect(el().querySelector('[data-testid="managed-badge"]')).toBeNull();
  });

  it('shows it in German', async () => {
    await render(() => Promise.resolve(configStatus()));
    TestBed.inject(I18n).setLang('de');
    await fixture.whenStable();
    expect(badge('isms')?.textContent).toContain('Verwaltet durch assetra.yaml');
  });
});
