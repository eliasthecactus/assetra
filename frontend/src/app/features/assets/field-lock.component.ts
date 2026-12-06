import { Component, computed, input, output } from '@angular/core';
import { TranslatePipe } from '../../core/i18n/i18n.service';
import { FieldProvenance } from '../../api/models';

/** Lock / unlock toggle of one field against connectors (shown with `assets:write`). */
@Component({
  selector: 'app-field-lock',
  imports: [TranslatePipe],
  template: `
    <button
      type="button"
      class="lock-toggle"
      [class.locked]="locked()"
      [attr.aria-label]="(locked() ? 'assets.locks.unlockField' : 'assets.locks.lockField') | t: { field: label() }"
      [attr.aria-pressed]="locked()"
      [title]="(locked() ? 'assets.locks.unlockField' : 'assets.locks.lockField') | t: { field: label() }"
      (click)="lockChange.emit(!locked())"
      [attr.data-testid]="'lock-' + field()"
    >
      <i [class]="locked() ? 'pi pi-lock' : 'pi pi-lock-open'" aria-hidden="true"></i>
    </button>
  `,
  styles: `
    .lock-toggle {
      border: none;
      background: none;
      padding: 0 0.2rem;
      margin-left: 0.2rem;
      cursor: pointer;
      color: var(--p-text-muted-color);
      opacity: 0.55;
      vertical-align: middle;
      &:hover,
      &:focus-visible,
      &.locked {
        opacity: 1;
      }
      &.locked {
        color: var(--p-primary-color);
      }
      i {
        font-size: 0.75rem;
      }
    }
  `,
})
export class FieldLockComponent {
  /** Lock key (`name`, `status`, `owner_id`, ..., attribute name). */
  readonly field = input.required<string>();
  readonly label = input.required<string>();
  readonly source = input<FieldProvenance | null | undefined>(null);
  readonly lockChange = output<boolean>();
  protected readonly locked = computed(() => !!this.source()?.locked);
}
