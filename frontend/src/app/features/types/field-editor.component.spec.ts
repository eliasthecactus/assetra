import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { providePrimeNG } from 'primeng/config';
import { ConnectorsApi } from '../../api/connectors.api';
import { FieldType } from '../../api/models';
import { I18n } from '../../core/i18n/i18n.service';
import { connector, TLS_KIND } from '../connectors/connector.fixture';
import { FieldEditorComponent } from './field-editor.component';
import { FieldDraft } from './type-model';

describe('FieldEditorComponent', () => {
  let fixture: ComponentFixture<FieldEditorComponent>;
  const el = () => fixture.nativeElement as HTMLElement;
  const q = (sel: string) => el().querySelector<HTMLElement>(sel);
  let connectorsApi: { kinds: ReturnType<typeof vi.fn>; list: ReturnType<typeof vi.fn> };

  interface SotView {
    sotOptions(): { value: string; label: string }[];
    setSourceOfTruth(value: string | null): void;
  }
  const view = () => fixture.componentInstance as unknown as SotView;

  async function settle(): Promise<void> {
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  }

  async function applied(): Promise<unknown> {
    const done = vi.fn();
    fixture.componentInstance.done.subscribe(done);
    q('[data-testid="field-apply"] button')!.click();
    await fixture.whenStable();
    return done.mock.calls[0]?.[0];
  }

  async function open(type: FieldType, extra: Partial<FieldDraft['def']> = {}): Promise<void> {
    fixture = TestBed.createComponent(FieldEditorComponent);
    fixture.componentRef.setInput('initial', { name: 'f', def: { type, ...extra } });
    await settle();
  }

  beforeEach(() => {
    connectorsApi = {
      kinds: vi.fn().mockResolvedValue({ items: [TLS_KIND] }),
      list: vi.fn().mockResolvedValue({ items: [connector({ id: 'tls-dmz', name: 'DMZ certificates' })] }),
    };
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        { provide: ConnectorsApi, useValue: connectorsApi },
      ],
    });
    TestBed.inject(I18n).setLang('en');
  });

  it.each<FieldType>(['int', 'decimal'])('offers minimum and maximum for %s fields', async (type) => {
    await open(type);
    expect(q('#fe-min')).not.toBeNull();
    expect(q('#fe-max')).not.toBeNull();
  });

  it.each<FieldType>(['money', 'string', 'date', 'enum'])('does not offer minimum and maximum for %s fields', async (type) => {
    await open(type, { values: ['a'] });
    expect(q('#fe-min')).toBeNull();
    expect(q('#fe-max')).toBeNull();
  });

  it('drops a stored min/max of a money field when applied', async () => {
    await open('money', { min: 1, max: 5 });
    const done = vi.fn();
    fixture.componentInstance.done.subscribe(done);
    q('[data-testid="field-apply"] button')!.click();
    await fixture.whenStable();
    expect(done).toHaveBeenCalledWith({ name: 'f', def: { type: 'money', sensitivity: 'internal' } });
  });

  it('explains that AI exclusion and notifications are used by later modules', async () => {
    await open('date');
    expect(q('[data-testid="fe-ai-hint"]')!.textContent).toContain('later module');
    expect(q('[data-testid="fe-notify-hint"]')!.textContent).toContain('later module');
    // The hint is part of the checkbox label, so screen readers announce it with the option.
    expect(q('label[for="fe-ai"]')!.textContent).toContain('later module');
    expect(q('#fe-notify')!.getAttribute('aria-describedby')).toBe('fe-notify-help');
  });

  it('shows the notification hint only for date fields', async () => {
    await open('string');
    expect(q('[data-testid="fe-notify-hint"]')).toBeNull();
  });

  describe('source of truth', () => {
    it('offers unset, manual, the connector kinds and the connector instances', async () => {
      await open('string');
      expect(connectorsApi.kinds).toHaveBeenCalledWith(true, { silent: true });
      expect(connectorsApi.list).toHaveBeenCalledWith({}, { silent: true });
      expect(view().sotOptions().map((o) => o.value)).toEqual(['', 'manual', 'kind:conn_tls', 'connector:tls-dmz']);
      const labels = view().sotOptions().map((o) => o.label);
      expect(labels[2]).toContain('TLS certificates');
      expect(labels[3]).toContain('DMZ certificates');
    });

    it('explains the default semantics when unset and omits the value on apply', async () => {
      await open('string');
      const hint = q('[data-testid="fe-sot-hint"]')!.textContent!;
      expect(hint).toContain('connectors overwrite manual values unless the field is locked');
      expect(hint).toContain('currently holds the value keeps it');
      expect(q('[data-testid="fe-sot-warning"]')).toBeNull();
      const result = (await applied()) as { def: Record<string, unknown> };
      expect('source_of_truth' in result.def).toBe(false);
    });

    it.each([
      ['manual', 'No connector writes this field'],
      ['kind:conn_tls', 'Only connectors of this kind'],
      ['connector:tls-dmz', 'Only this connector'],
    ])('stores %s and explains it', async (value, help) => {
      await open('string');
      view().setSourceOfTruth(value);
      await fixture.whenStable();
      expect(q('[data-testid="fe-sot-hint"]')!.textContent).toContain(help);
      const result = (await applied()) as { def: Record<string, unknown> };
      expect(result.def['source_of_truth']).toBe(value);
    });

    it('clears the value when unset is chosen again', async () => {
      await open('string', { source_of_truth: 'manual' });
      view().setSourceOfTruth('');
      await fixture.whenStable();
      const result = (await applied()) as { def: Record<string, unknown> };
      expect('source_of_truth' in result.def).toBe(false);
    });

    it('keeps an unknown instance selectable and warns about it', async () => {
      await open('string', { source_of_truth: 'connector:gone' });
      expect(view().sotOptions().map((o) => o.value)).toContain('connector:gone');
      expect(q('[data-testid="fe-sot-warning"]')!.textContent).toContain('connector:gone');
    });

    it('warns that a value with an invalid syntax is treated as manual', async () => {
      await open('string', { source_of_truth: 'ldap' });
      expect(q('[data-testid="fe-sot-warning"]')!.textContent).toContain('"ldap"');
      expect(q('[data-testid="fe-sot-hint"]')!.textContent).toContain('No connector writes this field');
    });

    it('falls back to unset and manual without connectors:read and does not warn about stored values', async () => {
      connectorsApi.kinds.mockRejectedValue(new Error('403'));
      connectorsApi.list.mockRejectedValue(new Error('403'));
      await open('string', { source_of_truth: 'kind:conn_tls' });
      expect(view().sotOptions().map((o) => o.value)).toEqual(['', 'manual', 'kind:conn_tls']);
      expect(q('[data-testid="fe-sot-warning"]')).toBeNull();
    });
  });
});
