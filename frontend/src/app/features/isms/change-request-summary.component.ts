import { Component, input } from '@angular/core';
import { CIA, IsmsChangeRequest, IsmsScaleLevel } from '../../api/models';
import { TranslatePipe } from '../../core/i18n/i18n.service';

const KEYS: (keyof CIA)[] = ['confidentiality', 'integrity', 'availability'];

/** Effective protection before and after a change request, plus the requested override and comments. */
@Component({
  selector: 'app-change-request-summary',
  imports: [TranslatePipe],
  template: `
    @let r = request();
    <table class="cr" data-testid="change-request-values">
      <caption class="sr-only">{{ 'isms.requestedValues' | t }}</caption>
      <thead>
        <tr>
          <th scope="col">{{ 'isms.objective' | t }}</th>
          <th scope="col">{{ 'isms.before' | t }}</th>
          <th scope="col">{{ 'isms.after' | t }}</th>
        </tr>
      </thead>
      <tbody>
        @for (k of keys; track k) {
          <tr [class.lowered]="r.lowered.includes(k)">
            <th scope="row">{{ 'isms.' + k | t }}</th>
            <td>{{ level(r.before[k]) }}</td>
            <td>
              {{ level(r.after[k]) }}
              @if (r.lowered.includes(k)) {
                <span class="badge">{{ 'isms.lowered' | t }}</span>
              }
            </td>
          </tr>
        }
      </tbody>
    </table>
    @if (r.requested.override || r.requested.justification || r.comment || r.decision_comment) {
      <dl class="kv">
        @if (r.requested.override) {
          <dt>{{ 'isms.override' | t }}</dt>
          <dd>{{ 'common.yes' | t }}</dd>
        }
        @if (r.requested.justification) {
          <dt>{{ 'isms.justification' | t }}</dt>
          <dd>{{ r.requested.justification }}</dd>
        }
        @if (r.comment) {
          <dt>{{ 'isms.requestComment' | t }}</dt>
          <dd data-testid="change-request-comment">{{ r.comment }}</dd>
        }
        @if (r.decision_comment) {
          <dt>{{ 'isms.decisionComment' | t }}</dt>
          <dd>{{ r.decision_comment }}</dd>
        }
      </dl>
    }
  `,
  styles: `
    table.cr {
      border-collapse: collapse;
      th,
      td {
        text-align: left;
        padding: 0.2rem 0.75rem 0.2rem 0;
      }
      thead th {
        font-size: 0.8rem;
        color: var(--p-text-muted-color);
      }
      tr.lowered td:last-child {
        font-weight: 600;
      }
    }
    .badge {
      margin-left: 0.35rem;
      padding: 0 0.35rem;
      border-radius: var(--app-radius);
      font-size: 0.75rem;
      font-weight: 600;
      color: var(--p-orange-700);
      border: 1px solid var(--p-orange-400);
    }
  `,
})
export class ChangeRequestSummaryComponent {
  readonly request = input.required<IsmsChangeRequest>();
  readonly levels = input<IsmsScaleLevel[]>([]);

  protected readonly keys = KEYS;

  protected level(value: number | null | undefined): string {
    if (value === null || value === undefined) return '–';
    return this.levels().find((l) => l.value === value)?.label ?? String(value);
  }
}
