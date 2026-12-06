import { MessageService } from 'primeng/api';
import { ConnectorsApi } from '../../api/connectors.api';
import { ConnectorInstance, ConnectorRun } from '../../api/models';
import { I18n } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';

/**
 * Starts a run (or dry run) and reports the outcome as a toast. A 409 with `run_id` means another run is queued
 * or running; disabled instances only accept dry runs. Returns the queued run, or null when it was refused.
 */
export async function startRun(
  api: ConnectorsApi,
  toast: MessageService,
  i18n: I18n,
  connector: Pick<ConnectorInstance, 'id' | 'name'>,
  dryRun: boolean,
  scope: { asset_ids: string[] } | null = null,
): Promise<ConnectorRun | null> {
  try {
    const run = await api.run(connector.id, { dry_run: dryRun, ...(scope ? { scope } : {}) }, { silent: true });
    toast.add({
      severity: 'success',
      summary: i18n.t(dryRun ? 'connectors.dryRunQueued' : 'connectors.runQueued', { name: connector.name }),
      life: 3000,
    });
    return run;
  } catch (err) {
    const p = problemOf(err);
    const active = p?.status === 409 && typeof p['run_id'] === 'string';
    toast.add({
      severity: active ? 'warn' : 'error',
      summary: active ? i18n.t('connectors.runActive') : p?.title || i18n.t('errors.generic'),
      detail: active ? undefined : problemMessage(p),
      life: 6000,
    });
    return null;
  }
}
