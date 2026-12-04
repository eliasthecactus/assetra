import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { providePrimeNG } from 'primeng/config';
import { EffectiveField, FieldType } from '../api/models';
import { I18n } from '../core/i18n/i18n.service';
import { AttributesForm, buildAttributesForm } from './attributes-form';
import { DynamicFormComponent } from './dynamic-form.component';

const field = (name: string, type: FieldType, extra: Partial<EffectiveField> = {}): EffectiveField => ({
  name,
  type,
  inherited_from: 'thing',
  custom: false,
  ...extra,
});

/** One field per field type of the contract, plus a `many` list and groups. */
const FIELDS: EffectiveField[] = [
  field('hostname', 'string', { required: true, label: 'Host name', help: 'Short name' }),
  field('notes', 'text'),
  field('cores', 'int', { min: 1, max: 64 }),
  field('load', 'decimal'),
  field('managed', 'bool'),
  field('purchased', 'date', { group: 'Lifecycle' }),
  field('seen_at', 'datetime', { group: 'Lifecycle' }),
  field('os', 'enum', { values: ['Linux', 'Windows'] }),
  field('roles', 'multi_enum', { values: ['web', 'db'] }),
  field('address', 'ip', { group: 'Network' }),
  field('subnet', 'cidr', { group: 'Network' }),
  field('mac', 'mac', { group: 'Network' }),
  field('dns', 'fqdn', { group: 'Network' }),
  field('homepage', 'url'),
  field('contact', 'email'),
  field('firmware', 'semver'),
  field('price', 'money'),
  field('runs_on', 'asset_ref', { ref_type: 'server' }),
  field('admin', 'principal_ref'),
  field('password_ref', 'secret_ref', { sensitivity: 'confidential' }),
  field('allowed_sources', 'cidr', { many: true, group: 'Network' }),
];

describe('DynamicFormComponent', () => {
  let fixture: ComponentFixture<DynamicFormComponent>;
  let form: AttributesForm;
  let el: HTMLElement;

  async function render(values: Record<string, unknown> = {}, opts: { redacted?: string[] } = {}): Promise<void> {
    form = buildAttributesForm(FIELDS, values, opts);
    fixture.componentRef.setInput('fields', FIELDS);
    fixture.componentRef.setInput('form', form);
    fixture.componentRef.setInput('redacted', opts.redacted ?? []);
    await fixture.whenStable();
    el = fixture.nativeElement as HTMLElement;
  }

  const q = <T extends Element = HTMLElement>(sel: string) => el.querySelector<T & HTMLElement>(sel);
  const fieldBox = (name: string) => q(`[data-field="${name}"]`)!;

  function type(sel: string, value: string): void {
    const input = q<HTMLInputElement>(sel)!;
    input.value = value;
    input.dispatchEvent(new Event('input'));
  }

  beforeEach(async () => {
    localStorage.setItem('assetra.lang', 'en');
    await TestBed.configureTestingModule({
      imports: [DynamicFormComponent],
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
      ],
    }).compileComponents();
    TestBed.inject(I18n).setLang('en');
    fixture = TestBed.createComponent(DynamicFormComponent);
  });

  afterEach(() => TestBed.inject(HttpTestingController).verify({ ignoreCancelled: true }));

  it('renders a suitable editor for every field type', async () => {
    await render();
    expect(q<HTMLInputElement>('input#attr-hostname')!.type).toBe('text');
    expect(q('textarea#attr-notes')).not.toBeNull();
    expect(q<HTMLInputElement>('input#attr-cores')!.type).toBe('number');
    expect(q<HTMLInputElement>('input#attr-cores')!.getAttribute('step')).toBe('1');
    expect(q<HTMLInputElement>('input#attr-cores')!.getAttribute('min')).toBe('1');
    expect(q<HTMLInputElement>('input#attr-load')!.getAttribute('step')).toBe('any');
    expect(fieldBox('managed').querySelector('p-checkbox')).not.toBeNull();
    expect(q<HTMLInputElement>('input#attr-purchased')!.type).toBe('date');
    expect(q<HTMLInputElement>('input#attr-seen_at')!.type).toBe('datetime-local');
    expect(fieldBox('os').querySelector('p-select')).not.toBeNull();
    expect(fieldBox('roles').querySelector('p-multiselect')).not.toBeNull();
    for (const name of ['address', 'subnet', 'mac', 'dns', 'firmware', 'password_ref']) {
      const input = q<HTMLInputElement>(`input#attr-${name}`)!;
      expect(input.type, name).toBe('text');
      expect(input.classList.contains('mono'), name).toBe(true);
    }
    expect(q<HTMLInputElement>('input#attr-homepage')!.type).toBe('url');
    expect(q<HTMLInputElement>('input#attr-contact')!.type).toBe('email');
    expect(q('input#attr-price')).not.toBeNull();
    expect(q('input#attr-price-currency')).not.toBeNull();
    expect(fieldBox('runs_on').querySelector('p-autocomplete')).not.toBeNull();
    expect(fieldBox('admin').querySelector('p-autocomplete')).not.toBeNull();
    expect(fieldBox('allowed_sources').querySelector('app-field-list-input')).not.toBeNull();
  });

  it('renders groups as fieldsets with legends, labels, help and required markers', async () => {
    await render();
    const legends = [...el.querySelectorAll('fieldset > legend')].map((l) => l.textContent!.trim());
    expect(legends).toEqual(['Details', 'Lifecycle', 'Network']);
    const label = q<HTMLLabelElement>('label[for="attr-hostname"]')!;
    expect(label.textContent!.trim()).toBe('Host name');
    expect(label.classList.contains('required')).toBe(true);
    expect(q('#attr-hostname-help')!.textContent).toContain('Short name');
    expect(q('label[for="attr-runs_on"]')!.textContent!.trim()).toBe('Runs on');
  });

  it('writes typed values to the form in wire format', async () => {
    await render();
    type('input#attr-hostname', 'web01');
    type('input#attr-cores', '8');
    type('input#attr-load', '0.75');
    type('input#attr-purchased', '2026-01-31');
    type('input#attr-seen_at', '2026-01-31T10:15');
    type('input#attr-price', '1200.5');
    type('input#attr-price-currency', 'chf');
    expect(form.controls['hostname'].value).toBe('web01');
    expect(form.controls['cores'].value).toBe(8);
    expect(form.controls['load'].value).toBe(0.75);
    expect(form.controls['purchased'].value).toBe('2026-01-31');
    expect(form.controls['seen_at'].value).toBe(new Date('2026-01-31T10:15').toISOString().replace(/\.\d{3}Z$/, 'Z'));
    expect(form.controls['price'].value).toEqual({ amount: 1200.5, currency: 'CHF' });
    type('input#attr-cores', '');
    expect(form.controls['cores'].value).toBeNull();
  });

  it('shows stored values and edits list items', async () => {
    await render({ hostname: 'db01', allowed_sources: ['10.0.0.0/8'] });
    expect(q<HTMLInputElement>('input#attr-hostname')!.value).toBe('db01');
    expect(q<HTMLInputElement>('input#attr-allowed_sources-0')!.value).toBe('10.0.0.0/8');

    (q<HTMLButtonElement>('#attr-allowed_sources button') ?? q<HTMLButtonElement>('#attr-allowed_sources'))!.click();
    await fixture.whenStable();
    type('input#attr-allowed_sources-1', '192.168.0.0/24');
    expect(form.controls['allowed_sources'].value).toEqual(['10.0.0.0/8', '192.168.0.0/24']);
  });

  it('shows client validation errors after submit and on touched fields', async () => {
    await render({ address: 'not-an-ip' });
    expect(q('#attr-hostname-error')).toBeNull();
    fixture.componentRef.setInput('submitted', true);
    await fixture.whenStable();
    expect(q('#attr-hostname-error')!.textContent).toContain('This field is required.');
    expect(q('#attr-address-error')!.textContent).toContain('IPv4 or IPv6');
    expect(q('input#attr-hostname')!.getAttribute('aria-describedby')).toContain('attr-hostname-error');
    expect(q('input#attr-hostname')!.getAttribute('aria-invalid')).toBe('true');

    type('input#attr-hostname', 'ok');
    type('input#attr-address', '10.1.1.1');
    await fixture.whenStable();
    expect(q('#attr-hostname-error')).toBeNull();
    expect(q('#attr-address-error')).toBeNull();
  });

  it('shows server errors mapped by field name', async () => {
    await render({ hostname: 'web01' });
    fixture.componentRef.setInput('serverErrors', { hostname: 'already used by another asset' });
    await fixture.whenStable();
    expect(q('#attr-hostname-error')!.textContent).toContain('already used by another asset');
  });

  it('shows redacted fields read-only and keeps them out of the form value', async () => {
    await render({ password_ref: null }, { redacted: ['password_ref'] });
    expect(q('input#attr-password_ref')).toBeNull();
    expect(fieldBox('password_ref').textContent).toContain('Redacted');
    expect(form.controls['password_ref'].disabled).toBe(true);
    expect('password_ref' in form.value).toBe(false);
  });
});
