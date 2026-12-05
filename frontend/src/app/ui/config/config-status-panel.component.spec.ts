import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { providePrimeNG } from 'primeng/config';
import { ConfigApi } from '../../api/config.api';
import { ConfigStatus } from '../../api/models';
import { configStatus, DISABLED_CONFIG } from '../../core/config-status.fixture';
import { ConfigStatusService } from '../../core/config-status.service';
import { I18n } from '../../core/i18n/i18n.service';
import { ConfigStatusPanelComponent } from './config-status-panel.component';

describe('ConfigStatusPanelComponent', () => {
  let fixture: ComponentFixture<ConfigStatusPanelComponent>;
  const el = () => fixture.nativeElement as HTMLElement;

  async function render(status: ConfigStatus): Promise<void> {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        providePrimeNG({ theme: 'none' }),
        { provide: ConfigApi, useValue: { status: () => Promise.resolve(status) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    await TestBed.inject(ConfigStatusService).load();
    fixture = TestBed.createComponent(ConfigStatusPanelComponent);
    await fixture.whenStable();
  }

  it('shows file, apply time and short checksum when enabled', async () => {
    await render(configStatus());
    const panel = el().querySelector('[data-testid="config-status"]')!;
    expect(panel.textContent).toContain('Configuration as code');
    expect(panel.textContent).toContain('/etc/assetra/assetra.yaml');
    expect(panel.querySelector('time')!.getAttribute('datetime')).toBe('2026-12-05T10:00:00Z');
    expect(panel.textContent).toContain('0123456789ab');
    expect(panel.textContent).not.toContain('0123456789abcdef0123');
    expect(el().querySelector('[data-testid="config-status-error"]')).toBeNull();
  });

  it('shows the apply error as an error message', async () => {
    await render(configStatus({ error: 'roles.auditor: unknown permission "foo:bar"' }));
    const error = el().querySelector('[data-testid="config-status-error"]')!;
    expect(error.textContent).toContain('assetra.yaml could not be applied at the last start:');
    expect(error.textContent).toContain('roles.auditor: unknown permission "foo:bar"');
  });

  it('renders nothing when disabled', async () => {
    await render(DISABLED_CONFIG);
    expect(el().querySelector('[data-testid="config-status"]')).toBeNull();
  });
});
