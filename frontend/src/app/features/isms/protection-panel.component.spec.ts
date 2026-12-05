import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { IsmsApi } from '../../api/isms.api';
import { CIA, IsmsChangeRequest, Protection, ProtectionSaveResult, ProtectionWrite } from '../../api/models';
import { Session } from '../../core/auth/session.service';
import { I18n } from '../../core/i18n/i18n.service';
import { changeRequest } from './change-request.fixture';
import { ProtectionPanelComponent } from './protection-panel.component';

const LEVELS = [
  { value: 1, key: 'low' as const, label: 'Low' },
  { value: 2, key: 'medium' as const, label: 'Medium' },
  { value: 3, key: 'high' as const, label: 'High' },
  { value: 4, key: 'very_high' as const, label: 'Very high' },
];

function protection(effective: CIA, pending: IsmsChangeRequest | null = null): Protection {
  return {
    asset_id: 'a1',
    is_primary: true,
    manual: effective,
    inherited: { confidentiality: null, integrity: null, availability: null, sources: [] },
    effective,
    override: false,
    justification: null,
    updated_at: null,
    updated_by: null,
    pending_request: pending,
  };
}

/** Protected members used by the template. */
interface Panel {
  draft: CIA;
  comment: string;
  save(): Promise<void>;
}

describe('ProtectionPanelComponent four-eyes', () => {
  let fixture: ComponentFixture<ProtectionPanelComponent>;
  let current: Protection;
  const me = signal<{ id: string } | null>({ id: 'alice' });
  const perms = signal(new Set(['isms:read', 'isms:write']));
  const setProtection = vi.fn<(id: string, body: ProtectionWrite, opts?: unknown) => Promise<ProtectionSaveResult>>();
  const withdraw = vi.fn();
  const toast = { add: vi.fn() };
  const el = () => fixture.nativeElement as HTMLElement;
  const q = (sel: string) => el().querySelector<HTMLElement>(sel);

  async function render(p: Protection): Promise<void> {
    current = p;
    fixture = TestBed.createComponent(ProtectionPanelComponent);
    fixture.componentRef.setInput('assetId', 'a1');
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  }

  beforeEach(() => {
    me.set({ id: 'alice' });
    perms.set(new Set(['isms:read', 'isms:write']));
    setProtection.mockReset();
    withdraw.mockReset();
    toast.add.mockReset();
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        { provide: MessageService, useValue: toast },
        ConfirmationService,
        {
          provide: IsmsApi,
          useValue: {
            scale: () => Promise.resolve({ levels: LEVELS }),
            protection: () => Promise.resolve(current),
            setProtection,
            withdraw,
          },
        },
        { provide: Session, useValue: { me, has: (...p: string[]) => p.every((x) => perms().has(x)) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
  });

  it('shows the pending request with requester, date and requested values; the requester may withdraw', async () => {
    await render(protection({ confidentiality: 4, integrity: 2, availability: 3 }, changeRequest()));
    const banner = q('[data-testid="pending-request"]')!;
    expect(banner.textContent).toContain('Change awaiting approval');
    expect(banner.textContent).toContain('Alice requested this change on');
    expect(banner.querySelector('[data-testid="change-request-values"]')!.textContent).toMatch(/Very high\s*Medium\s*lowered/);
    expect(banner.querySelector('[data-testid="change-request-comment"]')!.textContent).toBe('No longer contains salary data');
    expect(banner.querySelector('[data-testid="request-withdraw"]')).not.toBeNull();
    expect(banner.textContent).toContain('You requested this change');
  });

  it('offers no withdraw to other people', async () => {
    me.set({ id: 'bob' });
    perms.set(new Set(['isms:read', 'isms:write', 'isms:approve']));
    await render(protection({ confidentiality: 4, integrity: 2, availability: 3 }, changeRequest()));
    expect(q('[data-testid="pending-request"]')).not.toBeNull();
    expect(q('[data-testid="request-withdraw"]')).toBeNull();
    expect(q('[data-testid="pending-request"] a[href="/isms/approvals"]')).not.toBeNull();
  });

  it('a 202 keeps the values and tells the user the change awaits a second person', async () => {
    await render(protection({ confidentiality: 4, integrity: 2, availability: 3 }));
    q('[data-testid="protection-edit"] button')!.click();
    await fixture.whenStable();
    expect(q('[data-testid="crown-jewel-hint"]')).not.toBeNull();

    const panel = fixture.componentInstance as unknown as Panel;
    panel.draft = { confidentiality: 2, integrity: 2, availability: 3 };
    panel.comment = ' Salary data moved out ';
    setProtection.mockResolvedValue({ kind: 'requested', request: changeRequest() });
    await panel.save();
    await fixture.whenStable();

    expect(setProtection).toHaveBeenCalledWith('a1', {
      confidentiality: 2,
      integrity: 2,
      availability: 3,
      override: false,
      justification: null,
      comment: 'Salary data moved out',
    }, { silent: true });
    expect(toast.add).toHaveBeenCalledWith(expect.objectContaining({ severity: 'info', summary: 'Change submitted for approval' }));
    expect(q('[data-testid="protection-form"]')).toBeNull();
    expect(q('[data-testid="pending-request"]')).not.toBeNull();
    // Still the old effective value.
    expect(q('table.cia tbody tr')!.textContent).toContain('Very high');
  });

  it('a 200 applies the values directly', async () => {
    await render(protection({ confidentiality: 2, integrity: 2, availability: 2 }));
    q('[data-testid="protection-edit"] button')!.click();
    await fixture.whenStable();
    expect(q('[data-testid="crown-jewel-hint"]')).toBeNull();
    const panel = fixture.componentInstance as unknown as Panel;
    panel.draft = { confidentiality: 3, integrity: 2, availability: 2 };
    setProtection.mockResolvedValue({ kind: 'applied', protection: protection({ confidentiality: 3, integrity: 2, availability: 2 }) });
    await panel.save();
    await fixture.whenStable();
    expect(toast.add).toHaveBeenCalledWith(expect.objectContaining({ severity: 'success' }));
    expect(q('[data-testid="pending-request"]')).toBeNull();
    expect(q('table.cia tbody tr')!.textContent).toContain('High');
  });
});
