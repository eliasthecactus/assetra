import { inject, Injectable } from '@angular/core';
import { ApiHttp, CallOptions } from './http';
import {
  EventDelivery,
  EventDeliveryStatus,
  EventSubscriber,
  Items,
  JobDefinition,
  JobRun,
  JobRunStatus,
  JobSchedule,
  JobTrigger,
  Page,
  RunnerStatus,
} from './models';

const enc = encodeURIComponent;

export interface JobRunQuery {
  job_id?: string | null;
  status?: JobRunStatus[] | null;
  trigger?: JobTrigger | null;
  from?: string | null;
  to?: string | null;
  limit?: number;
  cursor?: string | null;
}

export interface DeliveryQuery {
  status?: EventDeliveryStatus | null;
  subscriber?: string | null;
  event?: string | null;
  limit?: number;
  cursor?: string | null;
}

/** Job runner, schedules and durable event deliveries (`admin.jobs:read` / `admin.jobs:manage`, since 1.2). */
@Injectable({ providedIn: 'root' })
export class JobsApi {
  private readonly http = inject(ApiHttp);

  jobs(opts?: CallOptions): Promise<Items<JobDefinition>> {
    return this.http.get('/admin/jobs', undefined, opts);
  }

  status(opts?: CallOptions): Promise<RunnerStatus> {
    return this.http.get('/admin/jobs/status', undefined, opts);
  }

  trigger(jobId: string, payload?: Record<string, unknown> | null, opts?: CallOptions): Promise<JobRun> {
    return this.http.post(`/admin/jobs/${enc(jobId)}/run`, payload ? { payload } : {}, opts);
  }

  schedules(opts?: CallOptions): Promise<Items<JobSchedule>> {
    return this.http.get('/admin/job-schedules', undefined, opts);
  }

  /** `cron: null` restores the default schedule. */
  updateSchedule(key: string, body: { enabled?: boolean; cron?: string | null; timezone?: string }, opts?: CallOptions): Promise<JobSchedule> {
    return this.http.patch(`/admin/job-schedules/${enc(key)}`, body, opts);
  }

  runs(q: JobRunQuery = {}, opts?: CallOptions): Promise<Page<JobRun>> {
    return this.http.get('/admin/job-runs', { ...q }, opts);
  }

  run(id: string, opts?: CallOptions): Promise<JobRun> {
    return this.http.get(`/admin/job-runs/${enc(id)}`, undefined, opts);
  }

  retry(id: string, opts?: CallOptions): Promise<JobRun> {
    return this.http.post(`/admin/job-runs/${enc(id)}/retry`, {}, opts);
  }

  cancel(id: string, opts?: CallOptions): Promise<JobRun> {
    return this.http.post(`/admin/job-runs/${enc(id)}/cancel`, {}, opts);
  }

  subscribers(opts?: CallOptions): Promise<Items<EventSubscriber>> {
    return this.http.get('/admin/event-subscribers', undefined, opts);
  }

  deliveries(q: DeliveryQuery = {}, opts?: CallOptions): Promise<Page<EventDelivery>> {
    return this.http.get('/admin/event-deliveries', { ...q }, opts);
  }

  retryDelivery(id: number, opts?: CallOptions): Promise<EventDelivery> {
    return this.http.post(`/admin/event-deliveries/${id}/retry`, {}, opts);
  }
}
