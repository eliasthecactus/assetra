import { ConfirmationService } from 'primeng/api';
import { I18n } from './i18n/i18n.service';
import { problemOf, problemSlug } from './problem';

/**
 * True for a 409 `conflict` caused by a stale `If-Match` version. A 409 that names fields in
 * `errors[]` (e.g. a value already used in a unique field) is a data error, not a version conflict.
 */
export function isConflict(err: unknown): boolean {
  const p = problemOf(err);
  const is409 = p?.status === 409 || problemSlug(p) === 'conflict';
  return is409 && !(p?.errors ?? []).some((e) => !!e.field);
}

/** 409 with field errors (unique clash, cardinality, duplicates). */
export function isFieldConflict(err: unknown): boolean {
  const p = problemOf(err);
  return p?.status === 409 && (p.errors ?? []).some((e) => !!e.field);
}

/**
 * Asks how to resolve an optimistic-locking conflict: `true` = reload the current version
 * (discarding local edits), `false` = keep editing.
 */
export function askReloadOnConflict(confirm: ConfirmationService, i18n: I18n): Promise<boolean> {
  return new Promise((resolve) => {
    confirm.confirm({
      header: i18n.t('errors.conflictTitle'),
      message: i18n.t('errors.conflictText'),
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: i18n.t('errors.conflictReload'),
      rejectLabel: i18n.t('errors.conflictKeep'),
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: () => resolve(true),
      reject: () => resolve(false),
    });
  });
}
