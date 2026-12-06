import { Component, input, model } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { CheckboxModule } from 'primeng/checkbox';
import { TranslatePipe } from '../core/i18n/i18n.service';

/**
 * Edit form hint below a field whose current value was written by a connector: the next run overwrites a manual
 * change unless the field is locked. Offers a one-click "lock after save" checkbox.
 */
@Component({
  selector: 'app-connector-hint',
  imports: [FormsModule, CheckboxModule, TranslatePipe],
  template: `
    <span class="connector-hint" [id]="hintId()" [attr.data-testid]="'connector-hint-' + field()">
      <i class="pi pi-sync" aria-hidden="true"></i>
      {{ 'assets.form.connectorHint' | t: { name: connector() } }}
    </span>
    <span class="connector-lock">
      <p-checkbox
        [inputId]="hintId() + '-lock'"
        [binary]="true"
        [ngModel]="lock()"
        (ngModelChange)="lock.set(!!$event)"
        [ngModelOptions]="{ standalone: true }"
        [attr.data-testid]="'lock-after-save-' + field()"
      />
      <label [for]="hintId() + '-lock'">{{ 'assets.form.lockAfterSave' | t }}</label>
    </span>
  `,
  styles: `
    :host {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.25rem 0.75rem;
      font-size: 0.8rem;
    }
    .connector-hint {
      color: var(--p-text-muted-color);
      i {
        font-size: 0.75rem;
        margin-right: 0.15rem;
      }
    }
    .connector-lock {
      display: inline-flex;
      align-items: center;
      gap: 0.35rem;
      label {
        font-weight: normal;
        cursor: pointer;
      }
    }
  `,
})
export class ConnectorHintComponent {
  /** Lock key of the field (`name`, `owner_id`, attribute name). */
  readonly field = input.required<string>();
  /** Connector name (or id when the instance no longer exists). */
  readonly connector = input.required<string>();
  /** Element id of the hint text, for `aria-describedby` of the field editor. */
  readonly hintId = input.required<string>();
  readonly lock = model(false);
}
