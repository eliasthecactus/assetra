import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { ChangeRequestQuery, IsmsApi } from '../../api/isms.api';
import { IsmsChangeRequest, Page } from '../../api/models';
import { TypesApi } from '../../api/types.api';
import { Session } from '../../core/auth/session.service';
import { I18n } from '../../core/i18n/i18n.service';
import { changeRequest } from './change-request.fixture';
import { IsmsApprovalsPage } from './isms-approvals.page';

const problem = (status: number, slug: string, detail: string) =>
  new HttpErrorResponse({
    status,
    error: { type: `https://assetra.dev/problems/${slug}`, title: slug, status, detail },
  });

/** Protected members used by the template. */
interface Approvals {
  decisionComment: string;
  openDecision(r: IsmsChangeRequest, kind: 'approve' | 'reject'): void;
  submitDecision(): Promise<void>;
  decision(): unknown;
  decisionError(): string | null;
  commentError(): string | null;
}

describe('IsmsApprovalsPage', () => {
  let fixture: ComponentFixture<IsmsApprovalsPage>;
  let page: Approvals;
  const own = changeRequest({ id: 'own', asset_name: 'Payroll' });
  const other = changeRequest({ id: 'other', asset_name: 'CRM', requested_by: 'carol', requested_by_name: 'Carol' });
  const me = signal<{ id: string } | null>({ id: 'alice' });
  const perms = signal(new Set(['isms:read', 'isms:write', 'isms:approve']));
  const changeRequests = vi.fn<(q: ChangeRequestQuery) => Promise<Page<IsmsChangeRequest>>>();
  const approve = vi.fn();
  const reject = vi.fn();
  const toast = { add: vi.fn() };
  const el = () => fixture.nativeElement as HTMLElement;
  const card = (id: string) => el().querySelector<HTMLElement>(`[data-testid="change-request-${id}"]`)!;
  const button = (c: HTMLElement, testId: string) => c.querySelector<HTMLButtonElement>(`[data-testid="${testId}"] button`);

  async function render(): Promise<void> {
    fixture = TestBed.createComponent(IsmsApprovalsPage);
    page = fixture.componentInstance as unknown as Approvals;
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  }

  beforeEach(() => {
    me.set({ id: 'alice' });
    perms.set(new Set(['isms:read', 'isms:write', 'isms:approve']));
    changeRequests.mockReset().mockResolvedValue({ items: [own, other], total: 2, next_cursor: null });
    approve.mockReset().mockResolvedValue({ ...other, status: 'approved' });
    reject.mockReset().mockResolvedValue({ ...other, status: 'rejected' });
    toast.add.mockReset();
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        { provide: MessageService, useValue: toast },
        {
          provide: IsmsApi,
          useValue: { scale: () => Promise.resolve({ levels: [] }), changeRequests, approve, reject, withdraw: vi.fn() },
        },
        { provide: TypesApi, useValue: { list: () => Promise.resolve({ items: [] }) } },
        { provide: Session, useValue: { me, has: (...p: string[]) => p.every((x) => perms().has(x)) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
  });

  it('lists pending requests by default', async () => {
    await render();
    expect(changeRequests).toHaveBeenCalledWith({ status: 'pending', limit: 50, cursor: null }, { silent: true });
    expect(card('own').textContent).toContain('Payroll');
    expect(card('other').textContent).toContain('Requested by Carol');
  });

  it("disables approve and reject on the user's own request and offers withdraw instead", async () => {
    await render();
    expect(button(card('own'), 'request-approve')!.disabled).toBe(true);
    expect(button(card('own'), 'request-reject')!.disabled).toBe(true);
    expect(card('own').querySelector('[data-testid="own-request-hint"]')).not.toBeNull();
    expect(button(card('own'), 'request-withdraw')).not.toBeNull();

    expect(button(card('other'), 'request-approve')!.disabled).toBe(false);
    expect(button(card('other'), 'request-withdraw')).toBeNull();
  });

  it('hides the decision buttons without isms:approve', async () => {
    perms.set(new Set(['isms:read']));
    await render();
    expect(button(card('other'), 'request-approve')).toBeNull();
    expect(button(card('own'), 'request-withdraw')).toBeNull();
  });

  it('approves with an optional comment and reloads', async () => {
    await render();
    page.openDecision(other, 'approve');
    page.decisionComment = '  ok  ';
    await page.submitDecision();
    expect(approve).toHaveBeenCalledWith('other', 'ok', { silent: true });
    expect(page.decision()).toBeNull();
    expect(changeRequests).toHaveBeenCalledTimes(2);
    expect(toast.add).toHaveBeenCalledWith(expect.objectContaining({ summary: 'Change approved and applied' }));
  });

  it('requires a comment to reject', async () => {
    await render();
    page.openDecision(other, 'reject');
    await page.submitDecision();
    expect(reject).not.toHaveBeenCalled();
    expect(page.commentError()).toBe('Enter a comment to reject the request.');
    page.decisionComment = 'Still contains salary data';
    await page.submitDecision();
    expect(reject).toHaveBeenCalledWith('other', 'Still contains salary data', { silent: true });
  });

  it("shows the server's 403 explanation in the dialog", async () => {
    approve.mockRejectedValue(problem(403, 'forbidden', 'A change request cannot be approved by the person who requested it.'));
    await render();
    page.openDecision(own, 'approve');
    await page.submitDecision();
    await fixture.whenStable();
    expect(page.decision()).not.toBeNull();
    expect(page.decisionError()).toBe('A change request cannot be approved by the person who requested it.');
    expect(document.body.querySelector('[data-testid="decision-error"]')!.textContent).toContain('person who requested it');
  });

  it('reloads the list when the request is stale (409)', async () => {
    approve.mockRejectedValue(problem(409, 'conflict', 'The asset changed since the request was made.'));
    await render();
    page.openDecision(other, 'approve');
    await page.submitDecision();
    expect(page.decision()).toBeNull();
    expect(changeRequests).toHaveBeenCalledTimes(2);
    expect(toast.add).toHaveBeenCalledWith(
      expect.objectContaining({ severity: 'warn', summary: 'Request no longer current' }),
    );
  });
});
