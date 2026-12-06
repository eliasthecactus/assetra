import { Component, inject, input } from '@angular/core';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { TagModule } from 'primeng/tag';
import { TextareaModule } from 'primeng/textarea';
import { I18n, TranslatePipe } from '../core/i18n/i18n.service';
import { SecretEntry, SecretsModel } from './secrets';

/**
 * Write-only secret inputs for a connector's `secrets_schema`: password (single line) or PEM (multi-line)
 * inputs, never prefilled; stored secrets show "Stored" with Replace and Clear.
 */
@Component({
  selector: 'app-secret-fields',
  imports: [ButtonModule, InputTextModule, TagModule, TextareaModule, TranslatePipe],
  template: `
    @let m = model();
    <div class="form-grid" data-testid="secret-fields">
      @for (e of m.entries; track e.key) {
        @let id = idPrefix() + e.key;
        @let mode = m.mode(e.key);
        @let err = error(e);
        <div class="field" [class.wide]="e.multiline" [attr.data-secret]="e.key" [attr.data-mode]="mode">
          @if (e.stored && mode !== 'set') {
            <span class="label" [id]="id + '-label'">{{ e.label }}</span>
          } @else {
            <label [for]="id" [class.required]="e.required && !e.stored">{{ e.label }}</label>
          }
          @if (e.stored && mode === 'keep') {
            <div class="row">
              <p-tag severity="success" icon="pi pi-lock" [value]="'secrets.stored' | t" />
              @if (!disabled()) {
                <p-button [label]="'secrets.replace' | t" size="small" [outlined]="true" (onClick)="m.replace(e.key)" [attr.data-testid]="'secret-replace-' + e.key" />
                @if (!e.required) {
                  <p-button [label]="'secrets.clear' | t" size="small" severity="danger" [text]="true" (onClick)="m.clear(e.key)" [attr.data-testid]="'secret-clear-' + e.key" />
                }
              }
            </div>
          } @else if (mode === 'clear') {
            <div class="row">
              <p-tag severity="warn" icon="pi pi-times" [value]="'secrets.willClear' | t" />
              <p-button [label]="'secrets.undo' | t" size="small" [text]="true" (onClick)="m.keep(e.key)" [attr.data-testid]="'secret-undo-' + e.key" />
            </div>
          } @else {
            <div class="row secret-input">
              @if (e.multiline) {
                <textarea
                  pTextarea
                  class="mono grow"
                  rows="6"
                  autocomplete="off"
                  spellcheck="false"
                  [id]="id"
                  [value]="m.state()[e.key].value"
                  (input)="m.setValue(e.key, $any($event.target).value)"
                  [invalid]="!!err"
                  [disabled]="disabled()"
                  [attr.aria-describedby]="describedBy(e, !!err)"
                ></textarea>
              } @else {
                <input
                  pInputText
                  class="grow"
                  type="password"
                  autocomplete="new-password"
                  [id]="id"
                  [value]="m.state()[e.key].value"
                  (input)="m.setValue(e.key, $any($event.target).value)"
                  [invalid]="!!err"
                  [disabled]="disabled()"
                  [attr.aria-describedby]="describedBy(e, !!err)"
                />
              }
              @if (e.stored) {
                <p-button [label]="'secrets.keep' | t" size="small" [text]="true" (onClick)="m.keep(e.key)" [attr.data-testid]="'secret-keep-' + e.key" />
              }
            </div>
          }
          @if (e.node.description) {
            <span class="help" [id]="id + '-help'">{{ e.node.description }}</span>
          }
          @if (err) {
            <span class="error-text" [id]="id + '-error'" role="alert">{{ err }}</span>
          }
        </div>
      }
      @if (m.serverErrors()['']; as rootError) {
        <span class="error-text wide" role="alert">{{ rootError }}</span>
      }
    </div>
  `,
  styles: `
    .secret-input {
      flex-wrap: nowrap;
      align-items: flex-start;
    }
  `,
})
export class SecretFieldsComponent {
  private readonly i18n = inject(I18n);

  readonly model = input.required<SecretsModel>();
  readonly idPrefix = input('secret-');
  readonly disabled = input(false);

  protected error(e: SecretEntry): string | null {
    const m = this.model();
    const server = m.serverErrors()[e.key];
    if (server) return server;
    if (!m.submitted()) return null;
    const err = m.errors()[e.key];
    return err ? this.i18n.t(`validation.${err.key}`, err.params) : null;
  }

  protected describedBy(e: SecretEntry, hasError: boolean): string | null {
    const id = this.idPrefix() + e.key;
    const ids = [e.node.description ? `${id}-help` : null, hasError ? `${id}-error` : null].filter(Boolean);
    return ids.length ? ids.join(' ') : null;
  }
}
