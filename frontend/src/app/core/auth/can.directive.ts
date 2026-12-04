import { Directive, effect, inject, input, TemplateRef, ViewContainerRef } from '@angular/core';
import { Session } from './session.service';

/**
 * Structural permission check: `*can="'assets:write'"`, `*can="['a:x', 'b:y']"` (all required),
 * `*can="'assets:write'; else readonly"`.
 */
@Directive({
  // eslint-disable-next-line @angular-eslint/directive-selector
  selector: '[can]',
})
export class CanDirective {
  private readonly session = inject(Session);
  private readonly tpl = inject(TemplateRef<unknown>);
  private readonly vcr = inject(ViewContainerRef);

  readonly can = input.required<string | string[]>();
  readonly canElse = input<TemplateRef<unknown> | null>(null);

  private shown: 'then' | 'else' | null = null;

  constructor() {
    effect(() => {
      const perms = this.can();
      const allowed = this.session.has(...(Array.isArray(perms) ? perms : [perms]));
      const elseTpl = this.canElse();
      const next = allowed ? 'then' : elseTpl ? 'else' : null;
      if (next === this.shown) return;
      this.vcr.clear();
      if (next === 'then') this.vcr.createEmbeddedView(this.tpl);
      else if (next === 'else' && elseTpl) this.vcr.createEmbeddedView(elseTpl);
      this.shown = next;
    });
  }
}
