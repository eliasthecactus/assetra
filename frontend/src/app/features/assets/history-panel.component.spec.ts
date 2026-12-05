import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { providePrimeNG } from 'primeng/config';
import { AssetsApi } from '../../api/assets.api';
import { ChangeEvent } from '../../api/models';
import { I18n } from '../../core/i18n/i18n.service';
import { HistoryPanelComponent } from './history-panel.component';
import { changeRequestSummary, historyActionKey } from './history-summary';

const CR_DIFF = {
  requested: { confidentiality: 2, integrity: null, availability: 3, override: false, justification: null },
  before: { confidentiality: 4, integrity: 3, availability: 3 },
  after: { confidentiality: 2, integrity: null, availability: 3 },
};

function crEvent(id: number, action: string, old: string | null, status: string, reason: string | null): ChangeEvent {
  return {
    id,
    entity_type: 'isms_change_request',
    entity_id: 'cr1',
    asset_id: 'a1',
    actor_id: 'u1',
    actor_name: 'Alice',
    source: 'ui',
    action,
    severity: action === 'approved' || action === 'rejected' ? 'high' : 'info',
    diff: { status: { old, new: status }, ...CR_DIFF },
    reason,
    at: '2026-12-05T10:00:00Z',
  };
}

const EVENTS: ChangeEvent[] = [
  crEvent(4, 'withdrawn', 'pending', 'withdrawn', null),
  crEvent(3, 'rejected', 'pending', 'rejected', 'Still needed for payroll'),
  crEvent(2, 'approved', 'pending', 'approved', 'Agreed'),
  crEvent(1, 'requested', null, 'pending', 'No longer contains salary data'),
  {
    id: 0,
    entity_type: 'asset',
    entity_id: 'a1',
    asset_id: 'a1',
    actor_id: 'u1',
    actor_name: 'Alice',
    source: 'ui',
    action: 'updated',
    severity: 'info',
    diff: { name: { old: 'A', new: 'B' } },
    reason: 'typo',
    at: '2026-12-04T10:00:00Z',
  },
];

describe('history summary of ISMS change requests', () => {
  it('labels change-request actions separately from asset actions', () => {
    expect(historyActionKey({ entity_type: 'isms_change_request', action: 'approved' })).toBe(
      'assets.history.changeRequest.approved',
    );
    expect(historyActionKey({ entity_type: 'asset', action: 'asset.updated' })).toBe('assets.history.actions.asset_updated');
  });

  it('derives the lowered dimensions and the comment label', () => {
    expect(changeRequestSummary(EVENTS[3])).toEqual({
      lowered: [
        { dimension: 'confidentiality', old: 4, new: 2 },
        { dimension: 'integrity', old: 3, new: null },
      ],
      override: false,
      comment: 'No longer contains salary data',
      commentLabel: 'isms.requestComment',
    });
    expect(changeRequestSummary(EVENTS[1])?.commentLabel).toBe('isms.decisionComment');
    expect(changeRequestSummary(EVENTS[0])?.comment).toBeNull();
    expect(changeRequestSummary(EVENTS[4])).toBeNull();
  });
});

describe('HistoryPanelComponent', () => {
  let fixture: ComponentFixture<HistoryPanelComponent>;
  const el = () => fixture.nativeElement as HTMLElement;
  const item = (action: string) => el().querySelector<HTMLElement>(`li[data-entity="isms_change_request"][data-action="${action}"]`)!;

  async function render(lang: 'en' | 'de'): Promise<void> {
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        providePrimeNG({ theme: 'none' }),
        { provide: AssetsApi, useValue: { history: () => Promise.resolve({ items: EVENTS, next_cursor: null }) } },
      ],
    });
    TestBed.inject(I18n).setLang(lang);
    fixture = TestBed.createComponent(HistoryPanelComponent);
    fixture.componentRef.setInput('assetId', 'a1');
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  }

  it('renders labels and a readable summary for the four change-request actions', async () => {
    await render('en');
    const expected: Record<string, string> = {
      requested: 'Protection change requested',
      approved: 'Protection change approved',
      rejected: 'Protection change rejected',
      withdrawn: 'Protection change request withdrawn',
    };
    for (const [action, label] of Object.entries(expected)) {
      const li = item(action);
      expect(li.querySelector('.head strong')!.textContent!.trim(), action).toBe(label);
      const summary = li.querySelector('[data-testid="history-change-request"]')!.textContent!.replace(/\s+/g, ' ');
      expect(summary, action).toContain('Lowers: Confidentiality 4 → 2, Integrity 3 → –');
      expect(summary, action).not.toContain('Availability');
    }
    expect(item('requested').textContent).toContain('Reason: No longer contains salary data');
    expect(item('approved').textContent).toContain('Decision comment: Agreed');
    expect(item('rejected').textContent).toContain('Decision comment: Still needed for payroll');
    expect(item('withdrawn').textContent).not.toContain('comment');
    // The raw diff stays available, collapsed.
    expect(item('requested').querySelector('details app-diff-view')).not.toBeNull();
    expect(item('approved').querySelector('.head')!.textContent).toContain('High');
  });

  it('keeps the usual rendering for other events', async () => {
    await render('en');
    const asset = el().querySelector<HTMLElement>('li[data-entity="asset"]')!;
    expect(asset.querySelector('.head strong')!.textContent!.trim()).toBe('Updated');
    expect(asset.textContent).toContain('Reason: typo');
    expect(asset.querySelector('details')).toBeNull();
    expect(asset.querySelector('app-diff-view')).not.toBeNull();
  });

  it('renders the change-request labels in German', async () => {
    await render('de');
    expect(item('requested').querySelector('.head strong')!.textContent!.trim()).toBe('Änderung des Schutzbedarfs beantragt');
    expect(item('withdrawn').querySelector('.head strong')!.textContent!.trim()).toBe(
      'Antrag auf Änderung des Schutzbedarfs zurückgezogen',
    );
    const summary = item('approved').textContent!.replace(/\s+/g, ' ');
    expect(summary).toContain('Senkt: Vertraulichkeit 4 → 2, Integrität 3 → –');
    expect(summary).toContain('Kommentar zum Entscheid: Agreed');
  });
});
