import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormArray } from '@angular/forms';
import { providePrimeNG } from 'primeng/config';
import { MetaApi } from '../api/auth.api';
import { SchemaNode } from '../api/models';
import { I18n } from '../core/i18n/i18n.service';
import { SchemaFormModel } from './json-schema';
import { SchemaFormComponent } from './schema-form.component';

const SCHEMA: SchemaNode = {
  type: 'object',
  required: ['endpoints', 'mode'],
  properties: {
    endpoints: {
      type: 'array',
      title: 'Endpoints',
      minItems: 1,
      maxItems: 2,
      description: 'Hosts to connect to',
      items: {
        type: 'object',
        required: ['host'],
        properties: {
          host: { type: 'string', format: 'host', title: 'Host', examples: ['mail.example.ch'] },
          port: { type: 'integer', minimum: 1, maximum: 65535, default: 443, title: 'Port' },
        },
      },
    },
    mode: { type: 'string', enum: ['fast', 'full'], 'x-assetra-enum-labels': { fast: 'Fast scan', full: 'Full scan' }, default: 'fast' },
    protocols: { type: 'array', title: 'Protocols', items: { type: 'string', enum: ['tls1.2', 'tls1.3'] } },
    dns_servers: { type: 'array', title: 'DNS servers', items: { type: 'string', format: 'ip' }, uniqueItems: true },
    notes: { type: 'string', format: 'textarea' },
    ca_bundle: { type: 'string', format: 'pem', 'x-assetra-group': 'Trust' },
    verify: { type: 'boolean', default: true, title: 'Verify chain', 'x-assetra-group': 'Trust' },
    schedule_hint: { type: 'string', format: 'cron' },
    zone: { type: 'string', format: 'timezone' },
    ratio: { type: 'number', minimum: 0, maximum: 1 },
    timeout: { type: 'integer', minimum: 1, maximum: 60, default: 10, title: 'Timeout', 'x-assetra-advanced': true },
  },
};

describe('SchemaFormComponent', () => {
  let fixture: ComponentFixture<SchemaFormComponent>;
  let model: SchemaFormModel;
  const el = () => fixture.nativeElement as HTMLElement;
  const q = <T extends Element = HTMLElement>(sel: string) => el().querySelector<T>(sel);
  const errorFor = (path: string) => q(`[data-error-for="${path}"]`)?.textContent?.trim() ?? null;
  const type = async (sel: string, value: string) => {
    const input = q<HTMLInputElement>(sel)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new Event('blur'));
    await fixture.whenStable();
  };

  async function render(m: SchemaFormModel): Promise<void> {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        providePrimeNG({ theme: 'none' }),
        { provide: MetaApi, useValue: { cron: () => Promise.resolve({ valid: true, error: null, next: [] }) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    model = m;
    fixture = TestBed.createComponent(SchemaFormComponent);
    fixture.componentRef.setInput('model', m);
    fixture.componentRef.setInput('idPrefix', 'cfg-');
    await fixture.whenStable();
  }

  it('renders an editor per keyword and format', async () => {
    await render(new SchemaFormModel(SCHEMA));
    // Enum with labels → select; enum array → multiselect; scalar array → list with add.
    expect(q('[data-path="mode"] p-select')).not.toBeNull();
    expect(q('[data-path="protocols"] p-multiselect')).not.toBeNull();
    expect(q('[data-testid="add-dns_servers"]')).not.toBeNull();
    expect(q<HTMLTextAreaElement>('#cfg-notes')!.tagName).toBe('TEXTAREA');
    expect(q<HTMLTextAreaElement>('#cfg-ca_bundle')!.classList).toContain('mono');
    expect(q('[data-path="verify"] p-checkbox')).not.toBeNull();
    expect(q('[data-path="schedule_hint"] app-schedule-editor')).not.toBeNull();
    expect(q('[data-path="zone"] p-select')).not.toBeNull();
    const ratio = q<HTMLInputElement>('#cfg-ratio')!;
    expect(ratio.type).toBe('number');
    expect(ratio.getAttribute('step')).toBe('any');
    expect(ratio.getAttribute('max')).toBe('1');
    // Description as help text, required marker on the label.
    expect(q('[data-path="endpoints"]')!.textContent).toContain('Hosts to connect to');
    expect(q('[data-path="endpoints"] legend')!.classList).toContain('required');
  });

  it('places x-assetra-group fields in a fieldset and x-assetra-advanced ones in a collapsed section', async () => {
    await render(new SchemaFormModel(SCHEMA));
    const legends = [...el().querySelectorAll('fieldset.group > legend')].map((l) => l.textContent?.trim());
    expect(legends).toContain('Trust');
    const details = q<HTMLDetailsElement>('details.advanced')!;
    expect(details.open).toBe(false);
    expect(details.querySelector('summary')!.textContent).toContain('Advanced settings');
    expect(details.querySelector('#cfg-timeout')).not.toBeNull();
  });

  it('adds and removes repeatable groups with defaults and examples as placeholder', async () => {
    await render(new SchemaFormModel(SCHEMA));
    q<HTMLButtonElement>('[data-testid="add-endpoints"] button')!.click();
    await fixture.whenStable();
    const host = q<HTMLInputElement>('#cfg-endpoints-0-host')!;
    expect(host.placeholder).toBe('mail.example.ch');
    expect(q<HTMLInputElement>('#cfg-endpoints-0-port')!.value).toBe('443');
    q<HTMLButtonElement>('[data-testid="add-endpoints"] button')!.click();
    await fixture.whenStable();
    expect((model.control('endpoints') as FormArray).length).toBe(2);
    // maxItems reached: the add button is disabled.
    expect(q<HTMLButtonElement>('[data-testid="add-endpoints"] button')!.disabled).toBe(true);
    q<HTMLButtonElement>('[data-testid="remove-endpoints.0"] button')!.click();
    await fixture.whenStable();
    expect((model.control('endpoints') as FormArray).length).toBe(1);
  });

  it('shows client errors once touched or submitted', async () => {
    await render(new SchemaFormModel(SCHEMA));
    expect(errorFor('endpoints')).toBeNull();
    model.validate();
    await fixture.whenStable();
    expect(errorFor('endpoints')).toBe('This field is required.');

    q<HTMLButtonElement>('[data-testid="add-endpoints"] button')!.click();
    await fixture.whenStable();
    await type('#cfg-endpoints-0-host', 'not a host');
    expect(errorFor('endpoints.0.host')).toBe('Enter a valid host name or IP address.');
    await type('#cfg-endpoints-0-port', '70000');
    expect(errorFor('endpoints.0.port')).toBe('The value must be at most 65535.');
    await type('#cfg-ratio', '2');
    expect(errorFor('ratio')).toBe('The value must be at most 1.');
    await type('#cfg-endpoints-0-host', 'mail.example.ch');
    await type('#cfg-endpoints-0-port', '993');
    await type('#cfg-ratio', '0.5');
    expect(model.validate()).toBe(true);
    expect(model.value()).toMatchObject({ endpoints: [{ host: 'mail.example.ch', port: 993 }], mode: 'fast', ratio: 0.5, verify: true, timeout: 10 });
  });

  it('shows server errors at their path and unknown paths at the form root', async () => {
    await render(new SchemaFormModel(SCHEMA, { endpoints: [{ host: 'a.example.ch', port: 443 }], mode: 'fast' }, false));
    model.applyServerErrors(
      [
        { field: 'config.endpoints.0.port', message: 'port is closed' },
        { field: 'config.legacy', message: 'unknown key' },
      ],
      'config',
    );
    await fixture.whenStable();
    expect(errorFor('endpoints.0.port')).toBe('port is closed');
    expect(el().textContent).toContain('legacy: unknown key');
  });

  it('says when a kind needs no configuration', async () => {
    await render(new SchemaFormModel({ type: 'object', properties: {} }));
    expect(el().textContent).toContain('This kind needs no configuration.');
  });
});
