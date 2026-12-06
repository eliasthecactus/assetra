import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { providePrimeNG } from 'primeng/config';
import { SchemaNode } from '../api/models';
import { I18n } from '../core/i18n/i18n.service';
import { SecretFieldsComponent } from './secret-fields.component';
import { SecretsModel } from './secrets';

const SCHEMA: SchemaNode = {
  type: 'object',
  required: ['token'],
  properties: {
    token: { type: 'string', format: 'password', writeOnly: true, title: 'API token', minLength: 8 },
    client_key: { type: 'string', format: 'pem', writeOnly: true, description: 'PEM private key' },
    proxy_password: { type: 'string', format: 'password', writeOnly: true },
  },
};

describe('SecretsModel', () => {
  it('create: nothing stored, required secrets must be entered, only entered values are sent', () => {
    const m = new SecretsModel(SCHEMA);
    expect(m.entries.map((e) => [e.key, e.required, e.stored, e.multiline])).toEqual([
      ['token', true, false, false],
      ['client_key', false, false, true],
      ['proxy_password', false, false, false],
    ]);
    expect(m.entries.every((e) => m.mode(e.key) === 'set')).toBe(true);
    expect(m.validate()).toBe(false);
    expect(m.errors()).toEqual({ token: { key: 'required' } });
    m.setValue('token', 'short');
    expect(m.errors()).toEqual({ token: { key: 'minLength', params: { n: 8 } } });
    m.setValue('token', 'long-enough-token');
    expect(m.validate()).toBe(true);
    expect(m.value()).toEqual({ token: 'long-enough-token' });
    expect(m.newValues()).toEqual({ token: 'long-enough-token' });
    expect(m.dirty()).toBe(true);
  });

  it('edit: stored secrets are kept (omitted) until replaced or cleared', () => {
    const m = new SecretsModel(SCHEMA, ['token', 'proxy_password']);
    expect(m.mode('token')).toBe('keep');
    expect(m.mode('client_key')).toBe('set');
    expect(m.value()).toEqual({});
    expect(m.dirty()).toBe(false);
    expect(m.validate()).toBe(true);

    // Replace: an empty replacement is an error, a value is sent.
    m.replace('token');
    expect(m.mode('token')).toBe('set');
    expect(m.validate()).toBe(false);
    m.setValue('token', 'new-token-value');
    expect(m.value()).toEqual({ token: 'new-token-value' });

    // Clear sends null; Undo goes back to keep.
    m.clear('proxy_password');
    expect(m.value()).toEqual({ token: 'new-token-value', proxy_password: null });
    expect(m.newValues()).toEqual({ token: 'new-token-value' });
    m.keep('proxy_password');
    m.keep('token');
    expect(m.value()).toEqual({});
  });

  it('never clears a required secret or one that is not stored', () => {
    const m = new SecretsModel(SCHEMA, ['token']);
    m.clear('token');
    expect(m.mode('token')).toBe('keep');
    m.clear('client_key');
    expect(m.mode('client_key')).toBe('set');
  });

  it('maps secrets.<name> server errors and returns the rest', () => {
    const m = new SecretsModel(SCHEMA, ['token']);
    const rest = m.applyServerErrors([
      { field: 'secrets.token', message: 'rejected by the server' },
      { field: 'secrets.unknown', message: 'unknown secret' },
      { field: 'config.endpoints', message: 'other' },
    ]);
    expect(m.serverErrors()).toEqual({ token: 'rejected by the server', '': 'unknown: unknown secret' });
    expect(rest).toEqual([{ field: 'config.endpoints', message: 'other' }]);
    m.setValue('token', 'abcdefghij');
    expect(m.serverErrors()['token']).toBeUndefined();
    m.reset();
    expect(m.serverErrors()).toEqual({});
    expect(m.mode('token')).toBe('keep');
  });

  it('handles kinds without secrets', () => {
    const m = new SecretsModel(null);
    expect(m.entries).toEqual([]);
    expect(m.validate()).toBe(true);
    expect(m.value()).toEqual({});
  });
});

describe('SecretFieldsComponent', () => {
  let fixture: ComponentFixture<SecretFieldsComponent>;
  const el = () => fixture.nativeElement as HTMLElement;
  const field = (key: string) => el().querySelector<HTMLElement>(`[data-secret="${key}"]`)!;
  const click = async (testId: string) => {
    el().querySelector<HTMLButtonElement>(`[data-testid="${testId}"] button`)!.click();
    await fixture.whenStable();
  };

  async function render(model: SecretsModel): Promise<void> {
    TestBed.configureTestingModule({ providers: [provideZonelessChangeDetection(), providePrimeNG({ theme: 'none' })] });
    TestBed.inject(I18n).setLang('en');
    fixture = TestBed.createComponent(SecretFieldsComponent);
    fixture.componentRef.setInput('model', model);
    fixture.componentRef.setInput('idPrefix', 'sec-');
    await fixture.whenStable();
  }

  it('renders empty write-only inputs on create (password and PEM)', async () => {
    await render(new SecretsModel(SCHEMA));
    const token = el().querySelector<HTMLInputElement>('#sec-token')!;
    expect(token.type).toBe('password');
    expect(token.autocomplete).toBe('new-password');
    expect(token.value).toBe('');
    expect(el().querySelector('#sec-client_key')!.tagName).toBe('TEXTAREA');
    expect(el().querySelector('[data-testid^="secret-replace-"]')).toBeNull();
  });

  it('shows stored secrets with Replace and Clear, never their value', async () => {
    const model = new SecretsModel(SCHEMA, ['token', 'proxy_password']);
    await render(model);
    expect(field('token').dataset['mode']).toBe('keep');
    expect(field('token').textContent).toContain('Stored');
    expect(el().querySelector('#sec-token')).toBeNull();
    // Required secrets cannot be cleared.
    expect(el().querySelector('[data-testid="secret-clear-token"]')).toBeNull();

    await click('secret-replace-token');
    expect(field('token').dataset['mode']).toBe('set');
    const input = el().querySelector<HTMLInputElement>('#sec-token')!;
    input.value = 'replacement-token';
    input.dispatchEvent(new Event('input'));
    await fixture.whenStable();
    expect(model.value()).toEqual({ token: 'replacement-token' });

    await click('secret-clear-proxy_password');
    expect(field('proxy_password').textContent).toContain('Will be cleared');
    expect(model.value()).toEqual({ token: 'replacement-token', proxy_password: null });
    await click('secret-undo-proxy_password');
    await click('secret-keep-token');
    expect(model.value()).toEqual({});
  });

  it('shows validation errors after submit', async () => {
    const model = new SecretsModel(SCHEMA);
    await render(model);
    expect(field('token').querySelector('.error-text')).toBeNull();
    model.validate();
    await fixture.whenStable();
    expect(field('token').querySelector('.error-text')!.textContent).toContain('This field is required.');
  });
});
