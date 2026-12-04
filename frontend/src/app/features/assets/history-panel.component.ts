import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { ButtonModule } from 'primeng/button';
import { MessageModule } from 'primeng/message';
import { TagModule } from 'primeng/tag';
import { AssetsApi } from '../../api/assets.api';
import { ChangeEvent } from '../../api/models';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { DiffViewComponent } from '../admin/diff-view.component';

/** Change history of an asset (newest first) with diffs, paged by cursor. */
@Component({
  selector: 'app-history-panel',
  imports: [ButtonModule, MessageModule, TagModule, TranslatePipe, DiffViewComponent],
  template: `
    <div class="stack" data-testid="history-panel">
      @if (error()) {
        <p-message severity="error">{{ 'errors.loadFailed' | t }}</p-message>
      }
      <ol class="timeline">
        @for (e of events(); track e.id) {
          <li>
            <div class="head">
              <strong>{{ actionLabel(e.action) }}</strong>
              @if (e.severity === 'high') {
                <p-tag severity="danger" [value]="'assets.history.high' | t" />
              }
              <span class="muted small">
                <time [attr.datetime]="e.at">{{ i18n.dateTime(e.at) }}</time> ·
                {{ e.actor_name }} · {{ sourceLabel(e.source) }}
              </span>
            </div>
            @if (e.reason) {
              <p class="small reason">{{ 'common.reason' | t }}: {{ e.reason }}</p>
            }
            <app-diff-view [diff]="e.diff" />
          </li>
        } @empty {
          @if (!loading()) {
            <li class="muted">{{ 'assets.history.none' | t }}</li>
          }
        }
      </ol>
      @if (loading()) {
        <p class="muted">{{ 'common.loading' | t }}</p>
      }
      @if (next()) {
        <div>
          <p-button [label]="'common.loadMore' | t" severity="secondary" [outlined]="true" (onClick)="more()" [loading]="loading()" />
        </div>
      }
    </div>
  `,
  styles: `
    .timeline {
      list-style: none;
      margin: 0;
      padding: 0 0 0 1rem;
      border-left: 2px solid var(--p-content-border-color);
      li {
        position: relative;
        padding: 0 0 1rem 0.75rem;
        &::before {
          content: '';
          position: absolute;
          left: -1.42rem;
          top: 0.35rem;
          width: 0.7rem;
          height: 0.7rem;
          border-radius: 50%;
          background: var(--p-primary-color);
        }
      }
    }
    .head {
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem;
      align-items: baseline;
    }
    .reason {
      margin: 0.25rem 0;
    }
  `,
})
export class HistoryPanelComponent {
  private readonly assetsApi = inject(AssetsApi);
  protected readonly i18n = inject(I18n);

  readonly assetId = input.required<string>();
  /** Bump to reload from the start (after an edit). */
  readonly revision = input(0);

  protected readonly events = signal<ChangeEvent[]>([]);
  protected readonly next = signal<string | null>(null);
  protected readonly loading = signal(false);
  protected readonly error = signal(false);
  private seq = 0;

  constructor() {
    effect(() => {
      const id = this.assetId();
      this.revision();
      untracked(() => {
        this.events.set([]);
        this.next.set(null);
        void this.load(id, null);
      });
    });
  }

  private async load(id: string, cursor: string | null): Promise<void> {
    const seq = ++this.seq;
    this.loading.set(true);
    this.error.set(false);
    try {
      const page = await this.assetsApi.history(id, cursor, 50, { silent: true });
      if (seq !== this.seq) return;
      this.events.update((list) => [...list, ...page.items]);
      this.next.set(page.next_cursor);
    } catch {
      if (seq === this.seq) this.error.set(true);
    } finally {
      if (seq === this.seq) this.loading.set(false);
    }
  }

  protected more(): void {
    void this.load(this.assetId(), this.next());
  }

  protected actionLabel(action: string): string {
    return this.i18n.tOr(`assets.history.actions.${action.replace(/\./g, '_')}`, action);
  }

  protected sourceLabel(source: string): string {
    return this.i18n.tOr(`assets.sources.${source}`, source);
  }
}
