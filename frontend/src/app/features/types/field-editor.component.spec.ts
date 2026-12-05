import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { providePrimeNG } from 'primeng/config';
import { FieldType } from '../../api/models';
import { I18n } from '../../core/i18n/i18n.service';
import { FieldEditorComponent } from './field-editor.component';
import { FieldDraft } from './type-model';

describe('FieldEditorComponent', () => {
  let fixture: ComponentFixture<FieldEditorComponent>;
  const el = () => fixture.nativeElement as HTMLElement;
  const q = (sel: string) => el().querySelector<HTMLElement>(sel);

  async function open(type: FieldType, extra: Partial<FieldDraft['def']> = {}): Promise<void> {
    fixture = TestBed.createComponent(FieldEditorComponent);
    fixture.componentRef.setInput('initial', { name: 'f', def: { type, ...extra } });
    await fixture.whenStable();
  }

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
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

  it('explains that AI exclusion, source of truth and notifications are used by later modules', async () => {
    await open('date');
    expect(q('[data-testid="fe-ai-hint"]')!.textContent).toContain('later module');
    expect(q('[data-testid="fe-sot-hint"]')!.textContent).toContain('later module');
    expect(q('[data-testid="fe-notify-hint"]')!.textContent).toContain('later module');
    // The hint is part of the checkbox label, so screen readers announce it with the option.
    expect(q('label[for="fe-ai"]')!.textContent).toContain('later module');
    expect(q('#fe-notify')!.getAttribute('aria-describedby')).toBe('fe-notify-help');
  });

  it('shows the notification hint only for date fields', async () => {
    await open('string');
    expect(q('[data-testid="fe-notify-hint"]')).toBeNull();
  });
});
