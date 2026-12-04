import { Component, inject, input } from '@angular/core';
import { MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';

/** Copies `value` to the clipboard and confirms with a short toast. */
@Component({
  selector: 'app-copy-button',
  imports: [ButtonModule, TranslatePipe],
  template: `
    <p-button
      icon="pi pi-copy"
      [text]="true"
      [rounded]="true"
      size="small"
      [ariaLabel]="label() || ('common.copy' | t)"
      (onClick)="copy()"
    />
  `,
})
export class CopyButtonComponent {
  private readonly toast = inject(MessageService);
  private readonly i18n = inject(I18n);

  readonly value = input.required<string>();
  readonly label = input<string>('');

  protected async copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(this.value());
      this.toast.add({ severity: 'success', summary: this.i18n.t('common.copied'), life: 2500 });
    } catch {
      this.toast.add({ severity: 'warn', summary: this.i18n.t('errors.generic'), life: 4000 });
    }
  }
}
