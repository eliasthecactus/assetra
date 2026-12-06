import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Confirmation, ConfirmationService, MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { MetaApi } from '../../api/auth.api';
import { ConnectorsApi } from '../../api/connectors.api';
import { DirectoryApi } from '../../api/directory.api';
import { ConnectorInstance, ConnectorKind } from '../../api/models';
import { TypesApi } from '../../api/types.api';
import { I18n } from '../../core/i18n/i18n.service';
import { connector, problem, TLS_KIND } from './connector.fixture';
import { ConnectorFormComponent } from './connector-form.component';

describe('ConnectorFormComponent', () => {
  let fixture: ComponentFixture<ConnectorFormComponent>;
  let api: Record<string, ReturnType<typeof vi.fn>>;
  let confirm: ConfirmationService;
  let toast: MessageService;
  const el = () => fixture.nativeElement as HTMLElement;
  const q = <T extends Element = HTMLElement>(sel: string) => el().querySelector<T>(sel);
  const settle = async () => {
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  };
  const type = async (sel: string, value: string) => {
    const input = q<HTMLInputElement>(sel)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    await fixture.whenStable();
  };
  const click = async (testId: string) => {
    const host = q(`[data-testid="${testId}"]`)!;
    (host.tagName === 'BUTTON' ? (host as HTMLButtonElement) : host.querySelector('button')!).click();
    await settle();
  };
  const submit = async () => {
    q<HTMLFormElement>('[data-testid="connector-form"]')!.dispatchEvent(new Event('submit'));
    await settle();
  };

  async function render(kind: ConnectorKind, instance: ConnectorInstance | null = null): Promise<void> {
    api = { create: vi.fn(), update: vi.fn(), delete: vi.fn(), test: vi.fn(), testKind: vi.fn() };
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        ConfirmationService,
        MessageService,
        { provide: ConnectorsApi, useValue: api },
        { provide: TypesApi, useValue: { list: () => Promise.resolve({ items: [] }) } },
        { provide: DirectoryApi, useValue: {} },
        { provide: MetaApi, useValue: { cron: () => Promise.resolve({ valid: true, error: null, next: [] }) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    confirm = TestBed.inject(ConfirmationService);
    toast = TestBed.inject(MessageService);
    fixture = TestBed.createComponent(ConnectorFormComponent);
    fixture.componentRef.setInput('kind', kind);
    fixture.componentRef.setInput('instance', instance);
    await settle();
  }

  describe('create', () => {
    it('derives the id from the name, validates and posts the full body', async () => {
      await render(TLS_KIND);
      const saved = vi.fn();
      fixture.componentInstance.saved.subscribe(saved);
      await submit();
      expect(api['create']).not.toHaveBeenCalled();
      expect(q('[data-testid="connector-form-error"]')!.textContent).toContain('Please correct the highlighted fields.');
      expect(q('[data-error-for="endpoints"]')!.textContent).toContain('This field is required.');

      await type('#cn-name', 'DMZ certificates');
      expect(q<HTMLInputElement>('#cn-id')!.value).toBe('dmz-certificates');
      await click('add-endpoints');
      await type('#cfg-endpoints-0-host', 'mail.example.ch');
      api['create'].mockResolvedValue(connector({ id: 'dmz-certificates' }));
      await submit();
      expect(api['create']).toHaveBeenCalledTimes(1);
      const body = api['create'].mock.calls[0][0];
      expect(body).toMatchObject({
        id: 'dmz-certificates',
        kind: 'conn_tls',
        name: 'DMZ certificates',
        enabled: true,
        mode: 'apply',
        schedule: '0 */6 * * *',
        stale_after_runs: 3,
        stale_guard_percent: 50,
        timeout_seconds: 600,
        match_rules: null,
        config: { endpoints: [{ host: 'mail.example.ch', port: 443 }], verify: true },
      });
      expect(body).not.toHaveProperty('secrets');
      expect(saved).toHaveBeenCalled();
    });

    it('sends entered secrets with the create request', async () => {
      await render(TLS_KIND);
      await type('#cn-name', 'Internal');
      await click('add-endpoints');
      await type('#cfg-endpoints-0-host', '10.0.0.5');
      const key = q<HTMLTextAreaElement>('#sec-client_key')!;
      key.value = '-----BEGIN PRIVATE KEY-----\nabc\n';
      key.dispatchEvent(new Event('input'));
      api['create'].mockResolvedValue(connector({ id: 'internal' }));
      await submit();
      expect(api['create'].mock.calls[0][0].secrets).toEqual({ client_key: '-----BEGIN PRIVATE KEY-----\nabc\n' });
    });

    it('maps 422 field errors of config, secrets and general fields', async () => {
      await render(TLS_KIND);
      await type('#cn-name', 'DMZ');
      await click('add-endpoints');
      await type('#cfg-endpoints-0-host', 'mail.example.ch');
      api['create'].mockRejectedValue(
        problem(422, {
          errors: [
            { field: 'config.endpoints.0.port', message: 'port not allowed' },
            { field: 'secrets.client_key', message: 'not a key' },
            { field: 'id', message: 'already taken' },
          ],
        }),
      );
      await submit();
      expect(q('[data-error-for="endpoints.0.port"]')!.textContent).toContain('port not allowed');
      expect(q('[data-secret="client_key"]')!.textContent).toContain('not a key');
      expect(el().textContent).toContain('already taken');
    });

    it('tests the connection of the unsaved configuration', async () => {
      await render(TLS_KIND);
      await click('add-endpoints');
      await type('#cfg-endpoints-0-host', 'mail.example.ch');
      api['testKind'].mockResolvedValue({ ok: true, message: 'Handshake OK', duration_ms: 42, details: [{ label: 'Subject', value: 'CN=mail' }] });
      await click('connector-test');
      expect(api['testKind']).toHaveBeenCalledWith('conn_tls', { config: { endpoints: [{ host: 'mail.example.ch', port: 443 }], verify: true } }, { silent: true });
      const result = q('[data-testid="connector-test-result"]')!;
      expect(result.textContent).toContain('Connection OK');
      expect(result.textContent).toContain('Handshake OK');
      expect(result.textContent).toContain('CN=mail');
    });

    it('edits match rules: customise, add and validate', async () => {
      await render(TLS_KIND);
      expect(q('[data-target="certificate"]')!.textContent).toContain('serial');
      await click('match-customise');
      await click('match-add-certificate');
      await type('#cn-name', 'X');
      await submit();
      expect(q('[data-target="certificate"]')!.textContent).toContain('Choose at least one field.');
      await click('match-reset');
      expect(q('[data-testid="match-customise"]')).not.toBeNull();
    });

    it('disables configuration when the module of the kind is off', async () => {
      await render({ ...TLS_KIND, available: false });
      expect(q('[data-testid="kind-unavailable"]')!.textContent).toContain('conn_tls');
    });
  });

  describe('edit', () => {
    it('reports when nothing changed', async () => {
      await render(TLS_KIND, connector());
      const add = vi.spyOn(toast, 'add');
      await submit();
      expect(api['update']).not.toHaveBeenCalled();
      expect(add).toHaveBeenCalledWith(expect.objectContaining({ severity: 'info', summary: 'Nothing changed.' }));
    });

    it('patches only the changed settings with If-Match', async () => {
      await render(TLS_KIND, connector());
      await type('#cn-name', 'DMZ certs');
      api['update'].mockResolvedValue(connector({ name: 'DMZ certs', version: 4 }));
      await submit();
      expect(api['update']).toHaveBeenCalledWith('tls-dmz', 3, { name: 'DMZ certs' }, { silent: true });
    });

    it('sends the whole config once it was edited, and cleared secrets as null', async () => {
      await render(TLS_KIND, connector({ secrets_set: ['client_key'] }));
      expect(q('[data-secret="client_key"]')!.textContent).toContain('Stored');
      await type('#cfg-endpoints-0-host', 'smtp.example.ch');
      await click('secret-clear-client_key');
      api['update'].mockResolvedValue(connector());
      await submit();
      expect(api['update'].mock.calls[0][2]).toEqual({
        config: { endpoints: [{ host: 'smtp.example.ch', port: 443 }], verify: true },
        secrets: { client_key: null },
      });
    });

    it('asks to reload after a version conflict', async () => {
      await render(TLS_KIND, connector());
      await type('#cn-name', 'Renamed');
      api['update'].mockRejectedValue(problem(409));
      const reload = vi.fn();
      fixture.componentInstance.reloadRequested.subscribe(reload);
      vi.spyOn(confirm, 'confirm').mockImplementation((c: Confirmation) => {
        c.accept?.();
        return confirm;
      });
      await submit();
      expect(reload).toHaveBeenCalled();
    });

    it('tests the stored connector with only the changed config', async () => {
      await render(TLS_KIND, connector());
      api['test'].mockResolvedValue({ ok: false, message: 'Connection refused', duration_ms: 3, details: [] });
      await click('connector-test');
      expect(api['test']).toHaveBeenCalledWith('tls-dmz', {}, { silent: true });
      expect(q('[data-testid="connector-test-result"]')!.textContent).toContain('Connection failed');
    });

    it('deletes after confirmation', async () => {
      await render(TLS_KIND, connector());
      api['delete'].mockResolvedValue(undefined);
      const deleted = vi.fn();
      fixture.componentInstance.deleted.subscribe(deleted);
      let message = '';
      vi.spyOn(confirm, 'confirm').mockImplementation((c: Confirmation) => {
        message = c.message ?? '';
        void c.accept?.();
        return confirm;
      });
      await click('connector-delete');
      expect(message).toContain('DMZ certificates');
      expect(api['delete']).toHaveBeenCalledWith('tls-dmz');
      expect(deleted).toHaveBeenCalledWith('tls-dmz');
    });
  });
});
