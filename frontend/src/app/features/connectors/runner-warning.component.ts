import { Component, inject, OnInit, signal } from '@angular/core';
import { MessageModule } from 'primeng/message';
import { JobsApi } from '../../api/jobs.api';
import { RunnerStatus } from '../../api/models';
import { Session } from '../../core/auth/session.service';
import { TranslatePipe } from '../../core/i18n/i18n.service';

/** True when no job runner (in-process or worker) is alive. */
export function noRunnerAlive(status: RunnerStatus | null): boolean {
  return !!status && !status.workers.some((w) => w.alive);
}

/**
 * Warning shown when no job runner is alive (scheduled and manual runs stay queued). Needs `admin.jobs:read` to
 * read the runner status; renders nothing otherwise or when the endpoint is unavailable.
 */
@Component({
  selector: 'app-runner-warning',
  imports: [MessageModule, TranslatePipe],
  template: `
    @if (show()) {
      <p-message severity="warn" icon="pi pi-exclamation-triangle" data-testid="runner-warning">{{ 'jobs.noRunner' | t }}</p-message>
    }
  `,
  styles: `
    :host {
      display: contents;
    }
  `,
})
export class RunnerWarningComponent implements OnInit {
  private readonly jobs = inject(JobsApi);
  private readonly session = inject(Session);
  protected readonly show = signal(false);

  ngOnInit(): void {
    if (!this.session.has('admin.jobs:read')) return;
    this.jobs.status({ silent: true }).then(
      (s) => this.show.set(noRunnerAlive(s)),
      () => this.show.set(false),
    );
  }
}
