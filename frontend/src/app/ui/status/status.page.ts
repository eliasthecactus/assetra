import { Component } from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '../../core/i18n/i18n.service';

@Component({
  selector: 'app-forbidden-page',
  imports: [RouterLink, TranslatePipe],
  template: `
    <section class="page empty">
      <h1>{{ 'status.forbiddenTitle' | t }}</h1>
      <p>{{ 'status.forbiddenText' | t }}</p>
      <a routerLink="/">{{ 'status.home' | t }}</a>
    </section>
  `,
})
export class ForbiddenPage {}

@Component({
  selector: 'app-not-found-page',
  imports: [RouterLink, TranslatePipe],
  template: `
    <section class="page empty">
      <h1>{{ 'status.notFoundTitle' | t }}</h1>
      <p>{{ 'status.notFoundText' | t }}</p>
      <a routerLink="/">{{ 'status.home' | t }}</a>
    </section>
  `,
})
export class NotFoundPage {}
