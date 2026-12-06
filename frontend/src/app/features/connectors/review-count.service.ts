import { effect, inject, Injectable, signal } from '@angular/core';
import { ProposalsApi } from '../../api/connectors.api';
import { Session } from '../../core/auth/session.service';

const INTERVAL = 60_000;

/**
 * Number of open review queue proposals for the navigation badge (`total` of `?status=open&limit=1`), refreshed
 * every minute while the principal holds `connectors:read`. Unavailable endpoints (older backend) give 0.
 */
@Injectable({ providedIn: 'root' })
export class ReviewCount {
  private readonly api = inject(ProposalsApi);
  private readonly session = inject(Session);
  readonly open = signal(0);
  private timer: ReturnType<typeof setInterval> | undefined;

  constructor() {
    effect(() => {
      const allowed = this.session.loggedIn() && this.session.has('connectors:read');
      clearInterval(this.timer);
      if (!allowed) {
        this.open.set(0);
        return;
      }
      this.refresh();
      this.timer = setInterval(() => this.refresh(), INTERVAL);
    });
  }

  refresh(): void {
    this.api.list({ status: 'open', limit: 1 }, { silent: true }).then(
      (page) => this.open.set(page.total),
      () => this.open.set(0),
    );
  }
}
