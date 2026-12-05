import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { DialogModule } from 'primeng/dialog';
import { MessageModule } from 'primeng/message';
import { SelectButtonModule } from 'primeng/selectbutton';
import { TagModule } from 'primeng/tag';
import { TextareaModule } from 'primeng/textarea';
import { IsmsApi } from '../../api/isms.api';
import { CHANGE_REQUEST_STATUSES, ChangeRequestStatus, IsmsChangeRequest, IsmsScaleLevel } from '../../api/models';
import { Session } from '../../core/auth/session.service';
import { Catalog } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { requestActions, RequestActions } from './change-request';
import { ChangeRequestSummaryComponent } from './change-request-summary.component';

type StatusFilter = ChangeRequestStatus | 'all';
type Decision = 'approve' | 'reject';

const STATUS_SEVERITY: Record<ChangeRequestStatus, 'warn' | 'success' | 'danger' | 'secondary'> = {
  pending: 'warn',
  approved: 'success',
  rejected: 'danger',
  withdrawn: 'secondary',
};

const PAGE_SIZE = 50;

/**
 * Four-eyes approvals: changes that lower the protection of crown jewels wait here until a second
 * person with `isms:approve` approves or rejects them; requesters can withdraw their own.
 */
@Component({
  selector: 'app-isms-approvals-page',
  imports: [
    FormsModule,
    RouterLink,
    ButtonModule,
    DialogModule,
    MessageModule,
    SelectButtonModule,
    TagModule,
    TextareaModule,
    TranslatePipe,
    ChangeRequestSummaryComponent,
  ],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title">
          <i class="pi pi-check-square" aria-hidden="true"></i>
          <h1>{{ 'isms.approvalsTitle' | t }}</h1>
        </div>
        <div class="actions">
          <a routerLink="/isms" class="small">{{ 'isms.backToOverview' | t }}</a>
          <p-button [label]="'common.refresh' | t" icon="pi pi-refresh" severity="secondary" [text]="true" (onClick)="load()" />
        </div>
      </header>
      <p class="muted">{{ 'isms.approvalsHint' | t }}</p>

      <div class="row">
        <span id="approvals-filter-label" class="sr-only">{{ 'isms.filterStatus' | t }}</span>
        <p-selectbutton
          [options]="statusOptions()"
          optionLabel="label"
          optionValue="value"
          [ngModel]="status()"
          (ngModelChange)="setStatus($event)"
          [allowEmpty]="false"
          ariaLabelledBy="approvals-filter-label"
          data-testid="approvals-filter"
        />
        <span class="muted small grow" aria-live="polite">{{ 'isms.requestCount' | t: { n: total() } }}</span>
      </div>

      @if (error()) {
        <p-message severity="error">{{ 'errors.loadFailed' | t }}</p-message>
      }

      @if (loading() && !items().length) {
        <p class="muted">{{ 'common.loading' | t }}</p>
      } @else if (!items().length && !error()) {
        <p class="muted empty" data-testid="approvals-empty">{{ 'isms.noRequests' | t }}</p>
      }

      <ul class="requests" [attr.aria-label]="'isms.approvalsTitle' | t">
        @for (r of items(); track r.id) {
          @let a = actionsFor(r);
          <li class="panel request" [attr.data-testid]="'change-request-' + r.id" data-role="change-request">
            <header class="request-head">
              <h2>
                <a [routerLink]="['/assets', r.asset_id]" [queryParams]="{ tab: 'protection' }">{{ r.asset_name }}</a>
                <span class="muted small">{{ catalog.typeName(r.asset_type_key) }}</span>
              </h2>
              <p-tag [value]="'isms.requestStatus.' + r.status | t" [severity]="severity(r.status)" />
            </header>
            <p class="small">
              {{ 'isms.requestedBy' | t: { by: r.requested_by_name, at: i18n.dateTime(r.requested_at) } }}
              @if (a.own) {
                <span class="muted">({{ 'isms.you' | t }})</span>
              }
            </p>
            <app-change-request-summary [request]="r" [levels]="levels()" />
            @if (r.decided_at) {
              <p class="small muted">
                {{ 'isms.decidedBy.' + r.status | t: { by: r.decided_by_name ?? '', at: i18n.dateTime(r.decided_at) } }}
              </p>
            }
            @if (a.showDecide || a.canWithdraw) {
              <div class="row actions-row">
                @if (a.showDecide) {
                  <p-button
                    [label]="'isms.approve' | t"
                    icon="pi pi-check"
                    size="small"
                    severity="success"
                    [disabled]="!a.canDecide"
                    [ariaLabel]="('isms.approve' | t) + ': ' + r.asset_name"
                    data-testid="request-approve"
                    (onClick)="openDecision(r, 'approve')"
                  />
                  <p-button
                    [label]="'isms.reject' | t"
                    icon="pi pi-times"
                    size="small"
                    severity="danger"
                    [outlined]="true"
                    [disabled]="!a.canDecide"
                    [ariaLabel]="('isms.reject' | t) + ': ' + r.asset_name"
                    data-testid="request-reject"
                    (onClick)="openDecision(r, 'reject')"
                  />
                }
                @if (a.canWithdraw) {
                  <p-button
                    [label]="'isms.withdraw' | t"
                    icon="pi pi-undo"
                    size="small"
                    severity="secondary"
                    [outlined]="true"
                    [loading]="busyId() === r.id"
                    [ariaLabel]="('isms.withdraw' | t) + ': ' + r.asset_name"
                    data-testid="request-withdraw"
                    (onClick)="withdraw(r)"
                  />
                }
              </div>
              @if (a.showDecide && !a.canDecide) {
                <p class="small muted" data-testid="own-request-hint">{{ 'isms.ownRequestHint' | t }}</p>
              }
            }
          </li>
        }
      </ul>

      @if (nextCursor()) {
        <div>
          <p-button [label]="'common.loadMore' | t" severity="secondary" [outlined]="true" [loading]="loading()" (onClick)="loadMore()" />
        </div>
      }
    </section>

    <p-dialog
      [visible]="!!decision()"
      (visibleChange)="!$event && closeDecision()"
      [modal]="true"
      [header]="(decision()?.kind === 'reject' ? 'isms.rejectTitle' : 'isms.approveTitle') | t"
      [style]="{ width: 'min(32rem, 95vw)' }"
    >
      @if (decision(); as d) {
        <form class="stack" (ngSubmit)="submitDecision()" data-testid="decision-form" novalidate>
          <p>
            {{ (d.kind === 'reject' ? 'isms.rejectText' : 'isms.approveText') | t: { name: d.request.asset_name } }}
          </p>
          <app-change-request-summary [request]="d.request" [levels]="levels()" />
          <div class="field">
            <label for="decision-comment" [class.required]="d.kind === 'reject'">{{ 'isms.decisionComment' | t }}</label>
            <textarea
              pTextarea
              id="decision-comment"
              name="comment"
              rows="3"
              maxlength="4000"
              [(ngModel)]="decisionComment"
              [invalid]="!!commentError()"
              [attr.aria-invalid]="!!commentError()"
              [attr.aria-describedby]="commentError() ? 'decision-comment-error' : null"
              [fluid]="true"
            ></textarea>
            @if (commentError()) {
              <span class="error-text" id="decision-comment-error">{{ commentError() }}</span>
            }
          </div>
          @if (decisionError()) {
            <p-message severity="error" data-testid="decision-error">{{ decisionError() }}</p-message>
          }
          <div class="form-actions">
            <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="closeDecision()" />
            <p-button
              type="submit"
              [label]="(d.kind === 'reject' ? 'isms.reject' : 'isms.approve') | t"
              [icon]="d.kind === 'reject' ? 'pi pi-times' : 'pi pi-check'"
              [severity]="d.kind === 'reject' ? 'danger' : 'success'"
              [loading]="busyId() === d.request.id"
              data-testid="decision-submit"
            />
          </div>
        </form>
      }
    </p-dialog>
  `,
  styles: `
    .requests {
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 0.75rem;
    }
    .request {
      display: flex;
      flex-direction: column;
      gap: 0.5rem;
      p {
        margin: 0;
      }
    }
    .request-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
      h2 {
        margin: 0;
        font-size: 1.05rem;
        display: flex;
        gap: 0.5rem;
        align-items: baseline;
        flex-wrap: wrap;
      }
    }
    .actions-row {
      gap: 0.5rem;
    }
  `,
})
export class IsmsApprovalsPage implements OnInit {
  private readonly isms = inject(IsmsApi);
  private readonly session = inject(Session);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly toast = inject(MessageService);
  protected readonly catalog = inject(Catalog);
  protected readonly i18n = inject(I18n);

  protected readonly status = signal<StatusFilter>('pending');
  protected readonly items = signal<IsmsChangeRequest[]>([]);
  protected readonly total = signal(0);
  protected readonly nextCursor = signal<string | null>(null);
  protected readonly loading = signal(false);
  protected readonly error = signal(false);
  protected readonly levels = signal<IsmsScaleLevel[]>([]);
  protected readonly busyId = signal<string | null>(null);

  protected readonly decision = signal<{ kind: Decision; request: IsmsChangeRequest } | null>(null);
  protected decisionComment = '';
  protected readonly commentError = signal<string | null>(null);
  protected readonly decisionError = signal<string | null>(null);

  protected readonly statusOptions = computed(() => {
    this.i18n.lang();
    return [...CHANGE_REQUEST_STATUSES, 'all' as const].map((value) => ({
      value,
      label: this.i18n.t(`isms.requestStatus.${value}`),
    }));
  });

  private readonly perms = computed(() => ({
    approve: this.session.has('isms:approve'),
    write: this.session.has('isms:write'),
  }));

  ngOnInit(): void {
    const s = this.route.snapshot.queryParamMap.get('status');
    if (s === 'all' || CHANGE_REQUEST_STATUSES.includes(s as ChangeRequestStatus)) this.status.set(s as StatusFilter);
    void this.catalog.loadTypes().catch(() => undefined);
    void this.isms
      .scale()
      .then((r) => this.levels.set(r.levels))
      .catch(() => undefined);
    void this.load();
  }

  protected actionsFor(r: IsmsChangeRequest): RequestActions {
    return requestActions(r, this.session.me()?.id, this.perms());
  }

  protected severity(status: ChangeRequestStatus): 'warn' | 'success' | 'danger' | 'secondary' {
    return STATUS_SEVERITY[status];
  }

  protected setStatus(value: StatusFilter | null): void {
    if (!value || value === this.status()) return;
    this.status.set(value);
    void this.router.navigate([], {
      relativeTo: this.route,
      queryParams: { status: value === 'pending' ? null : value },
      replaceUrl: true,
    });
    void this.load();
  }

  protected async load(): Promise<void> {
    await this.fetch(null);
  }

  protected async loadMore(): Promise<void> {
    await this.fetch(this.nextCursor());
  }

  private async fetch(cursor: string | null): Promise<void> {
    const status = this.status();
    this.loading.set(true);
    this.error.set(false);
    try {
      const page = await this.isms.changeRequests(
        { status: status === 'all' ? null : status, limit: PAGE_SIZE, cursor },
        { silent: true },
      );
      if (status !== this.status()) return;
      this.items.update((list) => (cursor ? [...list, ...page.items] : page.items));
      this.total.set(page.total);
      this.nextCursor.set(page.next_cursor);
    } catch {
      this.error.set(true);
      if (!cursor) this.items.set([]);
    } finally {
      this.loading.set(false);
    }
  }

  protected openDecision(request: IsmsChangeRequest, kind: Decision): void {
    this.decisionComment = '';
    this.commentError.set(null);
    this.decisionError.set(null);
    this.decision.set({ kind, request });
  }

  protected closeDecision(): void {
    this.decision.set(null);
  }

  protected async submitDecision(): Promise<void> {
    const d = this.decision();
    if (!d) return;
    const comment = this.decisionComment.trim();
    if (d.kind === 'reject' && !comment) {
      this.commentError.set(this.i18n.t('isms.rejectCommentRequired'));
      globalThis.document?.getElementById('decision-comment')?.focus();
      return;
    }
    this.commentError.set(null);
    this.decisionError.set(null);
    this.busyId.set(d.request.id);
    try {
      if (d.kind === 'approve') await this.isms.approve(d.request.id, comment || null, { silent: true });
      else await this.isms.reject(d.request.id, comment, { silent: true });
      this.decision.set(null);
      this.toast.add({
        severity: 'success',
        summary: this.i18n.t(d.kind === 'approve' ? 'isms.approved' : 'isms.rejected'),
        life: 4000,
      });
      await this.load();
    } catch (err) {
      await this.handleActionError(err, (message) => this.decisionError.set(message));
    } finally {
      this.busyId.set(null);
    }
  }

  protected async withdraw(request: IsmsChangeRequest): Promise<void> {
    this.busyId.set(request.id);
    try {
      await this.isms.withdraw(request.id, null, { silent: true });
      this.toast.add({ severity: 'success', summary: this.i18n.t('isms.withdrawn'), life: 3000 });
      await this.load();
    } catch (err) {
      await this.handleActionError(err, (message) =>
        this.toast.add({ severity: 'error', summary: this.i18n.t('errors.generic'), detail: message, life: 8000 }),
      );
    } finally {
      this.busyId.set(null);
    }
  }

  /**
   * 409: the request was decided meanwhile or no longer matches the asset (stale): reload the list.
   * 403 (e.g. separation of duties) and others: show the server's explanation.
   */
  private async handleActionError(err: unknown, show: (message: string) => void): Promise<void> {
    const problem = problemOf(err);
    if (problem?.status === 409) {
      this.decision.set(null);
      this.toast.add({
        severity: 'warn',
        summary: this.i18n.t('isms.staleTitle'),
        detail: [this.i18n.t('isms.staleText'), problem.detail].filter(Boolean).join(' '),
        life: 10000,
      });
      await this.load();
      return;
    }
    if (problem?.status === 404) {
      this.decision.set(null);
      await this.load();
    }
    show(problemMessage(problem) || problem?.title || this.i18n.t('errors.generic'));
  }
}
